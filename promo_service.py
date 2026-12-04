import logging
import secrets
import string
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any, Optional

import asyncpg

from db import Database
from realtime import publish_user_event

logger = logging.getLogger(__name__)


class PromoRedeemError(Exception):
    """Structured error raised when a promo code cannot be redeemed."""

    def __init__(self, message: str, status_code: int = 400) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code


def generate_random_promo_code(prefix: str = "TM", length: int = 6) -> str:
    alphabet = string.ascii_uppercase + string.digits
    body = "".join(secrets.choice(alphabet) for _ in range(max(4, length)))
    return f"{prefix}{body}"


async def redeem_promo_code(
    db: Database,
    user_id: int,
    raw_code: str,
    device_id: Optional[str] = None,
) -> dict[str, Any]:
    """
    Atomically validate and redeem a promo/voucher code for `user_id`.
    Enforces:
      - Distributed lock (`db.acquire_lock`)
      - Row-level lock (`SELECT * FROM promo_codes WHERE code = $1 FOR UPDATE`)
      - Expiry, active flag, and max_claims limit
      - Organic-only anti-fraud guard
      - Daily activity requirement (`min_tasks_today` / `min_ads_today`)
      - One claim per user AND one claim per physical device (`idx_promo_claims_device`)
    """
    assert db.pool is not None
    code = (raw_code or "").strip().upper()
    if not code or len(code) > 40:
        raise PromoRedeemError("Please enter a valid promo code.", 400)

    clean_device = (device_id or "").strip() or None
    lock_key = f"promo:{code}:{int(user_id)}"
    if not await db.acquire_lock(lock_key, ttl=10):
        raise PromoRedeemError("Promo claim already in progress. Please wait a moment.", 429)

    try:
        settings = await db.get_all_settings()
        tz_name = str(settings.get("streak_timezone", "Asia/Dhaka") or "Asia/Dhaka").strip()

        async with db.pool.acquire() as conn:
            async with conn.transaction():
                promo = await conn.fetchrow(
                    "SELECT * FROM promo_codes WHERE code = $1 FOR UPDATE",
                    code,
                )
                if not promo:
                    raise PromoRedeemError("Invalid promo code. Please check the spelling.", 404)

                if not promo["is_active"]:
                    raise PromoRedeemError("This promo code is currently paused.", 400)

                expires_at = promo["expires_at"]
                if expires_at is not None:
                    exp_utc = (
                        expires_at.replace(tzinfo=timezone.utc)
                        if expires_at.tzinfo is None
                        else expires_at.astimezone(timezone.utc)
                    )
                    if exp_utc <= datetime.now(timezone.utc):
                        raise PromoRedeemError("This promo code has expired.", 400)

                if int(promo["claimed_count"] or 0) >= int(promo["max_claims"] or 0):
                    raise PromoRedeemError("This promo code has reached its maximum claims.", 400)

                user_row = await conn.fetchrow(
                    """
                    SELECT COALESCE(trust_status, 'organic') AS trust_status,
                           COALESCE(tm_balance, 0) AS tm_balance,
                           COALESCE(balance, 0) AS balance,
                           is_banned
                    FROM users
                    WHERE user_id = $1
                    FOR UPDATE
                    """,
                    int(user_id),
                )
                if not user_row or user_row["is_banned"]:
                    raise PromoRedeemError("Account is not eligible to redeem promo codes.", 403)

                trust = str(user_row["trust_status"] or "organic").strip().lower()
                if promo["organic_only"] and trust not in ("organic", "whitelisted"):
                    raise PromoRedeemError(
                        "This promo code is available for verified organic accounts only.", 403
                    )

                req_type = str(promo["requirement_type"] or "none").strip().lower()
                req_count = max(1, int(promo["requirement_count"] or 1))
                if req_type in ("min_tasks_today", "min_ads_today"):
                    activity = await db.get_user_today_activity_counts(int(user_id), tz_name)
                    if req_type == "min_tasks_today":
                        done = int(activity.get("tasks_today", 0))
                        if done < req_count:
                            noun = "task" if req_count == 1 else "tasks"
                            raise PromoRedeemError(
                                f"Complete {req_count} {noun} today to unlock this promo code! ({done}/{req_count})",
                                400,
                            )
                    elif req_type == "min_ads_today":
                        done = int(activity.get("ads_today", 0))
                        if done < req_count:
                            noun = "ad" if req_count == 1 else "ads"
                            raise PromoRedeemError(
                                f"Watch {req_count} {noun} today to unlock this promo code! ({done}/{req_count})",
                                400,
                            )

                reward_type = str(promo["reward_type"] or "tm").strip().lower()
                reward_amount = Decimal(promo["reward_amount"])

                try:
                    await conn.execute(
                        """
                        INSERT INTO promo_claims (promo_id, user_id, device_id, reward_type, reward_amount)
                        VALUES ($1, $2, $3, $4, $5)
                        """,
                        int(promo["id"]),
                        int(user_id),
                        clean_device,
                        reward_type,
                        reward_amount,
                    )
                except asyncpg.UniqueViolationError:
                    raise PromoRedeemError(
                        "You or this device has already claimed this code.", 409
                    )

                await conn.execute(
                    "UPDATE promo_codes SET claimed_count = claimed_count + 1 WHERE id = $1",
                    int(promo["id"]),
                )

                if reward_type == "usdt":
                    updated = await conn.fetchrow(
                        """
                        UPDATE users
                        SET balance = COALESCE(balance, 0) + $2,
                            total_earned = COALESCE(total_earned, 0) + $2,
                            last_active_at = NOW()
                        WHERE user_id = $1
                        RETURNING balance, tm_balance
                        """,
                        int(user_id),
                        reward_amount,
                    )
                else:
                    updated = await conn.fetchrow(
                        """
                        UPDATE users
                        SET tm_balance = COALESCE(tm_balance, 0) + $2,
                            tm_total_earned = COALESCE(tm_total_earned, 0) + $2,
                            last_active_at = NOW()
                        WHERE user_id = $1
                        RETURNING balance, tm_balance
                        """,
                        int(user_id),
                        reward_amount,
                    )
                    await conn.execute(
                        """
                        INSERT INTO tm_transactions (user_id, amount, tx_type, note)
                        VALUES ($1, $2, 'promo_code', $3)
                        """,
                        int(user_id),
                        reward_amount,
                        f"Redeemed promo code {code}",
                    )

                new_usdt = float(Decimal(updated["balance"]))
                new_tm = float(Decimal(updated["tm_balance"]))

        try:
            await publish_user_event(
                int(user_id),
                "promo_redeemed",
                {
                    "code": code,
                    "reward_type": reward_type,
                    "reward_amount": float(reward_amount),
                    "new_tm_balance": new_tm,
                    "new_usdt_balance": new_usdt,
                },
            )
            if reward_type == "usdt":
                await publish_user_event(
                    int(user_id),
                    "balance_updated",
                    {
                        "balance": new_usdt,
                        "reason": "promo_code",
                        "amount": float(reward_amount),
                    },
                )
        except Exception:
            pass

        return {
            "ok": True,
            "code": code,
            "reward_type": reward_type,
            "reward_amount": float(reward_amount),
            "new_tm_balance": new_tm,
            "new_usdt_balance": new_usdt,
        }
    finally:
        await db.release_lock(lock_key)
