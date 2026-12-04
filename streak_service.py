import asyncio
import logging
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Any, Optional
from zoneinfo import ZoneInfo

from aiogram import Bot

from db import Database
from notifications_service import send_daily_streak_reminder
from realtime import publish_user_event

logger = logging.getLogger(__name__)

DEFAULT_STREAK_REWARDS = [10, 15, 20, 30, 40, 50, 100]
VALID_REQUIREMENT_TYPES = ("none", "min_tasks", "min_ads", "task_or_ad")

REQUIREMENT_LABELS: dict[str, str] = {
    "none": "Free Tap (No requirement)",
    "min_tasks": "Complete Tasks Today",
    "min_ads": "Watch Ads Today",
    "task_or_ad": "Complete Task or Watch Ad",
}


class StreakCheckInError(Exception):
    """Structured error raised when a daily streak check-in cannot be completed."""

    def __init__(self, message: str, status_code: int = 400) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code


def parse_streak_rewards(csv_str: str) -> list[int]:
    """Parse 7-day TM rewards CSV into a clean 7-element positive int list."""
    parts: list[int] = []
    for raw in str(csv_str or "").split(","):
        s = raw.strip()
        if not s:
            continue
        try:
            val = int(float(s))
            if val > 0:
                parts.append(val)
        except ValueError:
            continue
    if not parts:
        return list(DEFAULT_STREAK_REWARDS)
    while len(parts) < 7:
        parts.append(parts[-1])
    return parts[:7]


def get_streak_config(settings: dict[str, str]) -> dict[str, Any]:
    """Extract normalized daily streak configuration from settings dict."""
    enabled = str(settings.get("streak_enabled", "true")).lower() == "true"
    rewards = parse_streak_rewards(settings.get("streak_rewards_csv", "10,15,20,30,40,50,100"))
    req_type = str(settings.get("streak_requirement_type", "none") or "none").strip().lower()
    if req_type not in VALID_REQUIREMENT_TYPES:
        req_type = "none"
    try:
        req_count = max(1, int(settings.get("streak_requirement_count", "1") or 1))
    except (TypeError, ValueError):
        req_count = 1
    reminder_enabled = str(settings.get("streak_reminder_enabled", "true")).lower() == "true"
    reminder_time = str(settings.get("streak_reminder_time", "19:30") or "19:30").strip()
    tz_name = str(settings.get("streak_timezone", "Asia/Dhaka") or "Asia/Dhaka").strip()

    return {
        "enabled": enabled,
        "rewards": rewards,
        "rewards_csv": ",".join(str(x) for x in rewards),
        "requirement_type": req_type,
        "requirement_count": req_count,
        "reminder_enabled": reminder_enabled,
        "reminder_time": reminder_time,
        "timezone": tz_name,
    }


def _safe_zone(tz_name: str) -> ZoneInfo | timezone:
    try:
        return ZoneInfo((tz_name or "Asia/Dhaka").strip())
    except Exception:
        return timezone.utc


def get_local_now(tz_name: str) -> datetime:
    return datetime.now(_safe_zone(tz_name))


def get_local_today(tz_name: str) -> date:
    """Return today's local date in `tz_name` (falling back to UTC if invalid)."""
    return get_local_now(tz_name).date()


def _reward_for_day(rewards: list[int], day_number: int) -> int:
    idx = min(max(1, int(day_number)) - 1, len(rewards) - 1)
    return int(rewards[idx])


def _format_requirement_description(req_type: str, req_count: int) -> str:
    n = max(1, int(req_count))
    if req_type == "min_tasks":
        noun = "valid task" if n == 1 else "valid tasks"
        return f"Complete {n} {noun} today to unlock check-in"
    if req_type == "min_ads":
        noun = "rewarded ad" if n == 1 else "rewarded ads"
        return f"Watch {n} {noun} today to unlock check-in"
    if req_type == "task_or_ad":
        noun = "task or ad" if n == 1 else "tasks/ads"
        return f"Complete {n} {noun} today to unlock check-in"
    return ""


async def get_user_streak_status(
    db: Database,
    user_id: int,
    settings: Optional[dict[str, str]] = None,
) -> dict[str, Any]:
    """
    Compute full daily streak & TM token status for `user_id`, including
    7-day milestone schedule and daily check-in requirement progress.
    """
    if settings is None:
        settings = await db.get_all_settings()
    cfg = get_streak_config(settings)
    today = get_local_today(cfg["timezone"])
    yesterday = today - timedelta(days=1)

    user = await db.get_user(int(user_id))
    if not user:
        return {
            "enabled": cfg["enabled"],
            "tm_balance": 0.0,
            "tm_total_earned": 0.0,
            "streak_days": 0,
            "best_streak": 0,
            "checked_in_today": False,
            "today_reward_tm": cfg["rewards"][0],
            "next_day_number": 1,
            "schedule": [
                {
                    "day": i + 1,
                    "reward_tm": cfg["rewards"][i],
                    "status": "today" if i == 0 else "upcoming",
                }
                for i in range(7)
            ],
            "requirement": {
                "type": cfg["requirement_type"],
                "required": cfg["requirement_count"] if cfg["requirement_type"] != "none" else 0,
                "current": 0,
                "met": cfg["requirement_type"] == "none",
                "description": _format_requirement_description(
                    cfg["requirement_type"], cfg["requirement_count"]
                ),
            },
            "can_checkin": False,
            "reminder_time": cfg["reminder_time"],
            "timezone": cfg["timezone"],
        }

    tm_balance = float(Decimal(user.get("tm_balance") or 0))
    tm_total_earned = float(Decimal(user.get("tm_total_earned") or 0))
    stored_streak = int(user.get("streak_days") or 0)
    best_streak = int(user.get("best_streak") or 0)
    streak_freezes = int(user.get("streak_freezes") or 0)
    two_days_ago = today - timedelta(days=2)
    last_checkin = user.get("last_checkin_date")
    if isinstance(last_checkin, datetime):
        last_checkin = last_checkin.date()

    checked_in_today = last_checkin == today
    freeze_will_apply = False
    if checked_in_today:
        effective_streak = max(1, stored_streak)
        next_day_number = effective_streak
    elif last_checkin == yesterday:
        effective_streak = max(0, stored_streak)
        next_day_number = effective_streak + 1
    elif last_checkin == two_days_ago and streak_freezes > 0 and stored_streak > 0:
        effective_streak = stored_streak
        next_day_number = effective_streak + 1
        freeze_will_apply = True
    else:
        effective_streak = 0
        next_day_number = 1

    today_reward_tm = _reward_for_day(cfg["rewards"], next_day_number)

    # Build 7-day schedule pills
    # If streak >= 7 and checked_in_today, all 7 pills are claimed.
    # If streak >= 7 and not checked_in_today, days 1..6 are claimed and day 7 is today's jackpot.
    schedule: list[dict[str, Any]] = []
    if checked_in_today:
        claimed_upto = min(effective_streak, 7)
        for i in range(7):
            day_num = i + 1
            schedule.append(
                {
                    "day": day_num,
                    "reward_tm": cfg["rewards"][i],
                    "status": "claimed" if day_num <= claimed_upto else "upcoming",
                }
            )
    else:
        today_slot = min(next_day_number, 7)
        for i in range(7):
            day_num = i + 1
            if day_num < today_slot:
                st = "claimed"
            elif day_num == today_slot:
                st = "today"
            else:
                st = "upcoming"
            schedule.append(
                {
                    "day": day_num,
                    "reward_tm": cfg["rewards"][i],
                    "status": st,
                }
            )

    # Evaluate today's check-in requirement
    req_type = cfg["requirement_type"]
    req_count = cfg["requirement_count"]
    current_count = 0
    met = True
    if req_type != "none":
        activity = await db.get_user_today_activity_counts(int(user_id), cfg["timezone"])
        if req_type == "min_tasks":
            current_count = int(activity.get("tasks_today", 0))
        elif req_type == "min_ads":
            current_count = int(activity.get("ads_today", 0))
        elif req_type == "task_or_ad":
            current_count = int(activity.get("tasks_today", 0)) + int(activity.get("ads_today", 0))
        met = current_count >= req_count

    can_checkin = bool(cfg["enabled"] and not checked_in_today and met)

    return {
        "enabled": cfg["enabled"],
        "tm_balance": tm_balance,
        "tm_total_earned": tm_total_earned,
        "streak_days": effective_streak,
        "best_streak": best_streak,
        "streak_freezes": streak_freezes,
        "freeze_will_apply": freeze_will_apply,
        "checked_in_today": checked_in_today,
        "today_reward_tm": today_reward_tm,
        "next_day_number": next_day_number,
        "schedule": schedule,
        "requirement": {
            "type": req_type,
            "required": req_count if req_type != "none" else 0,
            "current": current_count,
            "met": met,
            "description": _format_requirement_description(req_type, req_count),
        },
        "can_checkin": can_checkin,
        "reminder_time": cfg["reminder_time"],
        "timezone": cfg["timezone"],
    }


async def perform_daily_checkin(db: Database, user_id: int) -> dict[str, Any]:
    """
    Atomically perform today's daily streak check-in under a Redis lock,
    crediting `TM` tokens, auto-consuming 1 Streak Freeze Shield if 1 day was missed,
    and recording a `tm_transactions` row.
    """
    assert db.pool is not None
    lock_key = f"lock:streak:{int(user_id)}"
    acquired = await db.acquire_lock(lock_key, ttl=8)
    if not acquired:
        raise StreakCheckInError("Check-in is already in progress. Please wait a moment.", 429)

    try:
        settings = await db.get_all_settings()
        cfg = get_streak_config(settings)
        if not cfg["enabled"]:
            raise StreakCheckInError("Daily Streak check-in is currently paused.", 400)

        status = await get_user_streak_status(db, int(user_id), settings=settings)
        if status["checked_in_today"]:
            raise StreakCheckInError("You have already checked in today! Come back tomorrow.", 400)

        req = status["requirement"]
        if not req["met"]:
            desc = req.get("description") or "Complete today's activity requirement first."
            raise StreakCheckInError(
                f"{desc} ({req['current']}/{req['required']}).",
                400,
            )

        today = get_local_today(cfg["timezone"])
        yesterday = today - timedelta(days=1)
        two_days_ago = today - timedelta(days=2)
        new_streak = int(status["streak_days"]) + 1
        reward_tm = Decimal(str(_reward_for_day(cfg["rewards"], new_streak)))

        async with db.pool.acquire() as conn:
            async with conn.transaction():
                row = await conn.fetchrow(
                    """
                    UPDATE users
                    SET streak_days = CASE
                            WHEN last_checkin_date = $3 THEN COALESCE(streak_days, 0) + 1
                            WHEN last_checkin_date = $5 AND COALESCE(streak_freezes, 0) > 0 AND COALESCE(streak_days, 0) > 0
                                THEN COALESCE(streak_days, 0) + 1
                            ELSE 1
                        END,
                        best_streak = GREATEST(
                            COALESCE(best_streak, 0),
                            CASE
                                WHEN last_checkin_date = $3 THEN COALESCE(streak_days, 0) + 1
                                WHEN last_checkin_date = $5 AND COALESCE(streak_freezes, 0) > 0 AND COALESCE(streak_days, 0) > 0
                                    THEN COALESCE(streak_days, 0) + 1
                                ELSE 1
                            END
                        ),
                        streak_freezes = CASE
                            WHEN last_checkin_date = $5 AND COALESCE(streak_freezes, 0) > 0 AND COALESCE(streak_days, 0) > 0
                                THEN COALESCE(streak_freezes, 0) - 1
                            ELSE COALESCE(streak_freezes, 0)
                        END,
                        last_checkin_date = $2,
                        tm_balance = COALESCE(tm_balance, 0) + $4,
                        tm_total_earned = COALESCE(tm_total_earned, 0) + $4,
                        last_active_at = NOW()
                    WHERE user_id = $1
                      AND is_banned = FALSE
                      AND last_checkin_date IS DISTINCT FROM $2
                    RETURNING streak_days, best_streak, tm_balance, tm_total_earned,
                              COALESCE(streak_freezes, 0) AS streak_freezes
                    """,
                    int(user_id),
                    today,
                    yesterday,
                    reward_tm,
                    two_days_ago,
                )
                if not row:
                    raise StreakCheckInError(
                        "You have already checked in today! Come back tomorrow.", 400
                    )

                final_streak = int(row["streak_days"])
                final_tm_balance = float(Decimal(row["tm_balance"]))
                freeze_used = bool(status.get("freeze_will_apply")) and (
                    int(row["streak_freezes"]) < int(status.get("streak_freezes") or 0)
                )

                note = (
                    f"Day {final_streak} daily streak check-in (🛡️ Streak Freeze Shield applied)"
                    if freeze_used
                    else f"Day {final_streak} daily streak check-in"
                )
                await conn.execute(
                    """
                    INSERT INTO tm_transactions (user_id, amount, tx_type, note)
                    VALUES ($1, $2, 'daily_streak', $3)
                    """,
                    int(user_id),
                    reward_tm,
                    note,
                )

        updated_status = await get_user_streak_status(db, int(user_id), settings=settings)

        # Real-time WebSocket update
        try:
            await publish_user_event(int(user_id), "streak_updated", updated_status)
        except Exception as exc:
            logger.debug("Could not publish streak_updated for %s: %s", user_id, exc)

        return {
            "ok": True,
            "reward_tm": float(reward_tm),
            "streak_days": final_streak,
            "tm_balance": final_tm_balance,
            "freeze_used": freeze_used,
            "streak_freezes": int(row["streak_freezes"]),
            "status": updated_status,
        }
    finally:
        await db.release_lock(lock_key)


# ------------------------------------------------------------------
# Background 19:30 Daily Streak Reminder Scheduler
# ------------------------------------------------------------------
def _parse_hhmm(hhmm: str) -> tuple[int, int]:
    try:
        parts = str(hhmm or "19:30").strip().split(":")
        h = max(0, min(23, int(parts[0])))
        m = max(0, min(59, int(parts[1])))
        return h, m
    except Exception:
        return 19, 30


async def run_streak_reminder_scheduler(bot: Bot, db: Database) -> None:
    """
    Resilient background loop (runs every 60s) that dispatches daily check-in reminders
    between `streak_reminder_time` (default 19:30) and 23:50 local time in `streak_timezone`.
    """
    logger.info("Daily Streak Reminder scheduler started.")
    while True:
        try:
            await asyncio.sleep(60)
            if db.pool is None:
                continue

            settings = await db.get_all_settings()
            cfg = get_streak_config(settings)
            if not cfg["enabled"] or not cfg["reminder_enabled"]:
                continue

            now_local = get_local_now(cfg["timezone"])
            target_h, target_m = _parse_hhmm(cfg["reminder_time"])
            now_minutes = now_local.hour * 60 + now_local.minute
            target_minutes = target_h * 60 + target_m
            window_end_minutes = 23 * 60 + 50

            if not (target_minutes <= now_minutes <= window_end_minutes):
                continue

            # Short distributed lock so multiple workers never send duplicates
            lock_acquired = await db.acquire_lock("lock:streak_reminder_tick", ttl=55)
            if not lock_acquired:
                continue

            today = now_local.date()
            yesterday = today - timedelta(days=1)
            candidates = await db.get_streak_reminder_candidates(
                today_date=today,
                include_zero_streak=True,
                limit=400,
            )
            if not candidates:
                continue

            req_desc = _format_requirement_description(
                cfg["requirement_type"], cfg["requirement_count"]
            )
            sent_ids: list[int] = []
            processed_ids: list[int] = []

            for cand in candidates:
                uid = int(cand["user_id"])
                stored_streak = int(cand.get("streak_days") or 0)
                last_ci = cand.get("last_checkin_date")
                if isinstance(last_ci, datetime):
                    last_ci = last_ci.date()

                effective_streak = stored_streak if last_ci == yesterday else 0
                today_reward = _reward_for_day(cfg["rewards"], effective_streak + 1)

                outcome = await send_daily_streak_reminder(
                    bot=bot,
                    user_id=uid,
                    streak_days=effective_streak,
                    today_reward_tm=today_reward,
                    requirement_description=req_desc,
                )
                processed_ids.append(uid)
                if outcome == "sent":
                    sent_ids.append(uid)

                # Mark in batches of 25 to avoid re-sending if container restarts mid-batch
                if len(processed_ids) >= 25:
                    await db.mark_streak_reminder_sent(processed_ids, today)
                    processed_ids.clear()

                await asyncio.sleep(0.05)

            if processed_ids:
                await db.mark_streak_reminder_sent(processed_ids, today)

            if sent_ids:
                logger.info(
                    "Daily Streak reminders dispatched: sent=%d / candidates=%d (tz=%s)",
                    len(sent_ids),
                    len(candidates),
                    cfg["timezone"],
                )
        except asyncio.CancelledError:
            logger.info("Daily Streak Reminder scheduler stopped.")
            raise
        except Exception as exc:
            logger.warning("Daily Streak Reminder scheduler tick error: %s", exc)
            await asyncio.sleep(10)
