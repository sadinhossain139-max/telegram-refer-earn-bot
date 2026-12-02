import json
import logging
import time
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Any, Optional

from aiogram import Bot

from db import Database
from realtime import publish_user_event
from rewards_service import credit_task_commission

logger = logging.getLogger(__name__)

VALID_S2S_AD_TYPES = ("rewarded", "task")
REWARDED_CD_PREFIX = "ads:cd:rewarded:"
INTERSTITIAL_CD_PREFIX = "ads:cd:int:"
S2S_LOCK_PREFIX = "lock:adsgram:"

# In-memory fallback for cooldown keys when Redis is unavailable
_cooldown_fallback: dict[str, float] = {}


def _to_bool(val: Any, default: bool = False) -> bool:
    if val is None:
        return default
    if isinstance(val, bool):
        return val
    return str(val).strip().lower() in ("true", "1", "yes", "on")


def _to_int(val: Any, default: int = 0, minimum: int = 0) -> int:
    try:
        parsed = int(str(val).strip())
        return max(minimum, parsed)
    except (TypeError, ValueError):
        return max(minimum, default)


def _to_decimal(val: Any, default: str = "0") -> Decimal:
    try:
        d = Decimal(str(val).strip())
        if d.is_nan() or d.is_infinite() or d < 0:
            return Decimal(default)
        return d.quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)
    except (InvalidOperation, TypeError, ValueError):
        return Decimal(default)


def get_ads_config(settings: dict[str, str]) -> dict[str, Any]:
    """
    Normalize all `ads_*` settings into typed booleans, ints, Decimals, and block IDs.
    """
    master_enabled = _to_bool(settings.get("ads_enabled", "true"), default=True)
    commission_enabled = _to_bool(settings.get("ads_commission_enabled", "false"), default=False)

    rewarded_enabled = _to_bool(settings.get("ads_rewarded_enabled", "true"), default=True)
    rewarded_block_id = str(settings.get("ads_rewarded_block_id", "") or "").strip()
    rewarded_payout = _to_decimal(settings.get("ads_rewarded_payout", "0.0005"), "0.0005")
    rewarded_daily_limit = _to_int(settings.get("ads_rewarded_daily_limit", "15"), default=15, minimum=0)
    rewarded_cooldown_sec = _to_int(settings.get("ads_rewarded_cooldown_sec", "60"), default=60, minimum=0)

    task_enabled = _to_bool(settings.get("ads_task_enabled", "true"), default=True)
    task_block_id = str(settings.get("ads_task_block_id", "") or "").strip()
    task_payout = _to_decimal(settings.get("ads_task_payout", "0.0010"), "0.0010")
    task_daily_limit = _to_int(settings.get("ads_task_daily_limit", "20"), default=20, minimum=0)

    interstitial_enabled = _to_bool(settings.get("ads_interstitial_enabled", "true"), default=True)
    interstitial_block_id = str(settings.get("ads_interstitial_block_id", "") or "").strip()
    interstitial_cooldown_sec = _to_int(
        settings.get("ads_interstitial_cooldown_sec", "600"), default=600, minimum=0
    )
    interstitial_every_n_tasks = _to_int(
        settings.get("ads_interstitial_every_n_tasks", "3"), default=3, minimum=1
    )

    return {
        "enabled": master_enabled,
        "commission_enabled": commission_enabled,
        "rewarded": {
            "enabled": rewarded_enabled,
            "block_id": rewarded_block_id,
            "payout": rewarded_payout,
            "daily_limit": rewarded_daily_limit,
            "cooldown_sec": rewarded_cooldown_sec,
        },
        "task": {
            "enabled": task_enabled,
            "block_id": task_block_id,
            "payout": task_payout,
            "daily_limit": task_daily_limit,
        },
        "interstitial": {
            "enabled": interstitial_enabled,
            "block_id": interstitial_block_id,
            "cooldown_sec": interstitial_cooldown_sec,
            "every_n_tasks": interstitial_every_n_tasks,
        },
    }


async def _get_cooldown_remaining(db: Database, key: str) -> int:
    """Return remaining TTL in seconds for a cooldown key (0 if inactive)."""
    if db.redis:
        try:
            ttl = await db.redis.ttl(key)
            if ttl is not None and int(ttl) > 0:
                return int(ttl)
            return 0
        except Exception as exc:
            logger.debug("Redis ttl(%s) failed: %s", key, exc)

    exp = _cooldown_fallback.get(key, 0.0)
    remaining = int(exp - time.time())
    if remaining > 0:
        return remaining
    _cooldown_fallback.pop(key, None)
    return 0


async def _set_cooldown(db: Database, key: str, ttl_seconds: int) -> None:
    """Set a cooldown key with TTL in Redis (or in-memory fallback)."""
    if ttl_seconds <= 0:
        return
    if db.redis:
        try:
            await db.redis.setex(key, int(ttl_seconds), "1")
            return
        except Exception as exc:
            logger.debug("Redis setex(%s) failed: %s", key, exc)
    _cooldown_fallback[key] = time.time() + int(ttl_seconds)


def _sanitize_external_ref(raw_query: Optional[dict[str, Any]]) -> Optional[str]:
    """Serialize callback query/metadata for auditing while stripping secrets."""
    if not raw_query:
        return None
    cleaned = {
        str(k): str(v)
        for k, v in raw_query.items()
        if str(k).lower() not in ("secret", "token", "signature_secret")
    }
    if not cleaned:
        return None
    try:
        serialized = json.dumps(cleaned, separators=(",", ":"), sort_keys=True)
        return serialized[:1000]
    except Exception:
        return None


async def get_user_ads_status(db: Database, user_id: int) -> dict[str, Any]:
    """
    Build the full AdsGram availability and quota status for a user.
    """
    settings = await db.get_all_settings()
    cfg = get_ads_config(settings)

    master_enabled: bool = cfg["enabled"]
    r_cfg = cfg["rewarded"]
    t_cfg = cfg["task"]
    i_cfg = cfg["interstitial"]

    rewarded_used = await db.get_user_daily_ad_count(user_id, "rewarded")
    task_used = await db.get_user_daily_ad_count(user_id, "task")

    rewarded_cd_rem = await _get_cooldown_remaining(db, f"{REWARDED_CD_PREFIX}{user_id}")
    interstitial_cd_rem = await _get_cooldown_remaining(db, f"{INTERSTITIAL_CD_PREFIX}{user_id}")

    rewarded_limit = r_cfg["daily_limit"]
    rewarded_remaining = max(0, rewarded_limit - rewarded_used)
    rewarded_enabled = master_enabled and r_cfg["enabled"]
    rewarded_can_watch = (
        rewarded_enabled
        and bool(r_cfg["block_id"])
        and rewarded_remaining > 0
        and rewarded_cd_rem == 0
    )

    task_limit = t_cfg["daily_limit"]
    task_remaining = max(0, task_limit - task_used)
    task_enabled = master_enabled and t_cfg["enabled"]
    task_can_complete = (
        task_enabled
        and bool(t_cfg["block_id"])
        and task_remaining > 0
    )

    interstitial_enabled = master_enabled and i_cfg["enabled"]
    interstitial_can_show = (
        interstitial_enabled
        and bool(i_cfg["block_id"])
        and interstitial_cd_rem == 0
    )

    return {
        "enabled": master_enabled,
        "rewarded": {
            "enabled": rewarded_enabled,
            "block_id": r_cfg["block_id"],
            "payout": float(r_cfg["payout"]),
            "daily_limit": rewarded_limit,
            "used_today": rewarded_used,
            "remaining_today": rewarded_remaining,
            "cooldown_sec": r_cfg["cooldown_sec"],
            "cooldown_remaining_sec": rewarded_cd_rem,
            "can_watch": rewarded_can_watch,
        },
        "task": {
            "enabled": task_enabled,
            "block_id": t_cfg["block_id"],
            "payout": float(t_cfg["payout"]),
            "daily_limit": task_limit,
            "used_today": task_used,
            "remaining_today": task_remaining,
            "can_complete": task_can_complete,
        },
        "interstitial": {
            "enabled": interstitial_enabled,
            "block_id": i_cfg["block_id"],
            "cooldown_sec": i_cfg["cooldown_sec"],
            "cooldown_remaining_sec": interstitial_cd_rem,
            "every_n_tasks": i_cfg["every_n_tasks"],
            "can_show": interstitial_can_show,
        },
    }


async def process_adsgram_s2s_reward(
    db: Database,
    user_id: int,
    ad_type: str,
    raw_query: Optional[dict[str, Any]] = None,
    bot: Optional[Bot] = None,
) -> dict[str, Any]:
    """
    Verify anti-fraud rules and atomically credit an AdsGram S2S reward (`rewarded` or `task`).
    Always safe to call from S2S webhook routes; returns `{ok: True, ...}` even when capped/cooled-down.
    """
    normalized_type = (ad_type or "").strip().lower()
    if normalized_type not in VALID_S2S_AD_TYPES:
        return {"ok": False, "credited": False, "reason": "invalid_ad_type"}

    lock_key = f"{S2S_LOCK_PREFIX}{user_id}:{normalized_type}"
    acquired = await db.acquire_lock(lock_key, ttl=8)
    if not acquired:
        logger.info(
            "AdsGram S2S duplicate/concurrent callback ignored for user=%s type=%s",
            user_id,
            normalized_type,
        )
        return {"ok": True, "credited": False, "reason": "duplicate_in_flight"}

    try:
        user = await db.get_user(user_id)
        if not user:
            logger.warning(
                "AdsGram S2S callback for unknown user_id=%s type=%s",
                user_id,
                normalized_type,
            )
            return {"ok": True, "credited": False, "reason": "user_not_found"}

        settings = await db.get_all_settings()
        cfg = get_ads_config(settings)
        format_cfg = cfg[normalized_type]
        block_id: Optional[str] = format_cfg["block_id"] or None
        payout: Decimal = format_cfg["payout"]
        daily_limit: int = format_cfg["daily_limit"]
        external_ref = _sanitize_external_ref(raw_query)

        # Banned check
        if user.get("is_banned"):
            await db.log_ad_event(
                user_id=user_id,
                ad_type=normalized_type,
                block_id=block_id,
                reward_usdt=Decimal("0"),
                status="rejected_banned",
                external_ref=external_ref,
            )
            logger.info(
                "AdsGram S2S rejected (banned) user=%s type=%s", user_id, normalized_type
            )
            return {"ok": True, "credited": False, "reason": "rejected_banned"}

        # Master & format toggle check
        if not cfg["enabled"] or not format_cfg["enabled"]:
            logger.info(
                "AdsGram S2S skipped (disabled) user=%s type=%s", user_id, normalized_type
            )
            return {"ok": True, "credited": False, "reason": "disabled"}

        # Cooldown check for rewarded video
        if normalized_type == "rewarded":
            cd_rem = await _get_cooldown_remaining(db, f"{REWARDED_CD_PREFIX}{user_id}")
            if cd_rem > 0:
                await db.log_ad_event(
                    user_id=user_id,
                    ad_type=normalized_type,
                    block_id=block_id,
                    reward_usdt=Decimal("0"),
                    status="rejected_cooldown",
                    external_ref=external_ref,
                )
                logger.info(
                    "AdsGram S2S rejected (cooldown %ss left) user=%s type=%s",
                    cd_rem,
                    user_id,
                    normalized_type,
                )
                return {
                    "ok": True,
                    "credited": False,
                    "reason": "rejected_cooldown",
                    "cooldown_remaining_sec": cd_rem,
                }

        # UTC daily cap check
        used_today = await db.get_user_daily_ad_count(user_id, normalized_type)
        if used_today >= daily_limit:
            await db.log_ad_event(
                user_id=user_id,
                ad_type=normalized_type,
                block_id=block_id,
                reward_usdt=Decimal("0"),
                status="rejected_cap",
                external_ref=external_ref,
            )
            logger.info(
                "AdsGram S2S rejected (daily cap %s/%s) user=%s type=%s",
                used_today,
                daily_limit,
                user_id,
                normalized_type,
            )
            return {
                "ok": True,
                "credited": False,
                "reason": "rejected_cap",
                "used_today": used_today,
                "daily_limit": daily_limit,
            }

        # Atomic DB credit + ad_events insert
        assert db.pool is not None
        async with db.pool.acquire() as conn:
            async with conn.transaction():
                new_balance = await conn.fetchval(
                    """
                    UPDATE users
                    SET balance = balance + $2,
                        total_earned = total_earned + $2
                    WHERE user_id = $1
                      AND is_banned = FALSE
                    RETURNING balance
                    """,
                    user_id,
                    payout,
                )
                if new_balance is None:
                    await conn.execute(
                        """
                        INSERT INTO ad_events (
                            user_id, ad_type, block_id, reward_usdt, status, external_ref
                        )
                        VALUES ($1, $2, $3, $4, 'rejected_banned', $5)
                        """,
                        user_id,
                        normalized_type,
                        block_id,
                        Decimal("0"),
                        external_ref,
                    )
                    return {"ok": True, "credited": False, "reason": "rejected_banned"}

                await conn.execute(
                    """
                    INSERT INTO ad_events (
                        user_id, ad_type, block_id, reward_usdt, status, external_ref
                    )
                    VALUES ($1, $2, $3, $4, 'credited', $5)
                    """,
                    user_id,
                    normalized_type,
                    block_id,
                    payout,
                    external_ref,
                )

        # Set rewarded video cooldown after successful credit
        if normalized_type == "rewarded":
            cooldown_sec = format_cfg["cooldown_sec"]
            if cooldown_sec > 0:
                await _set_cooldown(db, f"{REWARDED_CD_PREFIX}{user_id}", cooldown_sec)

        # Optional referral commission (OFF by default to protect eCPM margins)
        if cfg["commission_enabled"] and payout > 0:
            try:
                await credit_task_commission(db, user_id, None, payout, bot)
            except Exception as exc:
                logger.warning(
                    "AdsGram referral commission failed for user=%s type=%s: %s",
                    user_id,
                    normalized_type,
                    exc,
                )

        new_balance_float = float(Decimal(new_balance))
        payout_float = float(payout)

        # Push real-time WebSocket updates (best-effort)
        try:
            await publish_user_event(
                user_id,
                "balance_updated",
                {
                    "balance": new_balance_float,
                    "reason": f"ads_{normalized_type}",
                    "amount": payout_float,
                },
            )
            ads_status = await get_user_ads_status(db, user_id)
            await publish_user_event(user_id, "ads_status_updated", ads_status)
        except Exception as exc:
            logger.debug("Could not publish AdsGram realtime events for %s: %s", user_id, exc)

        logger.info(
            "AdsGram S2S credited user=%s type=%s amount=%.4f new_balance=%.4f",
            user_id,
            normalized_type,
            payout_float,
            new_balance_float,
        )
        return {
            "ok": True,
            "credited": True,
            "amount": payout_float,
            "new_balance": new_balance_float,
        }
    finally:
        await db.release_lock(lock_key)


async def log_interstitial_impression(db: Database, user_id: int) -> dict[str, Any]:
    """
    Record an interstitial ad impression and enforce the interstitial cooldown.
    """
    settings = await db.get_all_settings()
    cfg = get_ads_config(settings)
    i_cfg = cfg["interstitial"]

    if not cfg["enabled"] or not i_cfg["enabled"]:
        return {"ok": False, "reason": "disabled", "next_available_in": 0}

    cooldown_sec: int = i_cfg["cooldown_sec"]
    block_id: Optional[str] = i_cfg["block_id"] or None

    if cooldown_sec > 0:
        await _set_cooldown(db, f"{INTERSTITIAL_CD_PREFIX}{user_id}", cooldown_sec)

    await db.log_ad_event(
        user_id=user_id,
        ad_type="interstitial",
        block_id=block_id,
        reward_usdt=Decimal("0"),
        status="logged",
        external_ref=None,
    )

    try:
        ads_status = await get_user_ads_status(db, user_id)
        await publish_user_event(user_id, "ads_status_updated", ads_status)
    except Exception as exc:
        logger.debug("Could not publish interstitial ads_status_updated for %s: %s", user_id, exc)

    return {"ok": True, "next_available_in": cooldown_sec}
