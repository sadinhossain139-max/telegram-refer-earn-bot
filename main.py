import asyncio
import logging
import re
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Optional

import uvicorn
from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.fsm.storage.redis import RedisStorage
from aiogram.types import MenuButtonWebApp, Update, WebAppInfo
from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse

from config import config
from db import Database
from handlers_admin import admin_router
from handlers_user import priority_router, user_router
from miniapp_api import BannedUserError, create_miniapp_router
from monitor import monitor_router, run_leave_monitor_worker
from streak_service import run_streak_reminder_scheduler
from verify_web import create_verify_router

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
)
logger = logging.getLogger(__name__)

ALLOWED_UPDATES = ["message", "callback_query", "chat_member"]
WEBHOOK_SECRET_RE = re.compile(r"^[A-Za-z0-9_-]{1,256}$")
MINIAPP_DIST_DIR = (Path(__file__).resolve().parent / "miniapp" / "dist").resolve()


def _validated_webhook_secret(secret: str) -> Optional[str]:
    """Validate WEBHOOK_SECRET against Telegram's [A-Za-z0-9_-]{1,256} rule."""
    if not secret:
        return None
    if not WEBHOOK_SECRET_RE.match(secret):
        raise ValueError(
            "Invalid WEBHOOK_SECRET: must be 1-256 characters using only "
            "letters, digits, underscores (_), and hyphens (-)."
        )
    return secret


def build_bot_and_dispatcher(db: Database) -> tuple[Bot, Dispatcher]:
    if not config.bot_token:
        raise ValueError("BOT_TOKEN is required")

    bot = Bot(
        token=config.bot_token,
        default=DefaultBotProperties(parse_mode=ParseMode.HTML),
    )

    storage = RedisStorage.from_url(config.redis_url) if config.redis_url else MemoryStorage()
    dp = Dispatcher(storage=storage)
    dp["db"] = db
    # priority_router (/start and /cancel with StateFilter("*")) MUST be first
    dp.include_router(priority_router)
    dp.include_router(admin_router)
    dp.include_router(user_router)
    dp.include_router(monitor_router)
    return bot, dp


db = Database(database_url=config.database_url, redis_url=config.redis_url)
bot, dp = build_bot_and_dispatcher(db)
monitor_task: Optional[asyncio.Task] = None
streak_reminder_task: Optional[asyncio.Task] = None
validated_secret: Optional[str] = _validated_webhook_secret(config.webhook_secret)


def _check_mini_app_url() -> None:
    if not config.webhook_url or not config.webhook_url.startswith("https://"):
        logger.warning(
            "WEBHOOK_URL is missing or not HTTPS ('%s'). Telegram Mini App /verify and /app "
            "require a public HTTPS URL (set WEBHOOK_URL on Render or use an HTTPS tunnel locally).",
            config.webhook_url,
        )


def _check_adsgram_secret() -> None:
    if not config.adsgram_webhook_secret:
        logger.warning(
            "ADSGRAM_WEBHOOK_SECRET is not set! AdsGram S2S reward callbacks "
            "(/api/webhooks/adsgram/reward and /api/webhooks/adsgram/task) will reject "
            "all requests with HTTP 503 until ADSGRAM_WEBHOOK_SECRET is configured."
        )


async def _register_chat_menu_button() -> None:
    """Register the bottom-left 'Open Task Mine' WebApp chat menu button."""
    base_url = config.webhook_url.rstrip("/")
    if not base_url.startswith("https://"):
        return
    try:
        await bot.set_chat_menu_button(
            menu_button=MenuButtonWebApp(
                text="Open Task Mine",
                web_app=WebAppInfo(url=f"{base_url}/app"),
            )
        )
        logger.info("Registered chat menu button -> %s/app", base_url)
    except Exception as exc:
        logger.warning("Failed to set chat menu button: %s", exc)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    global monitor_task, streak_reminder_task
    await db.connect()
    await db.warm_ip_seen_cache()
    _check_mini_app_url()
    _check_adsgram_secret()
    await _register_chat_menu_button()

    webhook_base = config.webhook_url.rstrip("/")
    if not webhook_base:
        logger.error(
            "CRITICAL: WEBHOOK_URL is not set! Telegram webhook cannot be registered in FastAPI mode."
        )
    elif not webhook_base.startswith("https://"):
        logger.error(
            "CRITICAL: WEBHOOK_URL ('%s') must start with https:// for Telegram webhooks.",
            webhook_base,
        )
    else:
        try:
            webhook_target = config.full_webhook_url
            await bot.set_webhook(
                url=webhook_target,
                secret_token=validated_secret,
                allowed_updates=ALLOWED_UPDATES,
                drop_pending_updates=False,
            )
            info = await bot.get_webhook_info()
            logger.info(
                "Telegram webhook active -> url='%s' | pending_updates=%s | last_error='%s'",
                info.url,
                info.pending_update_count,
                info.last_error_message or "none",
            )
        except Exception:
            logger.exception("CRITICAL: Failed to register Telegram webhook on startup!")

    monitor_task = asyncio.create_task(run_leave_monitor_worker(bot, db))
    streak_reminder_task = asyncio.create_task(run_streak_reminder_scheduler(bot, db))
    try:
        yield
    finally:
        for bg_task in (monitor_task, streak_reminder_task):
            if bg_task:
                bg_task.cancel()
                try:
                    await bg_task
                except asyncio.CancelledError:
                    pass
        monitor_task = None
        streak_reminder_task = None
        # IMPORTANT: Do NOT call bot.delete_webhook() on shutdown.
        # On Render zero-downtime deploys, the old container shuts down AFTER the new
        # container starts, which would wipe the active webhook to "".
        await bot.session.close()
        await db.close()


app = FastAPI(title="Refer & Earn Telegram Bot", lifespan=lifespan)


@app.exception_handler(BannedUserError)
async def banned_user_exception_handler(_request: Request, _exc: BannedUserError) -> JSONResponse:
    return JSONResponse(status_code=403, content={"error": "banned"})


app.include_router(create_verify_router(bot, db))
app.include_router(create_miniapp_router(bot, db))


@app.get("/health")
async def health() -> dict[str, object]:
    monitor_status = (
        "running" if monitor_task is not None and not monitor_task.done() else "stopped"
    )
    webhook_configured = False
    pending_updates: Optional[int] = None
    has_webhook_error = False
    try:
        info = await bot.get_webhook_info()
        webhook_configured = bool(info.url)
        pending_updates = info.pending_update_count
        has_webhook_error = bool(info.last_error_message)
    except Exception as exc:
        logger.warning("Health check failed to fetch webhook info: %s", exc)

    return {
        "status": "ok",
        "monitor": monitor_status,
        "webhook_configured": webhook_configured,
        "webhook_pending_updates": pending_updates,
        "webhook_has_error": has_webhook_error,
    }


@app.post(config.webhook_path)
async def telegram_webhook(
    request: Request,
    x_telegram_bot_api_secret_token: str | None = Header(default=None),
) -> dict[str, bool]:
    if validated_secret and x_telegram_bot_api_secret_token != validated_secret:
        raise HTTPException(status_code=403, detail="Invalid webhook secret")

    try:
        payload = await request.json()
        update = Update.model_validate(payload, context={"bot": bot})
        await dp.feed_update(bot, update)
    except Exception:
        logger.exception("Unhandled error while processing Telegram webhook update")
    return {"ok": True}


# ------------------------------------------------------------------
# Compiled Task Mine Mini App Static & SPA Fallback (/app)
# ------------------------------------------------------------------
def _serve_spa_index() -> FileResponse | JSONResponse:
    index_file = MINIAPP_DIST_DIR / "index.html"
    if not index_file.is_file():
        return JSONResponse(
            status_code=503,
            content={"detail": "Task Mine Mini App frontend is not built yet."},
        )
    return FileResponse(
        path=index_file,
        media_type="text/html",
        headers={"Cache-Control": "no-cache, no-store, must-revalidate"},
    )


@app.get("/app", include_in_schema=False)
@app.get("/app/", include_in_schema=False)
async def serve_miniapp_root():
    return _serve_spa_index()


@app.get("/app/{full_path:path}", include_in_schema=False)
async def serve_miniapp_spa(full_path: str):
    cleaned = full_path.lstrip("/")
    if cleaned:
        try:
            candidate = (MINIAPP_DIST_DIR / cleaned).resolve()
            if candidate.is_relative_to(MINIAPP_DIST_DIR) and candidate.is_file():
                if candidate.name == "index.html":
                    cache_control = "no-cache, no-store, must-revalidate"
                elif cleaned.startswith("assets/"):
                    cache_control = "public, max-age=31536000, immutable"
                else:
                    cache_control = "public, max-age=3600"
                return FileResponse(
                    path=candidate,
                    headers={"Cache-Control": cache_control},
                )
        except Exception:
            pass
    return _serve_spa_index()


async def run_polling() -> None:
    global monitor_task, streak_reminder_task
    await db.connect()
    await db.warm_ip_seen_cache()
    _check_mini_app_url()
    _check_adsgram_secret()
    await _register_chat_menu_button()
    monitor_task = asyncio.create_task(run_leave_monitor_worker(bot, db))
    streak_reminder_task = asyncio.create_task(run_streak_reminder_scheduler(bot, db))
    try:
        await bot.delete_webhook(drop_pending_updates=True)
        logger.info("Starting bot in local polling mode...")
        await dp.start_polling(bot, allowed_updates=ALLOWED_UPDATES)
    finally:
        for bg_task in (monitor_task, streak_reminder_task):
            if bg_task:
                bg_task.cancel()
                try:
                    await bg_task
                except asyncio.CancelledError:
                    pass
        monitor_task = None
        streak_reminder_task = None
        await bot.session.close()
        await db.close()


if __name__ == "__main__":
    if config.use_webhook:
        uvicorn.run(app, host=config.host, port=config.port)
    else:
        asyncio.run(run_polling())
