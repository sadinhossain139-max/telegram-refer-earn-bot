import json
import logging
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from html import escape
from typing import Any, Optional

import asyncpg
from aiogram import Bot

from channels import mask_display_name
from db import Database
from emojis import e
from realtime import publish_global_event, publish_user_event

logger = logging.getLogger(__name__)

LEADERBOARD_CACHE_TTL = 60
VALID_LEADERBOARD_CATEGORIES = ("earners", "tasks", "referrers")


class RewardClaimError(Exception):
    """Structured error raised when claiming a referral tier or reward quest fails."""

    def __init__(self, message: str, status_code: int = 400) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code


def _to_decimal(val: Any, default: str = "0") -> Decimal:
    try:
        d = Decimal(str(val))
        return d if d.is_finite() else Decimal(default)
    except (InvalidOperation, TypeError, ValueError):
        return Decimal(default)


def _to_int(val: Any, default: int = 0) -> int:
    try:
        return int(val)
    except (TypeError, ValueError):
        return default


def _iso_utc(dt: Optional[datetime]) -> Optional[str]:
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).isoformat()


# ------------------------------------------------------------------
# Task & Referral Progress Helpers
# ------------------------------------------------------------------
async def get_user_task_counts(db: Database, user_id: int) -> dict[str, int]:
    """
    Count non-penalized completed tasks (status IN ('monitoring', 'completed_safe'))
    grouped by platform.
    Returns: {"any": total_valid, "twitter": x_valid, "telegram": tg_valid, "tiktok": tt_valid}
    """
    assert db.pool is not None
    row = await db.pool.fetchrow(
        """
        SELECT
            COUNT(*)::INT AS total_valid,
            COUNT(*) FILTER (
                WHERE LOWER(COALESCE(t.platform, 'telegram')) = 'twitter'
            )::INT AS x_valid,
            COUNT(*) FILTER (
                WHERE LOWER(COALESCE(t.platform, 'telegram')) = 'telegram'
            )::INT AS tg_valid,
            COUNT(*) FILTER (
                WHERE LOWER(COALESCE(t.platform, 'telegram')) = 'tiktok'
            )::INT AS tt_valid
        FROM user_tasks ut
        JOIN tasks t ON t.id = ut.task_id
        WHERE ut.user_id = $1
          AND ut.status IN ('monitoring', 'completed_safe')
        """,
        user_id,
    )
    if not row:
        return {"any": 0, "twitter": 0, "telegram": 0, "tiktok": 0}
    return {
        "any": int(row["total_valid"] or 0),
        "twitter": int(row["x_valid"] or 0),
        "telegram": int(row["tg_valid"] or 0),
        "tiktok": int(row["tt_valid"] or 0),
    }


async def get_qualified_referral_count(db: Database, user_id: int) -> int:
    """Return number of referrals who satisfied Advanced Referral qualification."""
    assert db.pool is not None
    val = await db.pool.fetchval(
        """
        SELECT COUNT(*)::INT
        FROM users
        WHERE referrer_id = $1
          AND adv_referral_qualified = TRUE
        """,
        user_id,
    )
    return int(val or 0)


async def get_highest_tier_commission_percent(
    db: Database,
    referrer_id: int,
    qualified_ref_count: Optional[int] = None,
) -> Decimal:
    """
    Return the highest commission_percent among active referral_tiers that the referrer
    has unlocked (qualified_ref_count >= required_referrals) or already claimed.
    """
    assert db.pool is not None
    if qualified_ref_count is None:
        qualified_ref_count = await get_qualified_referral_count(db, referrer_id)

    val = await db.pool.fetchval(
        """
        SELECT COALESCE(MAX(rt.commission_percent), 0)
        FROM referral_tiers rt
        LEFT JOIN user_reward_claims urc
               ON urc.user_id = $1
              AND urc.reward_type = 'ref_tier'
              AND urc.reward_ref_id = rt.id
        WHERE rt.is_active = TRUE
          AND ($2 >= rt.required_referrals OR urc.id IS NOT NULL)
        """,
        referrer_id,
        int(qualified_ref_count),
    )
    return _to_decimal(val, "0")


# ------------------------------------------------------------------
# Advanced Referral Qualification Evaluator
# ------------------------------------------------------------------
async def evaluate_adv_referral_qualification(
    db: Database,
    user_id: int,
    bot: Optional[Bot] = None,
) -> bool:
    """
    Evaluate whether `user_id` satisfies all active Advanced Referral qualification rules
    for their referrer. Atomically marks `users.adv_referral_qualified = TRUE` once,
    publishes a real-time `rewards_updated` event, and notifies the referrer via DM.
    """
    assert db.pool is not None
    try:
        user = await db.get_user(user_id)
        if not user or not user.get("referrer_id") or bool(user.get("adv_referral_qualified")):
            return False

        settings = await db.get_all_settings()
        if settings.get("adv_ref_enabled", "true").lower() != "true":
            return False

        trust_status = (user.get("trust_status") or "organic").lower()
        if settings.get("ip_verify_enabled", "true").lower() == "true":
            if not user.get("ip_verified") or (user.get("ip_is_duplicate") and trust_status != "whitelisted"):
                return False

        # Multi-Layer Anti-Fraud duplicate & self-referral guard
        try:
            from antifraud_service import should_block_referral_bonus

            blocked, block_reason = await should_block_referral_bonus(
                db, user_id, int(user["referrer_id"])
            )
            if blocked:
                await db.pool.execute(
                    """
                    UPDATE users
                    SET referral_blocked_reason = COALESCE(referral_blocked_reason, $2)
                    WHERE user_id = $1
                    """,
                    user_id,
                    block_reason or "antifraud_duplicate",
                )
                logger.info(
                    "Blocked adv referral qualification for referee=%s (referrer=%s): %s",
                    user_id,
                    user["referrer_id"],
                    block_reason,
                )
                return False
        except Exception as exc:
            logger.debug("Anti-fraud adv referral check skipped for %s: %s", user_id, exc)

        # Rule 1: Force-Join
        if settings.get("adv_ref_require_force_join", "true").lower() == "true":
            if not bool(user.get("force_join_passed")):
                return False

        # Rule 2: X (Twitter) Account Connected
        if settings.get("adv_ref_require_x_connect", "true").lower() == "true":
            x_account = await db.get_user_x_account(user_id)
            if not x_account:
                return False

        # Rule 2b: Optional TikTok Account Connected
        if settings.get("adv_ref_require_tt_connect", "false").lower() == "true":
            tt_account = await db.get_user_tiktok_account(user_id)
            if not tt_account:
                return False

        # Rule 3: Minimum valid completed tasks (with platform filter)
        min_tasks = max(0, _to_int(settings.get("adv_ref_min_tasks", "1"), 1))
        if min_tasks > 0:
            platform_filter = (settings.get("adv_ref_task_platform", "twitter") or "any").lower()
            if platform_filter not in ("any", "twitter", "telegram", "tiktok"):
                platform_filter = "any"
            counts = await get_user_task_counts(db, user_id)
            if counts.get(platform_filter, 0) < min_tasks:
                return False

        # Atomically mark qualified
        row = await db.pool.fetchrow(
            """
            UPDATE users
            SET adv_referral_qualified = TRUE
            WHERE user_id = $1
              AND COALESCE(adv_referral_qualified, FALSE) = FALSE
              AND referrer_id IS NOT NULL
            RETURNING referrer_id, full_name, username
            """,
            user_id,
        )
        if not row:
            return False

        referrer_id = int(row["referrer_id"])

        # Best-effort leaderboard cache invalidation
        if db.redis:
            try:
                await db.redis.delete("lb:referrers")
            except Exception:
                pass

        # Real-time WebSocket notification
        try:
            await publish_user_event(
                referrer_id,
                "rewards_updated",
                {
                    "reason": "adv_referral_qualified",
                    "referee_id": user_id,
                },
            )
        except Exception as exc:
            logger.debug("Could not publish rewards_updated for %s: %s", referrer_id, exc)

        # Telegram DM notification (best-effort)
        if bot is not None:
            referred_label = (
                f"@{row['username']}"
                if row["username"]
                else escape(row["full_name"] or str(user_id))
            )
            try:
                await bot.send_message(
                    chat_id=referrer_id,
                    text=(
                        f"{e('trophy', '🏆')} <b>Qualified Referral Unlocked!</b>\n\n"
                        f"Your referral <b>{referred_label}</b> completed all Advanced Referral requirements.\n"
                        f"{e('star', '⭐')} Your tier progress & lifetime commission eligibility have been updated!"
                    ),
                )
            except Exception as exc:
                logger.debug("Could not DM referrer %s for adv qualification: %s", referrer_id, exc)

        return True
    except Exception as exc:
        logger.warning("evaluate_adv_referral_qualification(%s) failed: %s", user_id, exc)
        return False


# ------------------------------------------------------------------
# Flexible Lifetime Commission Engine
# ------------------------------------------------------------------
async def get_referrer_commission_percent(
    db: Database,
    referrer_id: Optional[int],
    referee: dict[str, Any],
) -> Decimal:
    """
    Compute the active lifetime commission percentage (0..100) for `referrer_id`
    on earnings generated by `referee`, based on `commission_mode`,
    `commission_base_percent`, and unlocked `referral_tiers`.
    """
    trust_status = (referee.get("trust_status") or "organic").lower()
    if not referrer_id or (bool(referee.get("ip_is_duplicate")) and trust_status != "whitelisted"):
        return Decimal("0")

    settings = await db.get_all_settings()
    mode = (settings.get("commission_mode", "QUALIFIED_REFERRAL") or "OFF").upper()
    if mode == "OFF":
        return Decimal("0")

    base_pct = max(Decimal("0"), _to_decimal(settings.get("commission_base_percent", "5"), "5"))
    adv_enabled = settings.get("adv_ref_enabled", "true").lower() == "true"
    highest_tier_pct = await get_highest_tier_commission_percent(db, int(referrer_id))

    if mode == "IMMEDIATE":
        return max(base_pct, highest_tier_pct)

    if mode == "QUALIFIED_REFERRAL":
        if adv_enabled:
            is_qualified = bool(referee.get("adv_referral_qualified"))
        else:
            is_qualified = bool(referee.get("referral_credited"))
        return max(base_pct, highest_tier_pct) if is_qualified else Decimal("0")

    if mode == "TIER_ONLY":
        if highest_tier_pct <= 0:
            return Decimal("0")
        return highest_tier_pct

    return Decimal("0")


async def get_user_active_commission_percent(
    db: Database,
    user_id: int,
    settings: Optional[dict[str, str]] = None,
    qualified_ref_count: Optional[int] = None,
) -> Decimal:
    """Return the user's headline active commission percentage for UI display."""
    if settings is None:
        settings = await db.get_all_settings()
    mode = (settings.get("commission_mode", "QUALIFIED_REFERRAL") or "OFF").upper()
    if mode == "OFF":
        return Decimal("0")

    base_pct = max(Decimal("0"), _to_decimal(settings.get("commission_base_percent", "5"), "5"))
    highest_tier_pct = await get_highest_tier_commission_percent(
        db, user_id, qualified_ref_count=qualified_ref_count
    )
    if mode == "TIER_ONLY":
        return highest_tier_pct
    if mode in ("IMMEDIATE", "QUALIFIED_REFERRAL"):
        return max(base_pct, highest_tier_pct)
    return Decimal("0")


async def credit_task_commission(
    db: Database,
    referee_id: int,
    task_id: int,
    task_reward_usdt: Decimal | float | str,
    bot: Optional[Bot] = None,
) -> Optional[dict[str, Any]]:
    """
    Credit lifetime referral commission to `referee_id`'s referrer right after
    `referee_id` earns USDT from a Telegram or X task.
    """
    assert db.pool is not None
    try:
        referee = await db.get_user(referee_id)
        if not referee or not referee.get("referrer_id"):
            return None

        referrer_id = int(referee["referrer_id"])

        # Multi-Layer Anti-Fraud duplicate & self-referral commission block
        try:
            from antifraud_service import should_block_referral_bonus

            blocked, block_reason = await should_block_referral_bonus(
                db, referee_id, referrer_id
            )
            if blocked:
                logger.info(
                    "Blocked task commission for referee=%s (referrer=%s, task=%s): %s",
                    referee_id,
                    referrer_id,
                    task_id,
                    block_reason,
                )
                return None
        except Exception as exc:
            logger.debug("Anti-fraud commission check skipped for %s: %s", referee_id, exc)

        pct = await get_referrer_commission_percent(db, referrer_id, referee)
        if pct <= 0:
            return None

        source_amount = _to_decimal(task_reward_usdt, "0")
        if source_amount <= 0:
            return None

        comm = (source_amount * pct / Decimal("100")).quantize(
            Decimal("0.0001"), rounding=ROUND_HALF_UP
        )
        if comm <= 0:
            return None

        active_boost_pct = 0
        boost_note = ""
        async with db.pool.acquire() as conn:
            async with conn.transaction():
                boost_row = await conn.fetchrow(
                    """
                    SELECT COALESCE(boost_pct, 0) AS boost_pct,
                           (boost_expires_at IS NOT NULL AND boost_expires_at > NOW()) AS boost_active
                    FROM users
                    WHERE user_id = $1
                    """,
                    referrer_id,
                )
                if boost_row and boost_row["boost_active"] and int(boost_row["boost_pct"] or 0) > 0:
                    active_boost_pct = int(boost_row["boost_pct"])
                    comm = (
                        comm * (Decimal("100") + Decimal(active_boost_pct)) / Decimal("100")
                    ).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)
                    boost_note = f"⚡ +{active_boost_pct}% TM Boost"

                new_balance = await conn.fetchval(
                    """
                    UPDATE users
                    SET balance = balance + $2,
                        total_earned = total_earned + $2,
                        commission_earned = COALESCE(commission_earned, 0) + $2
                    WHERE user_id = $1
                      AND is_banned = FALSE
                    RETURNING balance
                    """,
                    referrer_id,
                    comm,
                )
                if new_balance is None:
                    return None

                await conn.execute(
                    """
                    INSERT INTO commission_logs (
                        referrer_id, referee_id, source_task_id,
                        source_amount, commission_percent, commission_usdt
                    )
                    VALUES ($1, $2, $3, $4, $5, $6)
                    """,
                    referrer_id,
                    referee_id,
                    task_id,
                    source_amount,
                    pct,
                    comm,
                )

        if boost_note:
            logger.info(
                "Commission boosted for referrer=%s (task=%s): %s -> $%s",
                referrer_id,
                task_id,
                boost_note,
                comm,
            )

        # Publish real-time updates + private Telegram DM (best-effort)
        try:
            await publish_user_event(
                referrer_id,
                "balance_updated",
                {
                    "balance": float(Decimal(new_balance)),
                    "reason": "commission",
                    "amount": float(comm),
                    "percent": float(pct),
                    "boost_pct": active_boost_pct,
                    "boost_note": boost_note,
                },
            )
            await publish_user_event(
                referrer_id,
                "rewards_updated",
                {
                    "reason": "commission",
                    "amount": float(comm),
                    "percent": float(pct),
                    "boost_pct": active_boost_pct,
                    "boost_note": boost_note,
                },
            )
        except Exception as exc:
            logger.debug("Could not publish commission realtime event for %s: %s", referrer_id, exc)

        try:
            from notifications_service import send_commission_received_notification

            await send_commission_received_notification(
                bot=bot,
                db=db,
                referrer_id=referrer_id,
                referee=referee,
                referee_id=referee_id,
                commission_pct=pct,
                task_reward=source_amount,
                commission_usdt=comm,
                new_balance=Decimal(new_balance),
            )
        except Exception as exc:
            logger.debug("Could not send commission notification for %s: %s", referrer_id, exc)

        return {
            "referrer_id": referrer_id,
            "commission_usdt": comm,
            "commission_percent": pct,
            "boost_pct": active_boost_pct,
            "boost_note": boost_note,
            "new_balance": Decimal(new_balance),
        }
    except Exception as exc:
        logger.warning(
            "credit_task_commission(referee=%s, task=%s) failed: %s",
            referee_id,
            task_id,
            exc,
        )
        return None


# ------------------------------------------------------------------
# Claim Handlers (Race-Condition Safe)
# ------------------------------------------------------------------
async def claim_referral_tier(db: Database, user_id: int, tier_id: int) -> dict[str, Any]:
    """Atomically claim a referral tier reward for `user_id`."""
    assert db.pool is not None
    lock_key = f"lock:claim:tier:{user_id}:{tier_id}"
    if not await db.acquire_lock(lock_key, ttl=5):
        raise RewardClaimError("Claim already in progress. Please wait.", status_code=429)

    try:
        adv_enabled = (await db.get_setting("adv_ref_enabled", "true")).lower() == "true"
        if not adv_enabled:
            raise RewardClaimError("Advanced referral tiers are currently disabled.", status_code=403)

        tier = await db.pool.fetchrow(
            """
            SELECT id, title, required_referrals, reward_usdt, commission_percent
            FROM referral_tiers
            WHERE id = $1 AND is_active = TRUE
            """,
            tier_id,
        )
        if not tier:
            raise RewardClaimError("Referral tier not found or inactive.", status_code=404)

        qualified_count = await get_qualified_referral_count(db, user_id)
        required = int(tier["required_referrals"])
        if qualified_count < required:
            raise RewardClaimError(
                f"You need {required} qualified referrals to claim this tier ({qualified_count}/{required}).",
                status_code=400,
            )

        reward_usdt = _to_decimal(tier["reward_usdt"], "0")

        async with db.pool.acquire() as conn:
            async with conn.transaction():
                try:
                    await conn.execute(
                        """
                        INSERT INTO user_reward_claims (user_id, reward_type, reward_ref_id, reward_usdt)
                        VALUES ($1, 'ref_tier', $2, $3)
                        """,
                        user_id,
                        tier_id,
                        reward_usdt,
                    )
                except asyncpg.UniqueViolationError:
                    raise RewardClaimError("You have already claimed this referral tier.", status_code=409)

                if reward_usdt > 0:
                    new_balance = await conn.fetchval(
                        """
                        UPDATE users
                        SET balance = balance + $2,
                            total_earned = total_earned + $2
                        WHERE user_id = $1
                        RETURNING balance
                        """,
                        user_id,
                        reward_usdt,
                    )
                else:
                    new_balance = await conn.fetchval(
                        "SELECT balance FROM users WHERE user_id = $1",
                        user_id,
                    )

        new_balance_dec = _to_decimal(new_balance, "0")

        try:
            if reward_usdt > 0:
                await publish_user_event(
                    user_id,
                    "balance_updated",
                    {
                        "balance": float(new_balance_dec),
                        "reason": "ref_tier_claim",
                        "amount": float(reward_usdt),
                        "tier_id": tier_id,
                    },
                )
            await publish_user_event(
                user_id,
                "rewards_updated",
                {"reason": "tier_claimed", "tier_id": tier_id},
            )
        except Exception as exc:
            logger.debug("Could not publish tier claim events for %s: %s", user_id, exc)

        return {
            "ok": True,
            "claimed_usdt": float(reward_usdt),
            "new_balance": float(new_balance_dec),
        }
    finally:
        await db.release_lock(lock_key)


async def claim_reward_quest(db: Database, user_id: int, quest_id: int) -> dict[str, Any]:
    """Atomically claim a completed reward quest for `user_id`."""
    assert db.pool is not None
    lock_key = f"lock:claim:quest:{user_id}:{quest_id}"
    if not await db.acquire_lock(lock_key, ttl=5):
        raise RewardClaimError("Claim already in progress. Please wait.", status_code=429)

    try:
        quest = await db.pool.fetchrow(
            """
            SELECT id, title, platform_filter, target_count, reward_usdt
            FROM reward_quests
            WHERE id = $1 AND is_active = TRUE
            """,
            quest_id,
        )
        if not quest:
            raise RewardClaimError("Reward quest not found or inactive.", status_code=404)

        counts = await get_user_task_counts(db, user_id)
        pf = (quest["platform_filter"] or "any").lower()
        if pf not in ("any", "twitter", "telegram", "tiktok"):
            pf = "any"
        progress = counts.get(pf, 0)
        target = int(quest["target_count"])
        if progress < target:
            raise RewardClaimError(
                f"Quest not completed yet ({progress}/{target}).",
                status_code=400,
            )

        reward_usdt = _to_decimal(quest["reward_usdt"], "0")

        async with db.pool.acquire() as conn:
            async with conn.transaction():
                try:
                    await conn.execute(
                        """
                        INSERT INTO user_reward_claims (user_id, reward_type, reward_ref_id, reward_usdt)
                        VALUES ($1, 'quest', $2, $3)
                        """,
                        user_id,
                        quest_id,
                        reward_usdt,
                    )
                except asyncpg.UniqueViolationError:
                    raise RewardClaimError("You have already claimed this quest.", status_code=409)

                new_balance = await conn.fetchval(
                    """
                    UPDATE users
                    SET balance = balance + $2,
                        total_earned = total_earned + $2
                    WHERE user_id = $1
                    RETURNING balance
                    """,
                    user_id,
                    reward_usdt,
                )

        new_balance_dec = _to_decimal(new_balance, "0")

        try:
            await publish_user_event(
                user_id,
                "balance_updated",
                {
                    "balance": float(new_balance_dec),
                    "reason": "quest_claim",
                    "amount": float(reward_usdt),
                    "quest_id": quest_id,
                },
            )
            await publish_user_event(
                user_id,
                "rewards_updated",
                {"reason": "quest_claimed", "quest_id": quest_id},
            )
        except Exception as exc:
            logger.debug("Could not publish quest claim events for %s: %s", user_id, exc)

        return {
            "ok": True,
            "claimed_usdt": float(reward_usdt),
            "new_balance": float(new_balance_dec),
        }
    finally:
        await db.release_lock(lock_key)


# ------------------------------------------------------------------
# Rewards Overview & Bootstrap Summary
# ------------------------------------------------------------------
async def get_rewards_overview(db: Database, user: dict[str, Any]) -> dict[str, Any]:
    """Build full payload for GET /api/app/rewards."""
    assert db.pool is not None
    user_id = int(user["user_id"])
    settings = await db.get_all_settings()

    simple_enabled = settings.get("simple_ref_enabled", "true").lower() == "true"
    adv_enabled = settings.get("adv_ref_enabled", "true").lower() == "true"
    comm_mode = (settings.get("commission_mode", "QUALIFIED_REFERRAL") or "OFF").upper()
    comm_base_pct = _to_decimal(settings.get("commission_base_percent", "5"), "5")

    ref_row = await db.pool.fetchrow(
        """
        SELECT
            COUNT(*) FILTER (WHERE ip_is_duplicate = FALSE)::INT AS total_referred,
            COUNT(*) FILTER (WHERE adv_referral_qualified = TRUE)::INT AS qualified_count
        FROM users
        WHERE referrer_id = $1
        """,
        user_id,
    )
    total_referred = int(ref_row["total_referred"] or 0) if ref_row else 0
    qualified_count = int(ref_row["qualified_count"] or 0) if ref_row else 0

    task_counts = await get_user_task_counts(db, user_id)

    tier_rows = await db.pool.fetch(
        """
        SELECT id, title, required_referrals, reward_usdt, commission_percent, sort_order
        FROM referral_tiers
        WHERE is_active = TRUE
        ORDER BY sort_order ASC, required_referrals ASC, id ASC
        """
    )
    quest_rows = await db.pool.fetch(
        """
        SELECT id, title, description, platform_filter, target_count, reward_usdt, sort_order
        FROM reward_quests
        WHERE is_active = TRUE
        ORDER BY sort_order ASC, target_count ASC, id ASC
        """
    )
    claim_rows = await db.pool.fetch(
        """
        SELECT reward_type, reward_ref_id
        FROM user_reward_claims
        WHERE user_id = $1
        """,
        user_id,
    )
    claimed_tiers = {int(r["reward_ref_id"]) for r in claim_rows if r["reward_type"] == "ref_tier"}
    claimed_quests = {int(r["reward_ref_id"]) for r in claim_rows if r["reward_type"] == "quest"}

    comm_log_rows = await db.pool.fetch(
        """
        SELECT cl.id, cl.source_task_id, cl.source_amount, cl.commission_percent,
               cl.commission_usdt, cl.created_at,
               u.full_name, u.username
        FROM commission_logs cl
        LEFT JOIN users u ON u.user_id = cl.referee_id
        WHERE cl.referrer_id = $1
        ORDER BY cl.created_at DESC
        LIMIT 10
        """,
        user_id,
    )

    active_comm_pct = await get_user_active_commission_percent(
        db, user_id, settings=settings, qualified_ref_count=qualified_count
    )

    tiers: list[dict[str, Any]] = []
    unclaimed_count = 0
    for t in tier_rows:
        tid = int(t["id"])
        target = int(t["required_referrals"])
        progress = min(qualified_count, target)
        unlocked = qualified_count >= target
        claimed = tid in claimed_tiers
        can_claim = adv_enabled and unlocked and not claimed
        if can_claim:
            unclaimed_count += 1
        tiers.append(
            {
                "id": tid,
                "title": t["title"],
                "required_referrals": target,
                "reward_usdt": float(_to_decimal(t["reward_usdt"], "0")),
                "commission_percent": float(_to_decimal(t["commission_percent"], "0")),
                "sort_order": int(t["sort_order"] or 0),
                "progress": progress,
                "target": target,
                "unlocked": unlocked,
                "claimed": claimed,
                "can_claim": can_claim,
            }
        )

    quests: list[dict[str, Any]] = []
    for q in quest_rows:
        qid = int(q["id"])
        pf = (q["platform_filter"] or "any").lower()
        if pf not in ("any", "twitter", "telegram", "tiktok"):
            pf = "any"
        target = int(q["target_count"])
        raw_progress = task_counts.get(pf, 0)
        progress = min(raw_progress, target)
        completed = raw_progress >= target
        claimed = qid in claimed_quests
        can_claim = completed and not claimed
        if can_claim:
            unclaimed_count += 1
        quests.append(
            {
                "id": qid,
                "title": q["title"],
                "description": q["description"] or "",
                "platform_filter": pf,
                "target_count": target,
                "reward_usdt": float(_to_decimal(q["reward_usdt"], "0")),
                "sort_order": int(q["sort_order"] or 0),
                "progress": progress,
                "target": target,
                "completed": completed,
                "claimed": claimed,
                "can_claim": can_claim,
            }
        )

    recent_logs = [
        {
            "id": int(r["id"]),
            "referee": mask_display_name(r["full_name"], r["username"]),
            "source_task_id": int(r["source_task_id"]) if r["source_task_id"] is not None else None,
            "source_amount": float(_to_decimal(r["source_amount"], "0")),
            "commission_percent": float(_to_decimal(r["commission_percent"], "0")),
            "commission_usdt": float(_to_decimal(r["commission_usdt"], "0")),
            "created_at": _iso_utc(r["created_at"]),
        }
        for r in comm_log_rows
    ]

    return {
        "simple_ref": {
            "enabled": simple_enabled,
            "reward": float(_to_decimal(settings.get("ref_reward", "0.05"), "0.05")),
            "condition": (settings.get("ref_condition", "BOTH") or "BOTH").upper(),
        },
        "advanced_ref": {
            "enabled": adv_enabled,
            "rules": {
                "require_force_join": settings.get("adv_ref_require_force_join", "true").lower() == "true",
                "require_x_connect": settings.get("adv_ref_require_x_connect", "true").lower() == "true",
                "require_tt_connect": settings.get("adv_ref_require_tt_connect", "false").lower() == "true",
                "min_tasks": max(0, _to_int(settings.get("adv_ref_min_tasks", "1"), 1)),
                "task_platform": (settings.get("adv_ref_task_platform", "twitter") or "any").lower(),
            },
            "qualified_count": qualified_count,
            "total_referred_count": total_referred,
        },
        "commission": {
            "mode": comm_mode,
            "base_percent": float(comm_base_pct),
            "active_percent": float(active_comm_pct),
            "total_earned": float(_to_decimal(user.get("commission_earned", 0), "0")),
            "recent_logs": recent_logs,
        },
        "tiers": tiers,
        "quests": quests,
        "unclaimed_count": unclaimed_count,
    }


async def get_rewards_summary(db: Database, user_id: int) -> dict[str, Any]:
    """Lightweight summary for GET /api/app/bootstrap nav badge & quick display."""
    assert db.pool is not None
    settings = await db.get_all_settings()
    simple_enabled = settings.get("simple_ref_enabled", "true").lower() == "true"
    adv_enabled = settings.get("adv_ref_enabled", "true").lower() == "true"

    qualified_count = await get_qualified_referral_count(db, user_id)
    task_counts = await get_user_task_counts(db, user_id)
    active_comm_pct = await get_user_active_commission_percent(
        db, user_id, settings=settings, qualified_ref_count=qualified_count
    )

    unclaimed_tiers = 0
    if adv_enabled:
        unclaimed_tiers = int(
            await db.pool.fetchval(
                """
                SELECT COUNT(*)::INT
                FROM referral_tiers rt
                WHERE rt.is_active = TRUE
                  AND $2 >= rt.required_referrals
                  AND NOT EXISTS (
                      SELECT 1 FROM user_reward_claims urc
                      WHERE urc.user_id = $1
                        AND urc.reward_type = 'ref_tier'
                        AND urc.reward_ref_id = rt.id
                  )
                """,
                user_id,
                qualified_count,
            )
            or 0
        )

    unclaimed_quests = int(
        await db.pool.fetchval(
            """
            SELECT COUNT(*)::INT
            FROM reward_quests rq
            WHERE rq.is_active = TRUE
              AND (
                  (LOWER(COALESCE(rq.platform_filter, 'any')) = 'twitter' AND $2 >= rq.target_count)
                  OR (LOWER(COALESCE(rq.platform_filter, 'any')) = 'telegram' AND $3 >= rq.target_count)
                  OR (LOWER(COALESCE(rq.platform_filter, 'any')) = 'tiktok' AND $4 >= rq.target_count)
                  OR (LOWER(COALESCE(rq.platform_filter, 'any')) NOT IN ('twitter', 'telegram', 'tiktok') AND $5 >= rq.target_count)
              )
              AND NOT EXISTS (
                  SELECT 1 FROM user_reward_claims urc
                  WHERE urc.user_id = $1
                    AND urc.reward_type = 'quest'
                    AND urc.reward_ref_id = rq.id
              )
            """,
            user_id,
            task_counts["twitter"],
            task_counts["telegram"],
            task_counts["tiktok"],
            task_counts["any"],
        )
        or 0
    )

    return {
        "unclaimed_count": unclaimed_tiers + unclaimed_quests,
        "active_commission_percent": float(active_comm_pct),
        "qualified_ref_count": qualified_count,
        "adv_ref_enabled": adv_enabled,
        "simple_ref_enabled": simple_enabled,
    }


# ------------------------------------------------------------------
# 3-Category Leaderboard (Redis-Cached Top 20 + Personal Rank)
# ------------------------------------------------------------------
async def get_leaderboard(
    db: Database,
    category: str,
    current_user: dict[str, Any],
) -> dict[str, Any]:
    """
    Return Top 20 non-banned users (cached in Redis under `lb:{category}`, TTL 60s)
    plus the authenticated user's own rank & value.
    Categories: 'earners', 'tasks', 'referrers'.
    """
    assert db.pool is not None
    cat = (category or "earners").strip().lower()
    if cat not in VALID_LEADERBOARD_CATEGORIES:
        raise RewardClaimError(
            "Invalid leaderboard category. Use 'earners', 'tasks', or 'referrers'.",
            status_code=400,
        )

    user_id = int(current_user["user_id"])
    my_display_name = mask_display_name(
        current_user.get("full_name"), current_user.get("username")
    )
    adv_enabled = (await db.get_setting("adv_ref_enabled", "true")).lower() == "true"

    cache_key = f"lb:{cat}"
    cached_top: Optional[list[dict[str, Any]]] = None

    if db.redis:
        try:
            raw = await db.redis.get(cache_key)
            if raw:
                parsed = json.loads(raw)
                if isinstance(parsed, list):
                    cached_top = parsed
        except Exception as exc:
            logger.debug("Redis leaderboard cache read (%s) failed: %s", cache_key, exc)

    if cached_top is None:
        if cat == "earners":
            rows = await db.pool.fetch(
                """
                SELECT user_id, username, full_name, total_earned AS val
                FROM users
                WHERE is_banned = FALSE
                ORDER BY total_earned DESC, user_id ASC
                LIMIT 20
                """
            )
            cached_top = [
                {
                    "user_id": int(r["user_id"]),
                    "rank": idx,
                    "display_name": mask_display_name(r["full_name"], r["username"]),
                    "value": float(_to_decimal(r["val"], "0")),
                }
                for idx, r in enumerate(rows, start=1)
            ]
        elif cat == "tasks":
            rows = await db.pool.fetch(
                """
                SELECT user_id, username, full_name, tasks_completed_count AS val
                FROM users
                WHERE is_banned = FALSE
                ORDER BY tasks_completed_count DESC, user_id ASC
                LIMIT 20
                """
            )
            cached_top = [
                {
                    "user_id": int(r["user_id"]),
                    "rank": idx,
                    "display_name": mask_display_name(r["full_name"], r["username"]),
                    "value": int(r["val"] or 0),
                }
                for idx, r in enumerate(rows, start=1)
            ]
        else:  # referrers
            qual_col = "adv_referral_qualified" if adv_enabled else "referral_credited"
            rows = await db.pool.fetch(
                f"""
                SELECT u.user_id, u.username, u.full_name,
                       COUNT(r.user_id)::INT AS val
                FROM users u
                JOIN users r ON r.referrer_id = u.user_id AND r.{qual_col} = TRUE
                WHERE u.is_banned = FALSE
                GROUP BY u.user_id, u.username, u.full_name
                ORDER BY val DESC, u.user_id ASC
                LIMIT 20
                """
            )
            cached_top = [
                {
                    "user_id": int(r["user_id"]),
                    "rank": idx,
                    "display_name": mask_display_name(r["full_name"], r["username"]),
                    "value": int(r["val"] or 0),
                }
                for idx, r in enumerate(rows, start=1)
            ]

        if db.redis:
            try:
                await db.redis.setex(cache_key, LEADERBOARD_CACHE_TTL, json.dumps(cached_top))
            except Exception as exc:
                logger.debug("Redis leaderboard cache write (%s) failed: %s", cache_key, exc)

    # Strip internal user_id before returning to client, mark `is_me`
    entries = [
        {
            "rank": int(item["rank"]),
            "display_name": item["display_name"],
            "value": item["value"],
            "is_me": int(item["user_id"]) == user_id,
        }
        for item in cached_top
    ]

    # Compute current user's personal rank & value
    if cat == "earners":
        my_val_dec = _to_decimal(current_user.get("total_earned", 0), "0")
        ahead = await db.pool.fetchval(
            """
            SELECT COUNT(*)::INT
            FROM users
            WHERE is_banned = FALSE
              AND (total_earned > $1 OR (total_earned = $1 AND user_id < $2))
            """,
            my_val_dec,
            user_id,
        )
        me_rank = int(ahead or 0) + 1
        me_value: float | int = float(my_val_dec)
    elif cat == "tasks":
        my_tasks = int(current_user.get("tasks_completed_count", 0))
        ahead = await db.pool.fetchval(
            """
            SELECT COUNT(*)::INT
            FROM users
            WHERE is_banned = FALSE
              AND (tasks_completed_count > $1 OR (tasks_completed_count = $1 AND user_id < $2))
            """,
            my_tasks,
            user_id,
        )
        me_rank = int(ahead or 0) + 1
        me_value = my_tasks
    else:  # referrers
        qual_col = "adv_referral_qualified" if adv_enabled else "referral_credited"
        my_refs = int(
            await db.pool.fetchval(
                f"""
                SELECT COUNT(*)::INT
                FROM users
                WHERE referrer_id = $1
                  AND {qual_col} = TRUE
                """,
                user_id,
            )
            or 0
        )
        if my_refs > 0:
            ahead = await db.pool.fetchval(
                f"""
                SELECT COUNT(*)::INT
                FROM (
                    SELECT u.user_id, COUNT(r.user_id)::INT AS cnt
                    FROM users u
                    JOIN users r ON r.referrer_id = u.user_id AND r.{qual_col} = TRUE
                    WHERE u.is_banned = FALSE
                    GROUP BY u.user_id
                ) sub
                WHERE sub.cnt > $1 OR (sub.cnt = $1 AND sub.user_id < $2)
                """,
                my_refs,
                user_id,
            )
            me_rank = int(ahead or 0) + 1
        else:
            users_with_refs = await db.pool.fetchval(
                f"""
                SELECT COUNT(DISTINCT u.user_id)::INT
                FROM users u
                JOIN users r ON r.referrer_id = u.user_id AND r.{qual_col} = TRUE
                WHERE u.is_banned = FALSE
                """
            )
            me_rank = int(users_with_refs or 0) + 1
        me_value = my_refs

    return {
        "category": cat,
        "entries": entries,
        "me": {
            "rank": me_rank,
            "value": me_value,
            "display_name": my_display_name,
        },
    }


# ------------------------------------------------------------------
# Admin Cache Invalidation & Full CRUD (Phase R-2)
# ------------------------------------------------------------------
async def invalidate_rewards_caches(db: Database, broadcast: bool = True) -> None:
    """Invalidate settings & leaderboard Redis caches and broadcast `rewards_updated`."""
    try:
        await db.invalidate_settings_cache()
    except Exception:
        pass
    if db.redis:
        try:
            await db.redis.delete("lb:referrers", "lb:earners", "lb:tasks")
        except Exception as exc:
            logger.debug("Redis leaderboard cache invalidation failed: %s", exc)
    if broadcast:
        try:
            await publish_global_event("rewards_updated", {"source": "admin"})
        except Exception as exc:
            logger.debug("Could not publish global rewards_updated event: %s", exc)


async def list_referral_tiers(db: Database) -> list[dict[str, Any]]:
    assert db.pool is not None
    rows = await db.pool.fetch(
        """
        SELECT id, title, required_referrals, reward_usdt, commission_percent,
               is_active, sort_order, created_at
        FROM referral_tiers
        ORDER BY required_referrals ASC, sort_order ASC, id ASC
        """
    )
    return [dict(r) for r in rows]


async def get_referral_tier(db: Database, tier_id: int) -> Optional[dict[str, Any]]:
    assert db.pool is not None
    row = await db.pool.fetchrow(
        """
        SELECT id, title, required_referrals, reward_usdt, commission_percent,
               is_active, sort_order, created_at
        FROM referral_tiers
        WHERE id = $1
        """,
        tier_id,
    )
    return dict(row) if row else None


async def create_referral_tier(
    db: Database,
    title: str,
    required_referrals: int,
    reward_usdt: Decimal,
    commission_percent: Decimal,
) -> dict[str, Any]:
    assert db.pool is not None
    next_order = int(
        await db.pool.fetchval("SELECT COALESCE(MAX(sort_order), 0) + 1 FROM referral_tiers") or 1
    )
    row = await db.pool.fetchrow(
        """
        INSERT INTO referral_tiers (
            title, required_referrals, reward_usdt, commission_percent, is_active, sort_order
        )
        VALUES ($1, $2, $3, $4, TRUE, $5)
        RETURNING *
        """,
        title.strip(),
        int(required_referrals),
        _to_decimal(reward_usdt, "0"),
        _to_decimal(commission_percent, "0"),
        next_order,
    )
    await invalidate_rewards_caches(db, broadcast=True)
    return dict(row)


async def update_referral_tier(
    db: Database, tier_id: int, **fields: Any
) -> Optional[dict[str, Any]]:
    assert db.pool is not None
    allowed = {"title", "required_referrals", "reward_usdt", "commission_percent", "is_active", "sort_order"}
    updates = {k: v for k, v in fields.items() if k in allowed}
    if not updates:
        return await get_referral_tier(db, tier_id)

    set_clauses = []
    params: list[Any] = [tier_id]
    for idx, (col, val) in enumerate(updates.items(), start=2):
        set_clauses.append(f"{col} = ${idx}")
        params.append(val)

    row = await db.pool.fetchrow(
        f"UPDATE referral_tiers SET {', '.join(set_clauses)} WHERE id = $1 RETURNING *",
        *params,
    )
    if row:
        await invalidate_rewards_caches(db, broadcast=True)
        return dict(row)
    return None


async def delete_referral_tier(db: Database, tier_id: int) -> bool:
    assert db.pool is not None
    res = await db.pool.execute("DELETE FROM referral_tiers WHERE id = $1", tier_id)
    deleted = res.endswith("1")
    if deleted:
        await invalidate_rewards_caches(db, broadcast=True)
    return deleted


async def list_reward_quests(db: Database) -> list[dict[str, Any]]:
    assert db.pool is not None
    rows = await db.pool.fetch(
        """
        SELECT id, title, description, platform_filter, target_count,
               reward_usdt, is_active, sort_order, created_at
        FROM reward_quests
        ORDER BY sort_order ASC, target_count ASC, id ASC
        """
    )
    return [dict(r) for r in rows]


async def get_reward_quest(db: Database, quest_id: int) -> Optional[dict[str, Any]]:
    assert db.pool is not None
    row = await db.pool.fetchrow(
        """
        SELECT id, title, description, platform_filter, target_count,
               reward_usdt, is_active, sort_order, created_at
        FROM reward_quests
        WHERE id = $1
        """,
        quest_id,
    )
    return dict(row) if row else None


async def create_reward_quest(
    db: Database,
    title: str,
    platform_filter: str,
    target_count: int,
    reward_usdt: Decimal,
    description: str = "",
) -> dict[str, Any]:
    assert db.pool is not None
    pf = (platform_filter or "any").lower()
    if pf not in ("any", "twitter", "telegram", "tiktok"):
        pf = "any"
    next_order = int(
        await db.pool.fetchval("SELECT COALESCE(MAX(sort_order), 0) + 1 FROM reward_quests") or 1
    )
    row = await db.pool.fetchrow(
        """
        INSERT INTO reward_quests (
            title, description, platform_filter, target_count, reward_usdt, is_active, sort_order
        )
        VALUES ($1, $2, $3, $4, $5, TRUE, $6)
        RETURNING *
        """,
        title.strip(),
        description.strip(),
        pf,
        int(target_count),
        _to_decimal(reward_usdt, "0"),
        next_order,
    )
    await invalidate_rewards_caches(db, broadcast=True)
    return dict(row)


async def update_reward_quest(
    db: Database, quest_id: int, **fields: Any
) -> Optional[dict[str, Any]]:
    assert db.pool is not None
    allowed = {"title", "description", "platform_filter", "target_count", "reward_usdt", "is_active", "sort_order"}
    updates = {k: v for k, v in fields.items() if k in allowed}
    if not updates:
        return await get_reward_quest(db, quest_id)

    set_clauses = []
    params: list[Any] = [quest_id]
    for idx, (col, val) in enumerate(updates.items(), start=2):
        set_clauses.append(f"{col} = ${idx}")
        params.append(val)

    row = await db.pool.fetchrow(
        f"UPDATE reward_quests SET {', '.join(set_clauses)} WHERE id = $1 RETURNING *",
        *params,
    )
    if row:
        await invalidate_rewards_caches(db, broadcast=True)
        return dict(row)
    return None


async def delete_reward_quest(db: Database, quest_id: int) -> bool:
    assert db.pool is not None
    res = await db.pool.execute("DELETE FROM reward_quests WHERE id = $1", quest_id)
    deleted = res.endswith("1")
    if deleted:
        await invalidate_rewards_caches(db, broadcast=True)
    return deleted
