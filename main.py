import asyncio
import logging
import re
from contextlib import asynccontextmanager
from typing import Optional

import uvicorn
from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.fsm.storage.redis import RedisStorage
from aiogram.types import Update
from fastapi import FastAPI, Header, HTTPException, Request

from config import config
from db import Database
from handlers_admin import admin_router
from handlers_user import user_router
from monitor import monitor_router, run_leave_monitor_worker
from verify_web import create_verify_router

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
)
logger = logging.getLogger(__name__)

ALLOWED_UPDATES = ["message", "callback_query", "chat_member"]
WEBHOOK_SECRET_RE = re.compile(r"^[A-Za-z0-9_-]{1,256}$")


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
    dp.include_router(admin_router)
    dp.include_router(user_router)
    dp.include_router(monitor_router)
    return bot, dp


db = Database(database_url=config.database_url, redis_url=config.redis_url)
bot, dp = build_bot_and_dispatcher(db)
monitor_task: Optional[asyncio.Task] = None
validated_secret: Optional[str] = _validated_webhook_secret(config.webhook_secret)


def _check_mini_app_url() -> None:
    if not config.webhook_url or not config.webhook_url.startswith("https://"):
        logger.warning(
            "WEBHOOK_URL is missing or not HTTPS ('%s'). Telegram Mini App /verify "
            "requires a public HTTPS URL (set WEBHOOK_URL on Render or use an HTTPS tunnel locally).",
            config.webhook_url,
        )


@asynccontextmanager
async def lifespan(_app: FastAPI):
    global monitor_task
    await db.connect()
    await db.warm_ip_seen_cache()
    _check_mini_app_url()
    if config.use_webhook:
        await bot.set_webhook(
            url=config.full_webhook_url,
            secret_token=validated_secret,
            allowed_updates=ALLOWED_UPDATES,
            drop_pending_updates=True,
        )
        logger.info("Webhook registered at %s", config.full_webhook_url)

    monitor_task = asyncio.create_task(run_leave_monitor_worker(bot, db))
    try:
        yield
    finally:
        if monitor_task:
            monitor_task.cancel()
            try:
                await monitor_task
            except asyncio.CancelledError:
                pass
            monitor_task = None
        if config.use_webhook:
            await bot.delete_webhook()
        await bot.session.close()
        await db.close()


app = FastAPI(title="Refer & Earn Telegram Bot", lifespan=lifespan)
app.include_router(create_verify_router(bot, db))


@app.get("/health")
async def health() -> dict[str, str]:
    monitor_status = (
        "running" if monitor_task is not None and not monitor_task.done() else "stopped"
    )
    return {"status": "ok", "monitor": monitor_status}


@app.post(config.webhook_path)
async def telegram_webhook(
    request: Request,
    x_telegram_bot_api_secret_token: str | None = Header(default=None),
) -> dict[str, bool]:
    if validated_secret and x_telegram_bot_api_secret_token != validated_secret:
        raise HTTPException(status_code=403, detail="Invalid webhook secret")

    payload = await request.json()
    update = Update.model_validate(payload, context={"bot": bot})
    await dp.feed_update(bot, update)
    return {"ok": True}


async def run_polling() -> None:
    global monitor_task
    await db.connect()
    await db.warm_ip_seen_cache()
    _check_mini_app_url()
    monitor_task = asyncio.create_task(run_leave_monitor_worker(bot, db))
    try:
        await bot.delete_webhook(drop_pending_updates=True)
        logger.info("Starting bot in local polling mode...")
        await dp.start_polling(bot, allowed_updates=ALLOWED_UPDATES)
    finally:
        if monitor_task:
            monitor_task.cancel()
            try:
                await monitor_task
            except asyncio.CancelledError:
                pass
            monitor_task = None
        await bot.session.close()
        await db.close()


if __name__ == "__main__":
    if config.use_webhook:
        uvicorn.run(app, host=config.host, port=config.port)
    else:
        asyncio.run(run_polling())
