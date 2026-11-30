import asyncio
import logging
import time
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
from x_provider import XAccountNotFoundError, XProviderError, XRateLimitError, get_x_provider
from tiktok_provider import (
    TikTokAccountNotFoundError,
    TikTokProviderError,
    TikTokRateLimitError,
    get_tiktok_provider,
)

logger = logging.getLogger(__name__)
monitor_router = Router(name="monitor")

LEFT_STATUSES = {ChatMemberStatus.LEFT, ChatMemberStatus.KICKED}
SWEEP_INTERVAL_SECONDS = 600  # 10 minutes
RATE_LIMIT_DELAY_SECONDS = 0.07  # ~14-15 req/sec
DAILY_X_BATCH_SYNC_SECONDS = 86400  # 24 hours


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


async def _process_expired_x_tasks(bot: Bot, db: Database) -> None:
    """
    Cost-efficient X hold verification:
    Checks `platform='twitter'` monitoring records ONCE when `expires_at <= NOW()`.
    - Still verified -> marks `completed_safe` and emits `task_safe`.
    - Undone (unfollowed / un-retweeted) -> calls `penalize_early_leave`.
    - Temporary rate limit / network error -> skips without falsely penalizing (retries next cycle).
    """
    try:
        records = await db.get_expired_x_monitoring_records()
    except Exception as exc:
        logger.debug("Could not fetch expired X monitoring records: %s", exc)
        return

    if not records:
        return

    provider = get_x_provider()
    for record in records:
        user_id = int(record["user_id"])
        task_id = int(record["task_id"])
        task_type = (record.get("task_type") or "x_follow").lower()
        x_username = (record.get("x_username") or "").strip().lstrip("@").lower()

        if not x_username:
            # User has no linked X account record; penalize as unverifiable/unlinked
            await penalize_early_leave(bot, db, record)
            continue

        try:
            if task_type == "x_follow":
                target_handle = (record.get("target_x_handle") or "").strip().lstrip("@").lower()
                still_valid = (
                    await provider.check_following(x_username, target_handle)
                    if target_handle
                    else True
                )
            elif task_type in {"x_retweet", "x_reply", "x_quote"}:
                target_tweet_id = str(record.get("target_tweet_id") or "").strip()
                still_valid = (
                    await provider.check_tweet_action(x_username, target_tweet_id, task_type)
                    if target_tweet_id
                    else True
                )
            else:
                still_valid = True
        except (XRateLimitError, XProviderError) as exc:
            if isinstance(exc, XAccountNotFoundError):
                still_valid = False
            else:
                logger.warning(
                    "Temporary X API error checking expired task #%s for user %s (@%s); "
                    "will retry next cycle: %s",
                    task_id,
                    user_id,
                    x_username,
                    exc,
                )
                continue
        except Exception as exc:
            logger.warning(
                "Unexpected error checking expired X task #%s for user %s: %s",
                task_id,
                user_id,
                exc,
            )
            continue

        if still_valid:
            marked = await db.mark_user_task_completed_safe(record["user_task_id"])
            if marked:
                try:
                    await publish_user_event(user_id, "task_safe", {"task_id": task_id})
                except Exception as exc:
                    logger.debug("Could not publish X task_safe event for %s: %s", user_id, exc)
        else:
            await penalize_early_leave(bot, db, record)

        await asyncio.sleep(0.2)


async def _process_expired_tiktok_tasks(bot: Bot, db: Database) -> None:
    """
    Cost-saving TikTok hold verification:
    Never polls active TikTok tasks every 10 minutes. Only runs a single check
    when `platform='tiktok'`, `status='monitoring'`, and `expires_at <= NOW()`.
    - `tt_follow`: re-verifies via `check_following(...)`.
    - `tt_comment` / `tt_like`: marks `completed_safe` (already verified at claim time).
    - Still valid -> marks `completed_safe` and emits `task_safe`.
    - Unfollowed -> calls `penalize_early_leave` (deducts reward, adds warning, emits `task_penalized`).
    - Temporary API/rate-limit error -> skips cleanly and retries next cycle without false penalty.
    """
    try:
        records = await db.get_expired_tiktok_monitoring_records()
    except Exception as exc:
        logger.debug("Could not fetch expired TikTok monitoring records: %s", exc)
        return

    if not records:
        return

    provider = get_tiktok_provider()
    for record in records:
        user_id = int(record["user_id"])
        task_id = int(record["task_id"])
        task_type = (record.get("task_type") or "tt_follow").lower()
        tt_username = (record.get("tt_username") or "").strip().lstrip("@").lower()
        tt_user_id = str(record.get("tt_user_id") or "").strip()
        tt_sec_uid = str(record.get("tt_sec_uid") or "").strip()

        if task_type == "tt_follow":
            if not tt_username and not tt_user_id:
                await penalize_early_leave(bot, db, record)
                continue

            target_handle = (record.get("target_tt_handle") or "").strip().lstrip("@").lower()
            target_sec_uid = (record.get("target_tt_sec_uid") or "").strip() or None
            user_account = {
                "tt_user_id": tt_user_id,
                "tt_sec_uid": tt_sec_uid,
                "tt_username": tt_username,
                "is_private": bool(record.get("is_private", False)),
            }

            try:
                still_valid = (
                    await provider.check_following(
                        user_account,
                        target_handle,
                        target_sec_uid=target_sec_uid,
                    )
                    if (target_handle or target_sec_uid)
                    else True
                )
            except TikTokAccountNotFoundError:
                still_valid = False
            except (TikTokRateLimitError, TikTokProviderError) as exc:
                logger.warning(
                    "Temporary TikTok API error checking expired task #%s for user %s (@%s); "
                    "will retry next cycle: %s",
                    task_id,
                    user_id,
                    tt_username,
                    exc,
                )
                continue
            except Exception as exc:
                logger.warning(
                    "Unexpected error checking expired TikTok task #%s for user %s: %s",
                    task_id,
                    user_id,
                    exc,
                )
                continue
        else:
            # Comment and Like tasks were verified at claim time; mark safe upon expiry
            still_valid = True

        if still_valid:
            marked = await db.mark_user_task_completed_safe(record["user_task_id"])
            if marked:
                try:
                    await publish_user_event(user_id, "task_safe", {"task_id": task_id})
                except Exception as exc:
                    logger.debug(
                        "Could not publish TikTok task_safe event for %s: %s",
                        user_id,
                        exc,
                    )
        else:
            await penalize_early_leave(bot, db, record)

        await asyncio.sleep(0.25)


async def _run_daily_x_batch_sync(db: Database) -> None:
    """
    Refresh up to 50 stale X accounts (last_synced_at <= NOW() - 7 days)
    in a single `get_profiles_batch()` call at near-zero API cost.
    """
    try:
        interval_days = max(1, int(await db.get_setting("x_sync_interval_days", "7")))
        stale = await db.get_stale_x_accounts(interval_days=interval_days, limit=50)
    except Exception as exc:
        logger.debug("Could not fetch stale X accounts for batch sync: %s", exc)
        return

    if not stale:
        return

    by_x_id = {str(r["x_user_id"]): int(r["user_id"]) for r in stale if r.get("x_user_id")}
    if not by_x_id:
        return

    try:
        provider = get_x_provider()
        profiles = await provider.get_profiles_batch(list(by_x_id.keys()))
    except (XRateLimitError, XProviderError) as exc:
        logger.warning("Daily X batch sync skipped due to provider error: %s", exc)
        return
    except Exception as exc:
        logger.warning("Unexpected error in daily X batch sync: %s", exc)
        return

    refreshed = 0
    for profile in profiles:
        tg_uid = by_x_id.get(str(profile.x_user_id))
        if tg_uid is None:
            continue
        try:
            await db.update_user_x_sync(
                user_id=tg_uid,
                x_username=profile.username,
                display_name=profile.display_name,
                followers_count=profile.followers_count,
                following_count=profile.following_count,
                account_created_at=profile.created_at,
            )
            refreshed += 1
        except Exception as exc:
            logger.debug("Failed to save batch-synced X profile for user %s: %s", tg_uid, exc)

    if refreshed:
        logger.info("Daily X batch sync refreshed %d/%d stale account(s).", refreshed, len(stale))


# ------------------------------------------------------------------
# LAYER 2: 24/7 Async Background Worker (Auto-Finalizer + Sweeper)
# ------------------------------------------------------------------
async def run_leave_monitor_worker(bot: Bot, db: Database) -> None:
    """
    Runs every 10 minutes inside FastAPI lifespan / polling loop:
    1. Telegram Auto-Finalizer: marks expired Telegram 'monitoring' records as 'completed_safe'.
    2. Telegram Safety-Net Sweeper: checks active Telegram 'monitoring' records via get_chat_member
       at ~15 req/sec and penalizes missed early leaves.
    3. X (Twitter) End-of-Stay Verifier: checks expired X 'monitoring' records ONCE at expiry.
    4. Daily X Batch Sync: refreshes up to 50 stale (>7d) X profiles in 1 batch API call / day.
    """
    logger.info("24/7 Leave Monitor background worker started.")
    last_x_batch_sync_ts = 0.0
    while True:
        try:
            # 1. Telegram Auto-Finalizer
            finalized_rows = await db.finalize_expired_user_tasks_returning()
            if finalized_rows:
                logger.info(
                    "Auto-finalized %d expired Telegram task(s) as completed_safe.",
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

            # 2. Telegram Safety-Net Sweeper (strictly platform='telegram')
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

            # 3. X (Twitter) Single End-of-Stay Verification (expired tasks only)
            await _process_expired_x_tasks(bot, db)

            # 3b. TikTok Single End-of-Stay Verification (expired tasks only)
            await _process_expired_tiktok_tasks(bot, db)

            # 4. Daily X Profile Batch Sync (up to 50 stale accounts per day)
            now_mono = time.monotonic()
            if (now_mono - last_x_batch_sync_ts) >= DAILY_X_BATCH_SYNC_SECONDS:
                await _run_daily_x_batch_sync(db)
                last_x_batch_sync_ts = now_mono

        except asyncio.CancelledError:
            logger.info("24/7 Leave Monitor background worker stopped.")
            raise
        except Exception:
            logger.exception("Error in 24/7 Leave Monitor worker cycle; retrying in 10 minutes.")

        await asyncio.sleep(SWEEP_INTERVAL_SECONDS)
