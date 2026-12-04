import json
import logging
import secrets
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Any, Optional

from db import Database
from realtime import publish_user_event
from streak_service import get_local_today

logger = logging.getLogger(__name__)


class TMShopError(Exception):
    """Structured error raised when a TM Shop or Swap action cannot complete."""

    def __init__(self, message: str, status_code: int = 400) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code


def _to_decimal(val: Any, default: str = "0") -> Decimal:
    try:
        d = Decimal(str(val).strip())
        return d if d.is_finite() else Decimal(default)
    except (InvalidOperation, TypeError, ValueError, AttributeError):
        return Decimal(default)


def _to_int(val: Any, default: int = 0) -> int:
    try:
        return int(float(str(val).strip()))
    except (TypeError, ValueError, AttributeError):
        return default


def _iso_utc(dt: Optional[datetime]) -> Optional[str]:
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).isoformat()


def get_tm_shop_config(settings: dict[str, str]) -> dict[str, Any]:
    tz_name = str(settings.get("streak_timezone", "Asia/Dhaka") or "Asia/Dhaka").strip()
    return {
        "enabled": str(settings.get("tm_shop_enabled", "true")).lower() == "true",
        "freeze_cost": max(1, _to_int(settings.get("tm_freeze_cost", "100"), 100)),
        "freeze_max_hold": max(1, _to_int(settings.get("tm_freeze_max_hold", "3"), 3)),
        "booster_cost": max(1, _to_int(settings.get("tm_booster_cost", "250"), 250)),
        "booster_pct": max(1, _to_int(settings.get("tm_booster_pct", "10"), 10)),
        "booster_hours": max(1, _to_int(settings.get("tm_booster_hours", "24"), 24)),
        "crate_enabled": str(settings.get("tm_crate_enabled", "true")).lower() == "true",
        "crate_cost": max(1, _to_int(settings.get("tm_crate_cost", "50"), 50)),
        "crate_daily_limit": max(1, _to_int(settings.get("tm_crate_daily_limit", "3"), 3)),
        "swap_enabled": str(settings.get("tm_swap_enabled", "true")).lower() == "true",
        "swap_rate_tm_per_usdt": max(
            100, _to_int(settings.get("tm_swap_rate_tm_per_usdt", "10000"), 10000)
        ),
        "swap_min_tm": max(1, _to_int(settings.get("tm_swap_min_tm", "500"), 500)),
        "swap_user_daily_cap_usdt": max(
            Decimal("0.01"),
            _to_decimal(settings.get("tm_swap_user_daily_cap_usdt", "0.50"), "0.50"),
        ),
        "swap_global_daily_cap_usdt": max(
            Decimal("0.01"),
            _to_decimal(settings.get("tm_swap_global_daily_cap_usdt", "10.00"), "10.00"),
        ),
        "swap_organic_only": str(settings.get("tm_swap_organic_only", "true")).lower() == "true",
        "timezone": tz_name,
    }


async def get_tm_shop_state(
    db: Database,
    user_id: int,
    settings: Optional[dict[str, str]] = None,
) -> dict[str, Any]:
    """Return complete JSON-safe TM Shop, Vault, and Daily Swap Pool state for `user_id`."""
    assert db.pool is not None
    if settings is None:
        settings = await db.get_all_settings()
    cfg = get_tm_shop_config(settings)
    today = get_local_today(cfg["timezone"])

    async with db.pool.acquire() as conn:
        user = await conn.fetchrow(
            """
            SELECT COALESCE(tm_balance, 0) AS tm_balance,
                   COALESCE(balance, 0) AS balance,
                   COALESCE(streak_freezes, 0) AS streak_freezes,
                   COALESCE(boost_pct, 0) AS boost_pct,
                   boost_expires_at,
                   COALESCE(trust_status, 'organic') AS trust_status
            FROM users
            WHERE user_id = $1
            """,
            int(user_id),
        )
        pool_row = await conn.fetchrow(
            """
            SELECT COALESCE(usdt_swapped, 0) AS usdt_swapped,
                   COALESCE(tm_burned, 0) AS tm_burned,
                   COALESCE(swap_count, 0) AS swap_count
            FROM tm_daily_swap_pool
            WHERE pool_date = $1
            """,
            today,
        )
        today_orders = await conn.fetchrow(
            """
            SELECT
                COUNT(*) FILTER (WHERE item_type = 'mystery_crate')::INT AS crates_today,
                COALESCE(SUM(reward_amount) FILTER (WHERE item_type = 'usdt_swap'), 0) AS user_swapped_usdt
            FROM tm_shop_orders
            WHERE user_id = $1
              AND (created_at AT TIME ZONE $2)::DATE = $3
            """,
            int(user_id),
            cfg["timezone"],
            today,
        )

    now_utc = datetime.now(timezone.utc)
    boost_exp = user["boost_expires_at"] if user else None
    if boost_exp is not None and boost_exp.tzinfo is None:
        boost_exp = boost_exp.replace(tzinfo=timezone.utc)
    boost_pct = int(user["boost_pct"] or 0) if user else 0
    boost_active = bool(boost_exp is not None and boost_exp > now_utc and boost_pct > 0)

    global_cap = cfg["swap_global_daily_cap_usdt"]
    global_swapped = Decimal(pool_row["usdt_swapped"]) if pool_row else Decimal("0")
    global_remaining = max(Decimal("0"), (global_cap - global_swapped).quantize(Decimal("0.0001")))

    user_swapped = Decimal(today_orders["user_swapped_usdt"]) if today_orders else Decimal("0")
    crates_today = int(today_orders["crates_today"] or 0) if today_orders else 0

    return {
        "enabled": cfg["enabled"],
        "tm_balance": float(Decimal(user["tm_balance"])) if user else 0.0,
        "usdt_balance": float(Decimal(user["balance"])) if user else 0.0,
        "trust_status": str(user["trust_status"]) if user else "organic",
        "streak_freezes": int(user["streak_freezes"] or 0) if user else 0,
        "boost_pct": boost_pct if boost_active else 0,
        "boost_expires_at": _iso_utc(boost_exp) if boost_active else None,
        "boost_active": boost_active,
        "crates_opened_today": crates_today,
        "user_swapped_today_usdt": float(user_swapped),
        "swap_pool": {
            "enabled": cfg["swap_enabled"],
            "global_cap_usdt": float(global_cap),
            "global_swapped_today_usdt": float(global_swapped),
            "global_remaining_usdt": float(global_remaining),
            "rate_tm_per_usdt": cfg["swap_rate_tm_per_usdt"],
            "min_tm": cfg["swap_min_tm"],
            "user_daily_cap_usdt": float(cfg["swap_user_daily_cap_usdt"]),
            "user_remaining_usdt": float(
                max(Decimal("0"), (cfg["swap_user_daily_cap_usdt"] - user_swapped).quantize(Decimal("0.0001")))
            ),
            "organic_only": cfg["swap_organic_only"],
        },
        "items": {
            "freeze_cost": cfg["freeze_cost"],
            "freeze_max_hold": cfg["freeze_max_hold"],
            "booster_cost": cfg["booster_cost"],
            "booster_pct": cfg["booster_pct"],
            "booster_hours": cfg["booster_hours"],
            "crate_enabled": cfg["crate_enabled"],
            "crate_cost": cfg["crate_cost"],
            "crate_daily_limit": cfg["crate_daily_limit"],
        },
    }


async def buy_streak_freeze(db: Database, user_id: int) -> dict[str, Any]:
    """Atomically spend TM to purchase 1 Streak Freeze Shield (up to max_hold)."""
    assert db.pool is not None
    lock_key = f"lock:tm_shop:{int(user_id)}"
    if not await db.acquire_lock(lock_key, ttl=8):
        raise TMShopError("Another shop transaction is in progress. Please wait.", 429)

    try:
        settings = await db.get_all_settings()
        cfg = get_tm_shop_config(settings)
        if not cfg["enabled"]:
            raise TMShopError("TM Shop is currently paused by admin.", 400)

        cost = Decimal(cfg["freeze_cost"])
        max_hold = cfg["freeze_max_hold"]

        async with db.pool.acquire() as conn:
            async with conn.transaction():
                row = await conn.fetchrow(
                    """
                    UPDATE users
                    SET tm_balance = COALESCE(tm_balance, 0) - $2,
                        streak_freezes = COALESCE(streak_freezes, 0) + 1,
                        last_active_at = NOW()
                    WHERE user_id = $1
                      AND is_banned = FALSE
                      AND COALESCE(tm_balance, 0) >= $2
                      AND COALESCE(streak_freezes, 0) < $3
                    RETURNING tm_balance, streak_freezes
                    """,
                    int(user_id),
                    cost,
                    max_hold,
                )
                if not row:
                    chk = await conn.fetchrow(
                        "SELECT COALESCE(tm_balance, 0) AS tm_balance, COALESCE(streak_freezes, 0) AS streak_freezes, is_banned FROM users WHERE user_id = $1",
                        int(user_id),
                    )
                    if not chk or chk["is_banned"]:
                        raise TMShopError("Account not eligible.", 403)
                    if int(chk["streak_freezes"]) >= max_hold:
                        raise TMShopError(
                            f"You already hold the maximum of {max_hold} Streak Freeze Shields.", 400
                        )
                    raise TMShopError(
                        f"Insufficient TM balance. You need {cfg['freeze_cost']} TM.", 400
                    )

                await conn.execute(
                    """
                    INSERT INTO tm_transactions (user_id, amount, tx_type, note)
                    VALUES ($1, $2, 'shop_freeze', $3)
                    """,
                    int(user_id),
                    -cost,
                    f"Purchased Streak Freeze Shield (-{cfg['freeze_cost']} TM)",
                )
                await conn.execute(
                    """
                    INSERT INTO tm_shop_orders (user_id, item_type, tm_spent, reward_type, reward_amount, meta_json)
                    VALUES ($1, 'streak_freeze', $2, 'shield', 1, $3::jsonb)
                    """,
                    int(user_id),
                    cost,
                    json.dumps({"streak_freezes": int(row["streak_freezes"])}),
                )

        state = await get_tm_shop_state(db, int(user_id), settings=settings)
        try:
            await publish_user_event(
                int(user_id),
                "tm_shop_updated",
                {"action": "buy_freeze", "tm_balance": state["tm_balance"], "streak_freezes": state["streak_freezes"]},
            )
        except Exception:
            pass

        return {
            "ok": True,
            "item": "streak_freeze",
            "tm_spent": float(cost),
            "streak_freezes": state["streak_freezes"],
            "tm_balance": state["tm_balance"],
            "shop": state,
        }
    finally:
        await db.release_lock(lock_key)


async def buy_reward_booster(db: Database, user_id: int) -> dict[str, Any]:
    """Atomically spend TM to activate or extend the 24h Reward Booster."""
    assert db.pool is not None
    lock_key = f"lock:tm_shop:{int(user_id)}"
    if not await db.acquire_lock(lock_key, ttl=8):
        raise TMShopError("Another shop transaction is in progress. Please wait.", 429)

    try:
        settings = await db.get_all_settings()
        cfg = get_tm_shop_config(settings)
        if not cfg["enabled"]:
            raise TMShopError("TM Shop is currently paused by admin.", 400)

        cost = Decimal(cfg["booster_cost"])
        pct = cfg["booster_pct"]
        hours = cfg["booster_hours"]

        async with db.pool.acquire() as conn:
            async with conn.transaction():
                row = await conn.fetchrow(
                    """
                    UPDATE users
                    SET tm_balance = COALESCE(tm_balance, 0) - $2,
                        boost_pct = $3,
                        boost_expires_at = GREATEST(COALESCE(boost_expires_at, NOW()), NOW()) + make_interval(hours => $4),
                        last_active_at = NOW()
                    WHERE user_id = $1
                      AND is_banned = FALSE
                      AND COALESCE(tm_balance, 0) >= $2
                    RETURNING tm_balance, boost_pct, boost_expires_at
                    """,
                    int(user_id),
                    cost,
                    pct,
                    hours,
                )
                if not row:
                    raise TMShopError(
                        f"Insufficient TM balance. You need {cfg['booster_cost']} TM.", 400
                    )

                await conn.execute(
                    """
                    INSERT INTO tm_transactions (user_id, amount, tx_type, note)
                    VALUES ($1, $2, 'shop_booster', $3)
                    """,
                    int(user_id),
                    -cost,
                    f"Activated +{pct}% Reward Booster for {hours}h",
                )
                await conn.execute(
                    """
                    INSERT INTO tm_shop_orders (user_id, item_type, tm_spent, reward_type, reward_amount, meta_json)
                    VALUES ($1, 'reward_booster', $2, 'booster', $3, $4::jsonb)
                    """,
                    int(user_id),
                    cost,
                    Decimal(pct),
                    json.dumps({"hours": hours, "boost_expires_at": _iso_utc(row["boost_expires_at"])}),
                )

        state = await get_tm_shop_state(db, int(user_id), settings=settings)
        try:
            await publish_user_event(
                int(user_id),
                "tm_shop_updated",
                {
                    "action": "buy_booster",
                    "tm_balance": state["tm_balance"],
                    "boost_pct": state["boost_pct"],
                    "boost_expires_at": state["boost_expires_at"],
                },
            )
        except Exception:
            pass

        return {
            "ok": True,
            "item": "reward_booster",
            "tm_spent": float(cost),
            "boost_pct": state["boost_pct"],
            "boost_expires_at": state["boost_expires_at"],
            "tm_balance": state["tm_balance"],
            "shop": state,
        }
    finally:
        await db.release_lock(lock_key)


def _roll_mystery_crate() -> dict[str, Any]:
    """
    Weighted cryptographic RNG roll (0..999):
      - 45.0% (0..449):   15–40 TM (Common)
      - 28.0% (450..729): 55–90 TM (Uncommon)
      - 15.0% (730..879): +$0.0050 USDT (Rare Cash Drop)
      -  8.0% (880..959): 120–200 TM (Epic TM Drop)
      -  3.5% (960..994): +$0.0200 USDT (Epic Cash Drop)
      -  0.5% (995..999): +$0.1000 USDT (Jackpot)
    """
    r = secrets.randbelow(1000)
    if r < 450:
        amt = 15 + secrets.randbelow(26)  # 15..40
        return {"rarity": "common", "label": "Common Drop", "reward_type": "tm", "reward_amount": Decimal(amt)}
    if r < 730:
        amt = 55 + secrets.randbelow(36)  # 55..90
        return {"rarity": "uncommon", "label": "Uncommon Drop", "reward_type": "tm", "reward_amount": Decimal(amt)}
    if r < 880:
        return {"rarity": "rare", "label": "Rare Cash Drop", "reward_type": "usdt", "reward_amount": Decimal("0.0050")}
    if r < 960:
        amt = 120 + secrets.randbelow(81)  # 120..200
        return {"rarity": "epic", "label": "Epic TM Drop", "reward_type": "tm", "reward_amount": Decimal(amt)}
    if r < 995:
        return {"rarity": "epic_cash", "label": "Epic Cash Drop", "reward_type": "usdt", "reward_amount": Decimal("0.0200")}
    return {"rarity": "jackpot", "label": "JACKPOT!", "reward_type": "usdt", "reward_amount": Decimal("0.1000")}


async def open_mystery_crate(db: Database, user_id: int) -> dict[str, Any]:
    """Atomically spend TM, roll weighted Mystery Crate, and credit TM or USDT in one transaction."""
    assert db.pool is not None
    lock_key = f"lock:tm_shop:{int(user_id)}"
    if not await db.acquire_lock(lock_key, ttl=8):
        raise TMShopError("Another shop transaction is in progress. Please wait.", 429)

    try:
        settings = await db.get_all_settings()
        cfg = get_tm_shop_config(settings)
        if not cfg["enabled"] or not cfg["crate_enabled"]:
            raise TMShopError("Lucky Mystery Crate is currently paused by admin.", 400)

        cost = Decimal(cfg["crate_cost"])
        daily_limit = cfg["crate_daily_limit"]
        today = get_local_today(cfg["timezone"])
        roll = _roll_mystery_crate()
        reward_type = roll["reward_type"]
        reward_amount: Decimal = roll["reward_amount"]

        async with db.pool.acquire() as conn:
            async with conn.transaction():
                # Lock user row first to serialize daily limit check + balance deduction
                user_row = await conn.fetchrow(
                    """
                    SELECT COALESCE(tm_balance, 0) AS tm_balance,
                           COALESCE(balance, 0) AS balance,
                           is_banned
                    FROM users
                    WHERE user_id = $1
                    FOR UPDATE
                    """,
                    int(user_id),
                )
                if not user_row or user_row["is_banned"]:
                    raise TMShopError("Account not eligible.", 403)

                opened_today = await conn.fetchval(
                    """
                    SELECT COUNT(*)::INT
                    FROM tm_shop_orders
                    WHERE user_id = $1
                      AND item_type = 'mystery_crate'
                      AND (created_at AT TIME ZONE $2)::DATE = $3
                    """,
                    int(user_id),
                    cfg["timezone"],
                    today,
                )
                if int(opened_today or 0) >= daily_limit:
                    raise TMShopError(
                        f"Daily crate limit reached ({daily_limit}/{daily_limit} opened today). Come back tomorrow!",
                        400,
                    )

                if reward_type == "tm":
                    updated = await conn.fetchrow(
                        """
                        UPDATE users
                        SET tm_balance = COALESCE(tm_balance, 0) - $2 + $3,
                            tm_total_earned = COALESCE(tm_total_earned, 0) + $3,
                            last_active_at = NOW()
                        WHERE user_id = $1
                          AND COALESCE(tm_balance, 0) >= $2
                        RETURNING balance, tm_balance
                        """,
                        int(user_id),
                        cost,
                        reward_amount,
                    )
                else:
                    updated = await conn.fetchrow(
                        """
                        UPDATE users
                        SET tm_balance = COALESCE(tm_balance, 0) - $2,
                            balance = COALESCE(balance, 0) + $3,
                            total_earned = COALESCE(total_earned, 0) + $3,
                            last_active_at = NOW()
                        WHERE user_id = $1
                          AND COALESCE(tm_balance, 0) >= $2
                        RETURNING balance, tm_balance
                        """,
                        int(user_id),
                        cost,
                        reward_amount,
                    )

                if not updated:
                    raise TMShopError(
                        f"Insufficient TM balance. You need {cfg['crate_cost']} TM.", 400
                    )

                await conn.execute(
                    """
                    INSERT INTO tm_transactions (user_id, amount, tx_type, note)
                    VALUES ($1, $2, 'shop_crate', $3)
                    """,
                    int(user_id),
                    -cost,
                    f"Opened Lucky Mystery Crate (-{cfg['crate_cost']} TM)",
                )
                if reward_type == "tm":
                    await conn.execute(
                        """
                        INSERT INTO tm_transactions (user_id, amount, tx_type, note)
                        VALUES ($1, $2, 'crate_reward', $3)
                        """,
                        int(user_id),
                        reward_amount,
                        f"Mystery Crate {roll['label']}: +{int(reward_amount)} TM",
                    )

                await conn.execute(
                    """
                    INSERT INTO tm_shop_orders (user_id, item_type, tm_spent, reward_type, reward_amount, meta_json)
                    VALUES ($1, 'mystery_crate', $2, $3, $4, $5::jsonb)
                    """,
                    int(user_id),
                    cost,
                    reward_type,
                    reward_amount,
                    json.dumps({"rarity": roll["rarity"], "label": roll["label"]}),
                )

        state = await get_tm_shop_state(db, int(user_id), settings=settings)
        try:
            if reward_type == "usdt":
                await publish_user_event(
                    int(user_id),
                    "balance_updated",
                    {
                        "balance": state["usdt_balance"],
                        "reason": "mystery_crate",
                        "amount": float(reward_amount),
                    },
                )
            await publish_user_event(
                int(user_id),
                "tm_shop_updated",
                {
                    "action": "open_crate",
                    "tm_balance": state["tm_balance"],
                    "usdt_balance": state["usdt_balance"],
                },
            )
        except Exception:
            pass

        return {
            "ok": True,
            "item": "mystery_crate",
            "tm_spent": float(cost),
            "rarity": roll["rarity"],
            "label": roll["label"],
            "reward_type": reward_type,
            "reward_amount": float(reward_amount),
            "tm_balance": state["tm_balance"],
            "usdt_balance": state["usdt_balance"],
            "shop": state,
        }
    finally:
        await db.release_lock(lock_key)


async def swap_tm_to_usdt(db: Database, user_id: int, tm_amount: int) -> dict[str, Any]:
    """
    Atomically convert TM -> USDT inside ONE PostgreSQL transaction with:
      - Row-locked Global Daily USDT Treasury Cap (`tm_daily_swap_pool FOR UPDATE`)
      - Per-user Daily USDT Cap
      - Organic-only anti-fraud guard
      - Conditional TM deduction (`WHERE COALESCE(tm_balance, 0) >= $tm`)
    """
    assert db.pool is not None
    lock_key = f"lock:tm_swap:{int(user_id)}"
    if not await db.acquire_lock(lock_key, ttl=10):
        raise TMShopError("A swap is already in progress. Please wait a moment.", 429)

    try:
        settings = await db.get_all_settings()
        cfg = get_tm_shop_config(settings)
        if not cfg["enabled"] or not cfg["swap_enabled"]:
            raise TMShopError("TM -> USDT Exchange Pool is currently paused by admin.", 400)

        try:
            tm_int = int(tm_amount)
        except (TypeError, ValueError):
            raise TMShopError("Invalid TM amount.", 400)

        if tm_int < cfg["swap_min_tm"]:
            raise TMShopError(f"Minimum swap amount is {cfg['swap_min_tm']} TM.", 400)

        rate = Decimal(cfg["swap_rate_tm_per_usdt"])
        tm_dec = Decimal(tm_int)
        usdt_out = (tm_dec / rate).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)
        if usdt_out <= 0:
            raise TMShopError("Swap amount is too small to yield USDT.", 400)

        today = get_local_today(cfg["timezone"])
        global_cap = cfg["swap_global_daily_cap_usdt"]
        user_cap = cfg["swap_user_daily_cap_usdt"]

        async with db.pool.acquire() as conn:
            async with conn.transaction():
                # 1. Ensure today's global pool row exists & lock it FOR UPDATE
                await conn.execute(
                    "INSERT INTO tm_daily_swap_pool (pool_date) VALUES ($1) ON CONFLICT DO NOTHING",
                    today,
                )
                pool_row = await conn.fetchrow(
                    """
                    SELECT COALESCE(usdt_swapped, 0) AS usdt_swapped
                    FROM tm_daily_swap_pool
                    WHERE pool_date = $1
                    FOR UPDATE
                    """,
                    today,
                )
                global_swapped = Decimal(pool_row["usdt_swapped"]) if pool_row else Decimal("0")
                if global_swapped + usdt_out > global_cap:
                    rem = max(Decimal("0"), (global_cap - global_swapped).quantize(Decimal("0.0001")))
                    if rem <= 0:
                        raise TMShopError(
                            "Today's global USDT swap pool is full. Resets at midnight!", 400
                        )
                    raise TMShopError(
                        f"Exceeds today's remaining global swap pool (${rem:.4f} USDT left).", 400
                    )

                # 2. Lock user row & verify organic guard + balance
                user_row = await conn.fetchrow(
                    """
                    SELECT COALESCE(tm_balance, 0) AS tm_balance,
                           COALESCE(balance, 0) AS balance,
                           COALESCE(trust_status, 'organic') AS trust_status,
                           is_banned
                    FROM users
                    WHERE user_id = $1
                    FOR UPDATE
                    """,
                    int(user_id),
                )
                if not user_row or user_row["is_banned"]:
                    raise TMShopError("Account not eligible for TM swap.", 403)

                trust = str(user_row["trust_status"] or "organic").strip().lower()
                if cfg["swap_organic_only"] and trust not in ("organic", "whitelisted"):
                    raise TMShopError(
                        "TM -> USDT swap is restricted to verified organic accounts.", 403
                    )

                # 3. Verify user daily swap cap
                user_swapped_today = await conn.fetchval(
                    """
                    SELECT COALESCE(SUM(reward_amount), 0)
                    FROM tm_shop_orders
                    WHERE user_id = $1
                      AND item_type = 'usdt_swap'
                      AND (created_at AT TIME ZONE $2)::DATE = $3
                    """,
                    int(user_id),
                    cfg["timezone"],
                    today,
                )
                user_swapped_dec = Decimal(user_swapped_today or 0)
                if user_swapped_dec + usdt_out > user_cap:
                    rem_u = max(Decimal("0"), (user_cap - user_swapped_dec).quantize(Decimal("0.0001")))
                    raise TMShopError(
                        f"Daily swap cap is ${user_cap:.2f} USDT (you have ${rem_u:.4f} USDT remaining today).",
                        400,
                    )

                # 4. Atomic conditional deduction of TM and credit of USDT
                updated = await conn.fetchrow(
                    """
                    UPDATE users
                    SET tm_balance = COALESCE(tm_balance, 0) - $2,
                        balance = COALESCE(balance, 0) + $3,
                        total_earned = COALESCE(total_earned, 0) + $3,
                        last_active_at = NOW()
                    WHERE user_id = $1
                      AND COALESCE(tm_balance, 0) >= $2
                    RETURNING balance, tm_balance
                    """,
                    int(user_id),
                    tm_dec,
                    usdt_out,
                )
                if not updated:
                    raise TMShopError(
                        f"Insufficient TM balance. You need {tm_int} TM.", 400
                    )

                # 5. Update global pool & audit logs
                await conn.execute(
                    """
                    UPDATE tm_daily_swap_pool
                    SET usdt_swapped = COALESCE(usdt_swapped, 0) + $2,
                        tm_burned = COALESCE(tm_burned, 0) + $3,
                        swap_count = COALESCE(swap_count, 0) + 1,
                        updated_at = NOW()
                    WHERE pool_date = $1
                    """,
                    today,
                    usdt_out,
                    tm_dec,
                )
                await conn.execute(
                    """
                    INSERT INTO tm_transactions (user_id, amount, tx_type, note)
                    VALUES ($1, $2, 'usdt_swap', $3)
                    """,
                    int(user_id),
                    -tm_dec,
                    f"Swapped {tm_int} TM -> +${usdt_out:.4f} USDT",
                )
                await conn.execute(
                    """
                    INSERT INTO tm_shop_orders (user_id, item_type, tm_spent, reward_type, reward_amount, meta_json)
                    VALUES ($1, 'usdt_swap', $2, 'usdt', $3, $4::jsonb)
                    """,
                    int(user_id),
                    tm_dec,
                    usdt_out,
                    json.dumps({"rate_tm_per_usdt": int(rate), "pool_date": today.isoformat()}),
                )

        state = await get_tm_shop_state(db, int(user_id), settings=settings)
        try:
            await publish_user_event(
                int(user_id),
                "balance_updated",
                {
                    "balance": state["usdt_balance"],
                    "reason": "tm_swap",
                    "amount": float(usdt_out),
                },
            )
            await publish_user_event(
                int(user_id),
                "tm_shop_updated",
                {
                    "action": "usdt_swap",
                    "tm_balance": state["tm_balance"],
                    "usdt_balance": state["usdt_balance"],
                },
            )
        except Exception:
            pass

        return {
            "ok": True,
            "item": "usdt_swap",
            "tm_spent": float(tm_dec),
            "usdt_received": float(usdt_out),
            "tm_balance": state["tm_balance"],
            "usdt_balance": state["usdt_balance"],
            "shop": state,
        }
    finally:
        await db.release_lock(lock_key)
