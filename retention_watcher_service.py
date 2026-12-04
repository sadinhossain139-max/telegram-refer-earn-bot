import asyncio
import logging
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from html import escape
from typing import Any, Optional

from aiogram import Bot
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError, TelegramRetryAfter

from channels import parse_chat_id
from db import Database
from emojis import e
from realtime import publish_user_event

logger = logging.getLogger(__name__)

BOT_REMOVED_PATTERNS = (
    "chat not found",
    "bot was kicked",
    "bot is not a member",
    "member list is inaccessible",
    "have no rights",
    "not enough rights",
    "channel_private",
    "channel is private",
    "chat_admin_required",
    "group chat was deactivated",
    "chat_id is empty",
)


def _is_bot_access_error(exc: Exception) -> bool:
    if isinstance(exc, TelegramForbiddenError):
        return True
    msg = str(exc).lower()
    return any(pat in msg for pat in BOT_REMOVED_PATTERNS)


async def register_retention_watch(
    db: Database,
    user_id: int,
    task_id: int,
    client_order_id: Optional[int],
    chat_id: str,
    task_title: str,
    reward_usdt: Decimal,
    retention_hours: int = 24,
) -> bool:
    """
    Register a Telegram channel/group task completion for anti-leave retention monitoring.
    Idempotent via UNIQUE (user_id, task_id) ON CONFLICT DO NOTHING.
    """
    assert db.pool is not None
    clean_chat = str(chat_id or "").strip()
    hours = int(retention_hours or 0)
    if not clean_chat or hours <= 0:
        return False

    now = datetime.now(timezone.utc)
    expires_at = now + timedelta(hours=hours)
    res = await db.pool.execute(
        """
        INSERT INTO task_retention_watches
            (user_id, task_id, client_order_id, chat_id, task_title,
             reward_usdt, retention_hours, joined_at, expires_at, status)
        VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, 'watching')
        ON CONFLICT (user_id, task_id) DO NOTHING
        """,
        int(user_id),
        int(task_id),
        int(client_order_id) if client_order_id is not None else None,
        clean_chat,
        (task_title or "Telegram Channel Task")[:200],
        Decimal(reward_usdt).quantize(Decimal("0.0001")),
        hours,
        now,
        expires_at,
    )
    return res.endswith("1")


async def execute_early_leave_clawback(
    db: Database,
    watch_id: int,
    max_warnings: int = 5,
    reopen_slot: bool = True,
    restrict_on_max: bool = True,
) -> Optional[dict[str, Any]]:
    """
    Atomically claw back an early-leaver's task reward, increment Account Health warnings,
    restrict account if max_warnings is reached, and reopen the task/client order slot.
    """
    assert db.pool is not None
    async with db.pool.acquire() as conn:
        async with conn.transaction():
            watch = await conn.fetchrow(
                """
                SELECT * FROM task_retention_watches
                WHERE id = $1
                FOR UPDATE
                """,
                int(watch_id),
            )
            if not watch or str(watch["status"] or "").lower() != "watching":
                return None

            user_id = int(watch["user_id"])
            task_id = int(watch["task_id"])
            client_order_id = watch["client_order_id"]
            reward_usdt = Decimal(watch["reward_usdt"] or 0).quantize(Decimal("0.0001"))
            retention_hours = int(watch["retention_hours"] or 24)
            task_title = str(watch["task_title"] or f"Task #{task_id}")

            # 1. Mark watch clawed back
            await conn.execute(
                """
                UPDATE task_retention_watches
                SET status = 'clawed_back',
                    clawback_at = NOW(),
                    last_checked_at = NOW()
                WHERE id = $1
                """,
                int(watch_id),
            )

            # 2. Mark user_tasks penalized (keep UNIQUE (user_id, task_id) so leaver cannot re-claim)
            await conn.execute(
                """
                UPDATE user_tasks
                SET status = 'penalized'
                WHERE user_id = $1 AND task_id = $2
                """,
                user_id,
                task_id,
            )

            # 3. Deduct reward safely & increment warning_count (and legacy warnings_count)
            user_row = await conn.fetchrow(
                """
                UPDATE users
                SET balance = GREATEST(0, COALESCE(balance, 0) - $2),
                    warning_count = COALESCE(warning_count, 0) + 1,
                    warnings_count = COALESCE(warning_count, 0) + 1,
                    clawback_total_usdt = COALESCE(clawback_total_usdt, 0) + $2
                WHERE user_id = $1
                RETURNING balance, warning_count, trust_status
                """,
                user_id,
                reward_usdt,
            )
            if not user_row:
                return None

            new_balance = Decimal(user_row["balance"] or 0)
            new_warning_count = int(user_row["warning_count"] or 1)
            restricted_now = False

            # 4. Restrict at max warnings
            if restrict_on_max and new_warning_count >= max(1, int(max_warnings)):
                await conn.execute(
                    """
                    UPDATE users
                    SET trust_status = 'duplicate',
                        duplicate_reason = 'max_leave_warnings',
                        max_warnings_reached_at = COALESCE(max_warnings_reached_at, NOW())
                    WHERE user_id = $1
                      AND COALESCE(trust_status, 'organic') <> 'whitelisted'
                    """,
                    user_id,
                )
                restricted_now = True

            # 5. Log warning
            await conn.execute(
                """
                INSERT INTO user_warnings_log
                    (user_id, reason, task_id, clawback_usdt, note, pardoned)
                VALUES ($1, 'early_channel_leave', $2, $3, $4, FALSE)
                """,
                user_id,
                task_id,
                reward_usdt,
                f"Left '{task_title}' before {retention_hours}h retention period",
            )

            # 6. Reopen 1 slot on task (and parent client_order if it had just completed)
            if reopen_slot:
                task_row = await conn.fetchrow(
                    """
                    UPDATE tasks
                    SET current_users = GREATEST(0, COALESCE(current_users, 0) - 1),
                        is_active = CASE
                            WHEN max_users > 0 AND GREATEST(0, COALESCE(current_users, 0) - 1) < max_users
                            THEN TRUE
                            ELSE is_active
                        END
                    WHERE id = $1
                    RETURNING id, client_order_id, is_active, current_users, max_users
                    """,
                    task_id,
                )
                effective_order_id = client_order_id or (task_row["client_order_id"] if task_row else None)
                if effective_order_id:
                    await conn.execute(
                        """
                        UPDATE client_orders
                        SET status = 'live',
                            updated_at = NOW()
                        WHERE id = $1 AND status = 'completed'
                        """,
                        int(effective_order_id),
                    )

    return {
        "watch_id": int(watch_id),
        "user_id": user_id,
        "task_id": task_id,
        "task_title": task_title,
        "retention_hours": retention_hours,
        "reward_usdt": reward_usdt,
        "new_balance": new_balance,
        "warning_count": new_warning_count,
        "max_warnings": max(1, int(max_warnings)),
        "restricted_now": restricted_now,
    }


async def run_antileave_watcher_tick(db: Database, main_bot: Bot) -> dict[str, int]:
    """
    Scan up to 40 active Telegram retention watches due for re-check or expiry.
    Zero false penalties when bot is removed or channel is inaccessible.
    """
    stats = {"checked": 0, "passed": 0, "clawed_back": 0, "skipped_bot_removed": 0, "errors": 0}
    lock_key = "lock:antileave_watcher"
    acquired = await db.acquire_lock(lock_key, ttl=240)
    if not acquired:
        return stats

    try:
        settings = await db.get_all_settings()
        if str(settings.get("antileave_enabled", "true")).strip().lower() != "true":
            return stats

        try:
            check_interval = max(5, int(settings.get("antileave_check_interval_minutes", "60")))
        except Exception:
            check_interval = 60
        try:
            max_warnings = max(1, int(settings.get("antileave_max_warnings", "5")))
        except Exception:
            max_warnings = 5
        reopen_slot = str(settings.get("antileave_reopen_slot", "true")).strip().lower() == "true"
        restrict_on_max = str(settings.get("antileave_restrict_on_max", "true")).strip().lower() == "true"

        assert db.pool is not None
        watches = await db.pool.fetch(
            """
            SELECT * FROM task_retention_watches
            WHERE status = 'watching'
              AND (
                  last_checked_at IS NULL
                  OR last_checked_at <= NOW() - make_interval(mins => $1)
                  OR expires_at <= NOW()
              )
            ORDER BY expires_at ASC
            LIMIT 40
            """,
            check_interval,
        )
        if not watches:
            return stats

        now = datetime.now(timezone.utc)
        for watch in watches:
            wid = int(watch["id"])
            uid = int(watch["user_id"])
            raw_chat = str(watch["chat_id"] or "").strip()
            if not raw_chat:
                await db.pool.execute(
                    "UPDATE task_retention_watches SET status = 'skipped_bot_removed', last_checked_at = NOW() WHERE id = $1",
                    wid,
                )
                stats["skipped_bot_removed"] += 1
                continue

            stats["checked"] += 1
            chat_ref = parse_chat_id(raw_chat)
            member = None
            try:
                member = await main_bot.get_chat_member(chat_id=chat_ref, user_id=uid)
            except TelegramRetryAfter as exc:
                await asyncio.sleep(min(float(exc.retry_after) + 0.5, 10.0))
                try:
                    member = await main_bot.get_chat_member(chat_id=chat_ref, user_id=uid)
                except Exception as retry_exc:
                    if _is_bot_access_error(retry_exc):
                        await db.pool.execute(
                            "UPDATE task_retention_watches SET status = 'skipped_bot_removed', last_checked_at = NOW() WHERE id = $1",
                            wid,
                        )
                        stats["skipped_bot_removed"] += 1
                    else:
                        stats["errors"] += 1
                    continue
            except (TelegramForbiddenError, TelegramBadRequest) as exc:
                if _is_bot_access_error(exc):
                    await db.pool.execute(
                        "UPDATE task_retention_watches SET status = 'skipped_bot_removed', last_checked_at = NOW() WHERE id = $1",
                        wid,
                    )
                    stats["skipped_bot_removed"] += 1
                else:
                    logger.debug("Anti-leave check BadRequest for watch #%s: %s", wid, exc)
                    await db.pool.execute(
                        "UPDATE task_retention_watches SET last_checked_at = NOW() WHERE id = $1",
                        wid,
                    )
                    stats["errors"] += 1
                await asyncio.sleep(0.07)
                continue
            except Exception as exc:
                logger.debug("Anti-leave unexpected error for watch #%s: %s", wid, exc)
                stats["errors"] += 1
                await asyncio.sleep(0.07)
                continue

            m_status = str(getattr(member, "status", "") or "").lower()
            is_member_flag = getattr(member, "is_member", True)

            is_still_member: Optional[bool] = None
            if m_status in ("member", "administrator", "creator"):
                is_still_member = True
            elif m_status == "restricted":
                is_still_member = bool(is_member_flag)
            elif m_status in ("left", "kicked"):
                is_still_member = False

            if is_still_member is True:
                expires_at = watch["expires_at"]
                if expires_at is not None and expires_at.tzinfo is None:
                    expires_at = expires_at.replace(tzinfo=timezone.utc)
                if expires_at is not None and now >= expires_at:
                    await db.pool.execute(
                        "UPDATE task_retention_watches SET status = 'passed', last_checked_at = NOW() WHERE id = $1",
                        wid,
                    )
                    await db.pool.execute(
                        "UPDATE user_tasks SET status = 'completed_safe' WHERE user_id = $1 AND task_id = $2 AND status = 'monitoring'",
                        uid,
                        int(watch["task_id"]),
                    )
                    stats["passed"] += 1
                else:
                    await db.pool.execute(
                        "UPDATE task_retention_watches SET last_checked_at = NOW() WHERE id = $1",
                        wid,
                    )
            elif is_still_member is False:
                res = await execute_early_leave_clawback(
                    db=db,
                    watch_id=wid,
                    max_warnings=max_warnings,
                    reopen_slot=reopen_slot,
                    restrict_on_max=restrict_on_max,
                )
                if res:
                    stats["clawed_back"] += 1
                    try:
                        await main_bot.send_message(
                            chat_id=uid,
                            text=(
                                f"<b>⚠️ Early Channel Leave Detected</b>\n\n"
                                f"<blockquote>"
                                f"📌 <b>Task:</b> {escape(res['task_title'])}\n"
                                f"⏳ <b>Required Hold:</b> <code>{res['retention_hours']}h</code>\n"
                                f"💸 <b>Reward Reversed:</b> <code>-${res['reward_usdt']:.4f} USDT</code>\n"
                                f"🛡️ <b>Account Health:</b> <code>{res['warning_count']}/{res['max_warnings']} Warnings</code>"
                                f"</blockquote>\n\n"
                                f"<i>Please stay subscribed for the full hold period. "
                                f"Reaching {res['max_warnings']} warnings restricts access to organic tasks and instant payouts.</i>"
                            ),
                            disable_web_page_preview=True,
                        )
                    except Exception as dm_exc:
                        logger.debug("Could not DM user %s about early leave warning: %s", uid, dm_exc)

                    try:
                        await publish_user_event(
                            uid,
                            "balance_updated",
                            {
                                "balance": float(res["new_balance"]),
                                "reason": "early_leave_clawback",
                                "amount": -float(res["reward_usdt"]),
                                "warning_count": res["warning_count"],
                            },
                        )
                    except Exception:
                        pass

            # Rate-limit ~15 Telegram API calls/sec
            await asyncio.sleep(0.07)

        return stats
    finally:
        await db.release_lock(lock_key)


async def run_antileave_watcher_loop(bot: Bot, db: Database) -> None:
    """Background loop waking every 5 minutes to process Telegram anti-leave watches."""
    logger.info("Anti-Leave Retention Watcher scheduler started.")
    await asyncio.sleep(20)
    while True:
        try:
            res = await run_antileave_watcher_tick(db, bot)
            if res["checked"] > 0:
                logger.info(
                    "Anti-Leave tick: checked=%s passed=%s clawed_back=%s skipped=%s",
                    res["checked"],
                    res["passed"],
                    res["clawed_back"],
                    res["skipped_bot_removed"],
                )
        except asyncio.CancelledError:
            logger.info("Anti-Leave Retention Watcher scheduler stopped.")
            raise
        except Exception as exc:
            logger.warning("Anti-Leave watcher loop error: %s", exc)
        await asyncio.sleep(300)


# ------------------------------------------------------------------
# Admin & Mini App Health Queries
# ------------------------------------------------------------------
async def get_antileave_admin_stats(db: Database) -> dict[str, Any]:
    assert db.pool is not None
    settings = await db.get_all_settings()
    try:
        max_w = max(1, int(settings.get("antileave_max_warnings", "5")))
    except Exception:
        max_w = 5

    row = await db.pool.fetchrow(
        """
        SELECT
            COUNT(*) FILTER (WHERE status = 'watching')::INT AS active_watches,
            COUNT(*) FILTER (WHERE status = 'passed' AND last_checked_at >= NOW() - INTERVAL '24 hours')::INT AS passed_24h,
            COUNT(*) FILTER (WHERE status = 'clawed_back')::INT AS clawed_back_total,
            COALESCE(SUM(reward_usdt) FILTER (WHERE status = 'clawed_back'), 0) AS clawed_back_usdt,
            COUNT(*) FILTER (WHERE status = 'skipped_bot_removed')::INT AS skipped_bot_removed
        FROM task_retention_watches
        """
    )
    restricted_count = await db.pool.fetchval(
        "SELECT COUNT(*)::INT FROM users WHERE COALESCE(warning_count, 0) >= $1",
        max_w,
    )
    return {
        "active_watches": int((row["active_watches"] if row else 0) or 0),
        "passed_24h": int((row["passed_24h"] if row else 0) or 0),
        "clawed_back_total": int((row["clawed_back_total"] if row else 0) or 0),
        "clawed_back_usdt": Decimal((row["clawed_back_usdt"] if row else 0) or 0),
        "skipped_bot_removed": int((row["skipped_bot_removed"] if row else 0) or 0),
        "restricted_users": int(restricted_count or 0),
        "max_warnings": max_w,
    }


async def list_warned_users(db: Database, limit: int = 12) -> list[dict[str, Any]]:
    assert db.pool is not None
    rows = await db.pool.fetch(
        """
        SELECT user_id, username, full_name,
               COALESCE(warning_count, 0) AS warning_count,
               COALESCE(clawback_total_usdt, 0) AS clawback_total_usdt,
               COALESCE(trust_status, 'organic') AS trust_status,
               max_warnings_reached_at
        FROM users
        WHERE COALESCE(warning_count, 0) > 0
        ORDER BY warning_count DESC, clawback_total_usdt DESC
        LIMIT $1
        """,
        max(1, int(limit)),
    )
    return [dict(r) for r in rows]


async def pardon_user_warnings(
    db: Database, user_id: int, admin_id: int
) -> Optional[dict[str, Any]]:
    """Reset a user's warnings to 0/5, mark warning logs pardoned, and restore organic trust if restricted by warnings."""
    assert db.pool is not None
    async with db.pool.acquire() as conn:
        async with conn.transaction():
            row = await conn.fetchrow(
                """
                UPDATE users
                SET warning_count = 0,
                    warnings_count = 0,
                    max_warnings_reached_at = NULL,
                    trust_status = CASE
                        WHEN duplicate_reason = 'max_leave_warnings' THEN 'organic'
                        ELSE trust_status
                    END,
                    duplicate_reason = CASE
                        WHEN duplicate_reason = 'max_leave_warnings' THEN NULL
                        ELSE duplicate_reason
                    END
                WHERE user_id = $1
                RETURNING user_id, username, full_name, warning_count, trust_status
                """,
                int(user_id),
            )
            if not row:
                return None
            await conn.execute(
                """
                UPDATE user_warnings_log
                SET pardoned = TRUE
                WHERE user_id = $1 AND pardoned = FALSE
                """,
                int(user_id),
            )
    return dict(row)


async def get_user_account_health(db: Database, user_id: int) -> dict[str, Any]:
    """Return Account Health metrics, active retention holds, and recent warnings for Mini App."""
    assert db.pool is not None
    settings = await db.get_all_settings()
    try:
        max_w = max(1, int(settings.get("antileave_max_warnings", "5")))
    except Exception:
        max_w = 5

    u_row = await db.pool.fetchrow(
        """
        SELECT COALESCE(warning_count, 0) AS warning_count,
               COALESCE(clawback_total_usdt, 0) AS clawback_total_usdt,
               COALESCE(trust_status, 'organic') AS trust_status,
               max_warnings_reached_at
        FROM users
        WHERE user_id = $1
        """,
        int(user_id),
    )
    warning_count = int((u_row["warning_count"] if u_row else 0) or 0)
    clawback_total = float(Decimal((u_row["clawback_total_usdt"] if u_row else 0) or 0))
    trust_status = str((u_row["trust_status"] if u_row else "organic") or "organic")

    if warning_count >= max_w:
        status_label = "Restricted"
    elif warning_count >= max(1, max_w - 2):
        status_label = "Caution"
    elif warning_count > 0:
        status_label = "Caution"
    else:
        status_label = "Healthy"

    now = datetime.now(timezone.utc)
    watch_rows = await db.pool.fetch(
        """
        SELECT id, task_id, chat_id, task_title, reward_usdt, retention_hours, joined_at, expires_at
        FROM task_retention_watches
        WHERE user_id = $1
          AND status = 'watching'
          AND expires_at > NOW()
        ORDER BY expires_at ASC
        LIMIT 25
        """,
        int(user_id),
    )
    active_watches = []
    for w in watch_rows:
        exp = w["expires_at"]
        if exp and exp.tzinfo is None:
            exp = exp.replace(tzinfo=timezone.utc)
        rem_sec = max(0, int((exp - now).total_seconds())) if exp else 0
        active_watches.append({
            "id": int(w["id"]),
            "task_id": int(w["task_id"]),
            "chat_id": w["chat_id"],
            "task_title": w["task_title"] or f"Task #{w['task_id']}",
            "reward_usdt": float(Decimal(w["reward_usdt"] or 0)),
            "retention_hours": int(w["retention_hours"] or 24),
            "expires_at": exp.isoformat() if exp else None,
            "seconds_remaining": rem_sec,
        })

    warn_rows = await db.pool.fetch(
        """
        SELECT id, reason, task_id, clawback_usdt, note, pardoned, created_at
        FROM user_warnings_log
        WHERE user_id = $1
        ORDER BY created_at DESC
        LIMIT 10
        """,
        int(user_id),
    )
    warnings = []
    for wr in warn_rows:
        ca = wr["created_at"]
        if ca and ca.tzinfo is None:
            ca = ca.replace(tzinfo=timezone.utc)
        warnings.append({
            "id": int(wr["id"]),
            "reason": wr["reason"],
            "task_id": int(wr["task_id"]) if wr["task_id"] is not None else None,
            "clawback_usdt": float(Decimal(wr["clawback_usdt"] or 0)),
            "note": wr["note"] or "",
            "pardoned": bool(wr["pardoned"]),
            "created_at": ca.isoformat() if ca else None,
        })

    return {
        "warning_count": warning_count,
        "max_warnings": max_w,
        "status_label": status_label,
        "trust_status": trust_status,
        "clawback_total_usdt": clawback_total,
        "active_hold_count": len(active_watches),
        "active_watches": active_watches,
        "warnings": warnings,
    }
