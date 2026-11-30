import asyncio
import logging
from datetime import datetime, timezone
from decimal import Decimal
from html import escape
from typing import Any

from aiogram import Bot, Router
from aiogram.enums import ChatMemberStatus
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError, TelegramRetryAfter
from aiogram.types import ChatMemberUpdated

from db import Database
from emojis import e
from realtime import publish_user_event

logger = logging.getLogger(__name__)
monitor_router = Router(name="monitor")

LEFT_STATUSES = {ChatMemberStatus.LEFT, ChatMemberStatus.KICKED}
SWEEP_INTERVAL_SECONDS = 600  # 10 minutes
RATE_LIMIT_DELAY_SECONDS = 0.07  # ~14-15 req/sec


def _parse_chat_id(raw_chat_id: str) -> int | str:
    s = raw_chat_id.strip()
    if s.lstrip("-").isdigit():
        return int(s)
    return s


async def penalize_early_leave(
    bot: Bot, db: Database, record: dict[str, Any]
) -> bool:
    """
    Penalize a user who left a monitored task channel before expires_at:
    - Marks user_tasks.status = 'penalized'
    - Deducts reward_paid from users.balance (allows negative balance)
    - Increments warnings_count and auto-bans at max_warnings_ban
    - Sends a DM explaining the deduction and warning count
    """
    max_warnings = int(await db.get_setting("max_warnings_ban", "3"))
    result = await db.penalize_user_task_atomic(
        user_task_id=record["user_task_id"],
        max_warnings_ban=max_warnings,
    )
    if not result:
        return False

    title = escape(record.get("title") or "Task Channel")
    deducted: Decimal = result["reward_paid"]
    new_balance: Decimal = result["new_balance"]
    warnings: int = result["warnings_count"]
    is_banned: bool = result["is_banned"]

    ban_notice = (
        f"\n\n{e('ban', '🚫')} <b>Your account has been automatically banned</b> "
        f"for reaching {max_warnings} warnings."
        if is_banned
        else ""
    )

    try:
        await bot.send_message(
            chat_id=result["user_id"],
            text=(
                f"{e('penalty', '🚨')} <b>Early Leave Penalty</b>\n\n"
                f"You left <b>{title}</b> before the required stay period ended.\n"
                f"{e('usdt', '💵')} <b>Deducted:</b> <code>-${deducted:.4f} USDT</code>\n"
                f"{e('wallet', '💰')} <b>Updated Balance:</b> <code>${new_balance:.4f} USDT</code>\n"
                f"{e('warning', '⚠️')} <b>Warnings:</b> <b>{warnings} / {max_warnings}</b>"
                f"{ban_notice}"
            ),
        )
    except Exception as exc:
        logger.debug("Could not DM penalized user %s: %s", result["user_id"], exc)

    try:
        await publish_user_event(
            result["user_id"],
            "task_penalized",
            {
                "task_id": result["task_id"],
                "deducted": float(deducted),
                "warnings": warnings,
                "is_banned": is_banned,
                "balance": float(new_balance),
            },
        )
    except Exception as exc:
        logger.debug("Could not publish task_penalized event for %s: %s", result["user_id"], exc)

    logger.info(
        "Penalized user %s for leaving '%s' early (-%s USDT, warnings=%s/%s, banned=%s)",
        result["user_id"],
        record.get("title"),
        deducted,
        warnings,
        max_warnings,
        is_banned,
    )
    return True


# ------------------------------------------------------------------
# LAYER 1: Real-Time chat_member Listener
# ------------------------------------------------------------------
@monitor_router.chat_member()
async def on_chat_member_update(
    event: ChatMemberUpdated, db: Database, bot: Bot
) -> None:
    if event.new_chat_member.status not in LEFT_STATUSES:
        return

    user_id = event.new_chat_member.user.id
    chat_id_str = str(event.chat.id)
    chat_username = f"@{event.chat.username}" if event.chat.username else None

    record = await db.get_monitoring_record_by_user_and_chat(
        user_id=user_id,
        chat_id=chat_id_str,
        chat_username=chat_username,
    )
    if not record:
        return

    now_utc = datetime.now(timezone.utc)
    expires_at: datetime = record["expires_at"]
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=timezone.utc)

    if now_utc < expires_at:
        await penalize_early_leave(bot, db, record)
    else:
        marked = await db.mark_user_task_completed_safe(record["user_task_id"])
        if marked:
            try:
                await publish_user_event(
                    user_id,
                    "task_safe",
                    {"task_id": record["task_id"]},
                )
            except Exception as exc:
                logger.debug("Could not publish task_safe event for %s: %s", user_id, exc)


# ------------------------------------------------------------------
# LAYER 2: 24/7 Async Background Worker (Auto-Finalizer + Sweeper)
# ------------------------------------------------------------------
async def run_leave_monitor_worker(bot: Bot, db: Database) -> None:
    """
    Runs every 10 minutes inside FastAPI lifespan / polling loop:
    1. Auto-Finalizer: marks expired 'monitoring' records as 'completed_safe'.
    2. Safety-Net Sweeper: checks active 'monitoring' records via get_chat_member
       at ~15 req/sec and penalizes missed early leaves.
    """
    logger.info("24/7 Leave Monitor background worker started.")
    while True:
        try:
            # 1. Auto-Finalizer
            finalized_rows = await db.finalize_expired_user_tasks_returning()
            if finalized_rows:
                logger.info(
                    "Auto-finalized %d expired task(s) as completed_safe.",
                    len(finalized_rows),
                )
                for row in finalized_rows:
                    try:
                        await publish_user_event(
                            row["user_id"],
                            "task_safe",
                            {"task_id": row["task_id"]},
                        )
                    except Exception as exc:
                        logger.debug(
                            "Could not publish task_safe event for %s: %s",
                            row["user_id"],
                            exc,
                        )

            # 2. Safety-Net Sweeper
            records = await db.get_all_monitoring_records()
            for record in records:
                chat_id = _parse_chat_id(record["chat_id"])
                try:
                    member = await bot.get_chat_member(
                        chat_id=chat_id,
                        user_id=record["user_id"],
                    )
                    left_channel = member.status in LEFT_STATUSES or (
                        member.status == ChatMemberStatus.RESTRICTED
                        and not getattr(member, "is_member", True)
                    )
                    if left_channel:
                        await penalize_early_leave(bot, db, record)
                except TelegramRetryAfter as exc:
                    logger.warning("Rate limited by Telegram; sleeping %.2fs", exc.retry_after)
                    await asyncio.sleep(exc.retry_after)
                except (TelegramForbiddenError, TelegramBadRequest) as exc:
                    logger.warning(
                        "Cannot check chat %s for user %s (bot removed or invalid chat): %s",
                        record["chat_id"],
                        record["user_id"],
                        exc,
                    )
                except Exception as exc:
                    logger.warning(
                        "Unexpected error checking chat %s for user %s: %s",
                        record["chat_id"],
                        record["user_id"],
                        exc,
                    )

                await asyncio.sleep(RATE_LIMIT_DELAY_SECONDS)

        except asyncio.CancelledError:
            logger.info("24/7 Leave Monitor background worker stopped.")
            raise
        except Exception:
            logger.exception("Error in 24/7 Leave Monitor worker cycle; retrying in 10 minutes.")

        await asyncio.sleep(SWEEP_INTERVAL_SECONDS)
