import asyncio
import json
import logging
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from html import escape
from typing import Any, Optional
from zoneinfo import ZoneInfo

import httpx
from aiogram import Bot

from config import config
from db import Database
from emojis import e
from realtime import publish_user_event
from xrocket_service import (
    SUCCESS_STATUSES as XROCKET_SUCCESS_STATUSES,
    _build_headers as _xr_build_headers,
    _format_decimal_str as _xr_format_decimal_str,
    _normalize_base_url as _xr_normalize_base_url,
    get_xrocket_settings,
)

logger = logging.getLogger(__name__)

DEFAULT_REF_PRIZES: dict[str, dict[str, Any]] = {
    "1": {"type": "usdt", "amount": 3.0},
    "2": {"type": "usdt", "amount": 2.0},
    "3": {"type": "usdt", "amount": 1.0},
    "4": {"type": "tm", "amount": 250},
    "5": {"type": "tm", "amount": 200},
    "6": {"type": "tm", "amount": 150},
    "7": {"type": "tm", "amount": 150},
    "8": {"type": "tm", "amount": 100},
    "9": {"type": "tm", "amount": 100},
    "10": {"type": "tm", "amount": 100},
}

DEFAULT_MINER_PRIZES: dict[str, dict[str, Any]] = {
    "1": {"type": "usdt", "amount": 2.5},
    "2": {"type": "usdt", "amount": 1.5},
    "3": {"type": "usdt", "amount": 1.0},
    "4": {"type": "tm", "amount": 250},
    "5": {"type": "tm", "amount": 200},
    "6": {"type": "tm", "amount": 150},
    "7": {"type": "tm", "amount": 150},
    "8": {"type": "tm", "amount": 100},
    "9": {"type": "tm", "amount": 100},
    "10": {"type": "tm", "amount": 100},
}


def parse_prizes_json(
    raw_json: Optional[str], fallback: dict[str, dict[str, Any]]
) -> dict[int, dict[str, Any]]:
    parsed: dict[int, dict[str, Any]] = {}
    src = fallback
    if raw_json:
        try:
            loaded = json.loads(raw_json)
            if isinstance(loaded, dict) and loaded:
                src = loaded
        except Exception:
            src = fallback
    for k, v in src.items():
        try:
            rank = int(k)
            if 1 <= rank <= 10 and isinstance(v, dict):
                ptype = str(v.get("type") or "tm").strip().lower()
                if ptype not in ("usdt", "tm"):
                    ptype = "tm"
                amt = float(v.get("amount") or 0)
                if amt > 0:
                    parsed[rank] = {"type": ptype, "amount": amt}
        except Exception:
            continue
    return parsed


def parse_admin_prize_shortcut(raw_text: str) -> Optional[dict[str, dict[str, Any]]]:
    """
    Parse compact Admin prize input like:
      1:3.0u,2:2.0u,3:1.0u,4-10:150tm
    or raw JSON into { "1": {"type": "usdt", "amount": 3.0}, ... }.
    """
    txt = (raw_text or "").strip()
    if not txt:
        return None
    if txt.startswith("{"):
        try:
            obj = json.loads(txt)
            if isinstance(obj, dict) and obj:
                cleaned = {}
                for k, v in obj.items():
                    r = int(k)
                    if 1 <= r <= 10 and isinstance(v, dict):
                        pt = str(v.get("type", "tm")).lower()
                        am = float(v.get("amount", 0))
                        if pt in ("usdt", "tm") and am > 0:
                            cleaned[str(r)] = {"type": pt, "amount": am}
                return cleaned if cleaned else None
        except Exception:
            return None

    result: dict[str, dict[str, Any]] = {}
    for token in txt.replace("\n", ",").split(","):
        token = token.strip()
        if not token:
            continue
        if ":" not in token:
            return None
        rank_part, prize_part = token.split(":", 1)
        rank_part = rank_part.strip()
        prize_part = prize_part.strip().lower()
        if prize_part.endswith("usdt"):
            ptype = "usdt"
            amt_str = prize_part[:-4].strip()
        elif prize_part.endswith("u"):
            ptype = "usdt"
            amt_str = prize_part[:-1].strip()
        elif prize_part.endswith("tm"):
            ptype = "tm"
            amt_str = prize_part[:-2].strip()
        else:
            return None
        try:
            amt = float(amt_str)
            if amt <= 0:
                return None
        except ValueError:
            return None

        if "-" in rank_part:
            a_s, b_s = rank_part.split("-", 1)
            try:
                a, b = int(a_s.strip()), int(b_s.strip())
            except ValueError:
                return None
            if a < 1 or b > 10 or a > b:
                return None
            for r in range(a, b + 1):
                result[str(r)] = {"type": ptype, "amount": amt}
        else:
            try:
                r = int(rank_part)
            except ValueError:
                return None
            if not (1 <= r <= 10):
                return None
            result[str(r)] = {"type": ptype, "amount": amt}

    return result if result else None


def mask_display_name(username: Optional[str], full_name: Optional[str], user_id: int) -> str:
    u = (username or "").strip().lstrip("@")
    if u:
        if len(u) <= 3:
            return f"@{u[0]}**"
        return f"@{u[:2]}***{u[-1]}"
    fn = (full_name or "").strip()
    if fn:
        first = fn.split()[0]
        if len(first) <= 2:
            return f"{first}*"
        return f"{first[:2]}***"
    return f"Miner #{str(user_id)[-4:]}"


def _resolve_tz(tz_name: str) -> ZoneInfo:
    try:
        return ZoneInfo((tz_name or "UTC").strip() or "UTC")
    except Exception:
        return ZoneInfo("UTC")


async def ensure_active_sprint(db: Database) -> dict[str, Any]:
    """
    Ensure the current Monday 00:00 -> Sunday 23:59:59 weekly sprint row exists
    and return its metadata + seconds_remaining.
    """
    assert db.pool is not None
    settings = await db.get_all_settings()
    tz = _resolve_tz(settings.get("sprint_timezone", "UTC"))
    now_local = datetime.now(tz)
    iso_year, iso_week, iso_weekday = now_local.isocalendar()
    week_key = f"{iso_year}-W{iso_week:02d}"

    monday_local = (now_local - timedelta(days=iso_weekday - 1)).replace(
        hour=0, minute=0, second=0, microsecond=0
    )
    sunday_local = monday_local + timedelta(days=6, hours=23, minutes=59, seconds=59)

    starts_utc = monday_local.astimezone(timezone.utc)
    ends_utc = sunday_local.astimezone(timezone.utc)

    await db.pool.execute(
        """
        INSERT INTO weekly_sprints (week_key, starts_at, ends_at, status)
        VALUES ($1, $2, $3, 'active')
        ON CONFLICT (week_key) DO NOTHING
        """,
        week_key,
        starts_utc,
        ends_utc,
    )
    row = await db.pool.fetchrow(
        "SELECT * FROM weekly_sprints WHERE week_key = $1",
        week_key,
    )
    sprint = dict(row)
    now_utc = datetime.now(timezone.utc)
    exp = sprint["ends_at"]
    if exp.tzinfo is None:
        exp = exp.replace(tzinfo=timezone.utc)
    sprint["seconds_remaining"] = max(0, int((exp - now_utc).total_seconds()))
    return sprint


async def _query_top_referrers(
    db: Database, starts_at: datetime, ends_at: datetime, limit: int = 10
) -> list[dict[str, Any]]:
    assert db.pool is not None
    rows = await db.pool.fetch(
        """
        SELECT
            ref.user_id,
            ref.username,
            ref.full_name,
            COUNT(u.user_id)::INT AS score
        FROM users u
        JOIN users ref ON ref.user_id = u.referrer_id
        WHERE u.created_at >= $1
          AND u.created_at <= $2
          AND COALESCE(u.referral_credited, FALSE) = TRUE
          AND COALESCE(u.trust_status, 'organic') IN ('organic', 'whitelisted')
          AND COALESCE(u.is_banned, FALSE) = FALSE
          AND COALESCE(ref.trust_status, 'organic') IN ('organic', 'whitelisted')
          AND COALESCE(ref.is_banned, FALSE) = FALSE
        GROUP BY ref.user_id, ref.username, ref.full_name
        ORDER BY score DESC, ref.user_id ASC
        LIMIT $3
        """,
        starts_at,
        ends_at,
        int(limit),
    )
    return [dict(r) for r in rows]


async def _query_top_miners(
    db: Database, starts_at: datetime, ends_at: datetime, limit: int = 10
) -> list[dict[str, Any]]:
    assert db.pool is not None
    rows = await db.pool.fetch(
        """
        SELECT
            u.user_id,
            u.username,
            u.full_name,
            COUNT(ut.id)::INT AS score
        FROM user_tasks ut
        JOIN users u ON u.user_id = ut.user_id
        LEFT JOIN task_retention_watches trw
               ON trw.user_id = ut.user_id AND trw.task_id = ut.task_id
        WHERE ut.joined_at >= $1
          AND ut.joined_at <= $2
          AND ut.status <> 'penalized'
          AND COALESCE(trw.status, 'ok') <> 'clawed_back'
          AND COALESCE(u.trust_status, 'organic') IN ('organic', 'whitelisted')
          AND COALESCE(u.is_banned, FALSE) = FALSE
        GROUP BY u.user_id, u.username, u.full_name
        ORDER BY score DESC, u.user_id ASC
        LIMIT $3
        """,
        starts_at,
        ends_at,
        int(limit),
    )
    return [dict(r) for r in rows]


async def _query_viewer_scores(
    db: Database, viewer_user_id: int, starts_at: datetime, ends_at: datetime
) -> tuple[int, int]:
    assert db.pool is not None
    ref_score = await db.pool.fetchval(
        """
        SELECT COUNT(u.user_id)::INT
        FROM users u
        WHERE u.referrer_id = $1
          AND u.created_at >= $2
          AND u.created_at <= $3
          AND COALESCE(u.referral_credited, FALSE) = TRUE
          AND COALESCE(u.trust_status, 'organic') IN ('organic', 'whitelisted')
          AND COALESCE(u.is_banned, FALSE) = FALSE
        """,
        int(viewer_user_id),
        starts_at,
        ends_at,
    )
    miner_score = await db.pool.fetchval(
        """
        SELECT COUNT(ut.id)::INT
        FROM user_tasks ut
        LEFT JOIN task_retention_watches trw
               ON trw.user_id = ut.user_id AND trw.task_id = ut.task_id
        WHERE ut.user_id = $1
          AND ut.joined_at >= $2
          AND ut.joined_at <= $3
          AND ut.status <> 'penalized'
          AND COALESCE(trw.status, 'ok') <> 'clawed_back'
        """,
        int(viewer_user_id),
        starts_at,
        ends_at,
    )
    return int(ref_score or 0), int(miner_score or 0)


async def get_sprint_leaderboard(
    db: Database,
    sprint_id: Optional[int] = None,
    viewer_user_id: Optional[int] = None,
) -> dict[str, Any]:
    """Return full Weekly Sprint leaderboard, prizes, viewer position, and last week's Hall of Fame."""
    assert db.pool is not None
    settings = await db.get_all_settings()
    enabled = str(settings.get("sprint_enabled", "true")).strip().lower() == "true"

    if sprint_id is not None:
        srow = await db.pool.fetchrow("SELECT * FROM weekly_sprints WHERE id = $1", int(sprint_id))
        sprint = dict(srow) if srow else await ensure_active_sprint(db)
    else:
        sprint = await ensure_active_sprint(db)

    now_utc = datetime.now(timezone.utc)
    ends_at = sprint["ends_at"]
    if ends_at.tzinfo is None:
        ends_at = ends_at.replace(tzinfo=timezone.utc)
    starts_at = sprint["starts_at"]
    if starts_at.tzinfo is None:
        starts_at = starts_at.replace(tzinfo=timezone.utc)
    seconds_remaining = max(0, int((ends_at - now_utc).total_seconds()))

    ref_prizes = parse_prizes_json(settings.get("sprint_ref_prizes_json"), DEFAULT_REF_PRIZES)
    miner_prizes = parse_prizes_json(settings.get("sprint_miner_prizes_json"), DEFAULT_MINER_PRIZES)

    try:
        min_ref_score = max(1, int(settings.get("sprint_min_ref_score", "3")))
    except Exception:
        min_ref_score = 3
    try:
        min_miner_score = max(1, int(settings.get("sprint_min_miner_score", "5")))
    except Exception:
        min_miner_score = 5

    raw_refs = await _query_top_referrers(db, starts_at, ends_at, limit=10)
    raw_miners = await _query_top_miners(db, starts_at, ends_at, limit=10)

    def _enrich(rows: list[dict[str, Any]], prize_map: dict[int, dict[str, Any]], min_req: int) -> list[dict[str, Any]]:
        out = []
        for idx, r in enumerate(rows, start=1):
            uid = int(r["user_id"])
            score = int(r["score"] or 0)
            p = prize_map.get(idx, {"type": "tm", "amount": 0})
            out.append({
                "rank": idx,
                "user_id": uid,
                "display_name": mask_display_name(r.get("username"), r.get("full_name"), uid),
                "is_me": viewer_user_id is not None and uid == int(viewer_user_id),
                "score": score,
                "qualified": score >= min_req,
                "prize_type": p["type"],
                "prize_amount": float(p["amount"]),
            })
        return out

    referrers = _enrich(raw_refs, ref_prizes, min_ref_score)
    miners = _enrich(raw_miners, miner_prizes, min_miner_score)

    total_usdt_pool = sum(
        float(p["amount"]) for p in list(ref_prizes.values()) + list(miner_prizes.values()) if p["type"] == "usdt"
    )
    total_tm_pool = sum(
        float(p["amount"]) for p in list(ref_prizes.values()) + list(miner_prizes.values()) if p["type"] == "tm"
    )

    viewer_ref_rank = None
    viewer_miner_rank = None
    viewer_ref_score = 0
    viewer_miner_score = 0
    if viewer_user_id is not None:
        viewer_ref_score, viewer_miner_score = await _query_viewer_scores(
            db, int(viewer_user_id), starts_at, ends_at
        )
        for item in referrers:
            if item["is_me"]:
                viewer_ref_rank = item["rank"]
                break
        for item in miners:
            if item["is_me"]:
                viewer_miner_rank = item["rank"]
                break

    tenth_ref_score = referrers[-1]["score"] if len(referrers) >= 10 else min_ref_score
    tenth_miner_score = miners[-1]["score"] if len(miners) >= 10 else min_miner_score

    # Last completed sprint Hall of Fame
    last_sprint = await db.pool.fetchrow(
        """
        SELECT id, week_key, total_usdt_paid, total_tm_paid, finalized_at
        FROM weekly_sprints
        WHERE status = 'completed'
        ORDER BY ends_at DESC
        LIMIT 1
        """
    )
    last_sprint_winners: list[dict[str, Any]] = []
    last_week_key = None
    if last_sprint:
        last_week_key = last_sprint["week_key"]
        w_rows = await db.pool.fetch(
            """
            SELECT w.*, u.username, u.full_name
            FROM weekly_sprint_winners w
            LEFT JOIN users u ON u.user_id = w.user_id
            WHERE w.sprint_id = $1
            ORDER BY w.category ASC, w.rank ASC
            """,
            int(last_sprint["id"]),
        )
        for w in w_rows:
            uid = int(w["user_id"])
            last_sprint_winners.append({
                "category": w["category"],
                "rank": int(w["rank"]),
                "display_name": mask_display_name(w.get("username"), w.get("full_name"), uid),
                "is_me": viewer_user_id is not None and uid == int(viewer_user_id),
                "score": int(w["score"] or 0),
                "prize_type": w["prize_type"],
                "prize_amount": float(Decimal(w["prize_amount"] or 0)),
                "payout_method": w.get("payout_method") or "",
                "payout_status": w.get("payout_status") or "paid",
            })

    return {
        "enabled": enabled,
        "sprint_id": int(sprint["id"]),
        "week_key": sprint["week_key"],
        "starts_at": starts_at.isoformat(),
        "ends_at": ends_at.isoformat(),
        "seconds_remaining": seconds_remaining,
        "total_usdt_pool": round(total_usdt_pool, 2),
        "total_tm_pool": int(round(total_tm_pool)),
        "min_ref_score": min_ref_score,
        "min_miner_score": min_miner_score,
        "ref_prizes": {str(k): v for k, v in ref_prizes.items()},
        "miner_prizes": {str(k): v for k, v in miner_prizes.items()},
        "referrers": referrers,
        "miners": miners,
        "viewer_ref_rank": viewer_ref_rank,
        "viewer_ref_score": viewer_ref_score,
        "viewer_ref_needed_for_top10": max(0, (tenth_ref_score + 1) - viewer_ref_score) if viewer_ref_rank is None else 0,
        "viewer_miner_rank": viewer_miner_rank,
        "viewer_miner_score": viewer_miner_score,
        "viewer_miner_needed_for_top10": max(0, (tenth_miner_score + 1) - viewer_miner_score) if viewer_miner_rank is None else 0,
        "last_week_key": last_week_key,
        "last_sprint_winners": last_sprint_winners,
    }


async def _try_xrocket_sprint_payout(
    db: Database,
    sprint_id: int,
    category: str,
    rank: int,
    user_id: int,
    amount_usdt: Decimal,
) -> tuple[bool, Optional[str], str]:
    """Attempt xRocket Pay API v1 instant USDT payout for a sprint winner."""
    xr_cfg = await get_xrocket_settings(db)
    if xr_cfg["enabled"] != "true" or not xr_cfg["api_key"]:
        return False, None, "xrocket_disabled"

    api_base = _xr_normalize_base_url(xr_cfg["api_base_url"])
    headers = _xr_build_headers(xr_cfg["api_key"])
    client_payout_id = f"tm_sprint_{sprint_id}_{category}_{rank}_{user_id}"
    payload = {
        "clientPayoutId": client_payout_id,
        "target": str(user_id),
        "targetType": "telegram_user_id",
        "asset": xr_cfg["asset"] or "USDT",
        "amount": _xr_format_decimal_str(amount_usdt),
        "description": f"Task Mine Weekly Sprint #{rank} Prize ({category.title()})",
    }
    try:
        async with httpx.AsyncClient(timeout=20.0) as client:
            resp = await client.post(f"{api_base}/api/v1/payouts", headers=headers, json=payload)
        body = resp.json() if resp.content else {}
        if resp.status_code in (200, 201):
            data = body.get("data") if isinstance(body, dict) and isinstance(body.get("data"), dict) else (body if isinstance(body, dict) else {})
            st = str(data.get("status") or "succeeded").strip().lower()
            ext_id = str(data.get("id") or data.get("payoutId") or client_payout_id).strip()
            if st in XROCKET_SUCCESS_STATUSES or st in ("finished", "created", "processing"):
                return True, ext_id, ""
            return False, None, f"xRocket status: {st}"
        return False, None, f"HTTP {resp.status_code}"
    except Exception as exc:
        return False, None, str(exc)[:140]


async def finalize_due_sprints(db: Database, main_bot: Bot) -> int:
    """
    Atomically settle any active weekly_sprints whose ends_at <= NOW().
    Pays TM winners to tm_balance and USDT winners via xRocket (with automatic Vault USDT fallback).
    """
    lock_key = "lock:weekly_sprint_finalize"
    acquired = await db.acquire_lock(lock_key, ttl=180)
    if not acquired:
        return 0

    settled_count = 0
    try:
        assert db.pool is not None
        settings = await db.get_all_settings()
        if str(settings.get("sprint_enabled", "true")).strip().lower() != "true":
            return 0

        due_sprints = await db.pool.fetch(
            """
            SELECT id, week_key, starts_at, ends_at
            FROM weekly_sprints
            WHERE status = 'active' AND ends_at <= NOW()
            ORDER BY ends_at ASC
            """
        )
        if not due_sprints:
            return 0

        ref_prizes = parse_prizes_json(settings.get("sprint_ref_prizes_json"), DEFAULT_REF_PRIZES)
        miner_prizes = parse_prizes_json(settings.get("sprint_miner_prizes_json"), DEFAULT_MINER_PRIZES)
        try:
            min_ref = max(1, int(settings.get("sprint_min_ref_score", "3")))
        except Exception:
            min_ref = 3
        try:
            min_miner = max(1, int(settings.get("sprint_min_miner_score", "5")))
        except Exception:
            min_miner = 5
        auto_xr = str(settings.get("sprint_auto_xrocket_payout", "true")).strip().lower() == "true"

        for sp in due_sprints:
            sid = int(sp["id"])
            week_key = str(sp["week_key"])

            # Atomically claim this sprint for settlement
            claimed = await db.pool.fetchval(
                """
                UPDATE weekly_sprints
                SET status = 'finalizing'
                WHERE id = $1 AND status = 'active'
                RETURNING id
                """,
                sid,
            )
            if not claimed:
                continue

            starts_at = sp["starts_at"]
            ends_at = sp["ends_at"]
            top_refs = [r for r in await _query_top_referrers(db, starts_at, ends_at, limit=10) if int(r["score"]) >= min_ref]
            top_miners = [m for m in await _query_top_miners(db, starts_at, ends_at, limit=10) if int(m["score"]) >= min_miner]

            # Persist winners idempotently
            for cat, rows, pmap in (
                ("referrers", top_refs, ref_prizes),
                ("miners", top_miners, miner_prizes),
            ):
                for rank_idx, r in enumerate(rows, start=1):
                    p = pmap.get(rank_idx)
                    if not p:
                        continue
                    await db.pool.execute(
                        """
                        INSERT INTO weekly_sprint_winners
                            (sprint_id, category, rank, user_id, score, prize_type, prize_amount, payout_status)
                        VALUES ($1, $2, $3, $4, $5, $6, $7, 'pending')
                        ON CONFLICT DO NOTHING
                        """,
                        sid,
                        cat,
                        rank_idx,
                        int(r["user_id"]),
                        int(r["score"]),
                        p["type"],
                        Decimal(str(p["amount"])).quantize(Decimal("0.0001")),
                    )

            pending_winners = await db.pool.fetch(
                """
                SELECT * FROM weekly_sprint_winners
                WHERE sprint_id = $1 AND payout_status = 'pending'
                ORDER BY category ASC, rank ASC
                """,
                sid,
            )

            total_usdt_paid = Decimal("0")
            total_tm_paid = Decimal("0")
            fallback_notes: list[str] = []

            for w in pending_winners:
                wid = int(w["id"])
                uid = int(w["user_id"])
                cat = str(w["category"])
                rank = int(w["rank"])
                ptype = str(w["prize_type"]).lower()
                amt = Decimal(w["prize_amount"] or 0).quantize(Decimal("0.0001"))

                if ptype == "tm":
                    async with db.pool.acquire() as conn:
                        async with conn.transaction():
                            chk = await conn.fetchval(
                                "SELECT payout_status FROM weekly_sprint_winners WHERE id = $1 FOR UPDATE",
                                wid,
                            )
                            if chk != "pending":
                                continue
                            await conn.execute(
                                """
                                UPDATE users
                                SET tm_balance = COALESCE(tm_balance, 0) + $2,
                                    tm_total_earned = COALESCE(tm_total_earned, 0) + $2
                                WHERE user_id = $1
                                """,
                                uid,
                                amt,
                            )
                            await conn.execute(
                                """
                                INSERT INTO tm_transactions (user_id, amount, tx_type, note)
                                VALUES ($1, $2, 'weekly_sprint', $3)
                                """,
                                uid,
                                amt,
                                f"Weekly Sprint {week_key} #{rank} ({cat.title()})",
                            )
                            await conn.execute(
                                """
                                UPDATE weekly_sprint_winners
                                SET payout_method = 'tm_balance',
                                    payout_status = 'paid',
                                    paid_at = NOW()
                                WHERE id = $1
                                """,
                                wid,
                            )
                    total_tm_paid += amt
                    method_txt = "TM Token Vault"
                    prize_txt = f"+{int(amt)} TM"
                else:
                    # USDT prize: try xRocket first if enabled, fallback to Vault USDT
                    paid_via_xr = False
                    ext_id = None
                    if auto_xr:
                        ok_xr, ext_id, err_xr = await _try_xrocket_sprint_payout(
                            db, sid, cat, rank, uid, amt
                        )
                        paid_via_xr = ok_xr
                        if not ok_xr and err_xr != "xrocket_disabled":
                            fallback_notes.append(f"#{rank} {cat} ({uid}): xRocket fallback ({err_xr})")

                    if paid_via_xr:
                        await db.pool.execute(
                            """
                            UPDATE weekly_sprint_winners
                            SET payout_method = 'xrocket',
                                payout_status = 'paid',
                                external_payout_id = $2,
                                paid_at = NOW()
                            WHERE id = $1 AND payout_status = 'pending'
                            """,
                            wid,
                            ext_id,
                        )
                        method_txt = "xRocket Wallet (Instant)"
                    else:
                        async with db.pool.acquire() as conn:
                            async with conn.transaction():
                                chk = await conn.fetchval(
                                    "SELECT payout_status FROM weekly_sprint_winners WHERE id = $1 FOR UPDATE",
                                    wid,
                                )
                                if chk != "pending":
                                    continue
                                await conn.execute(
                                    """
                                    UPDATE users
                                    SET balance = COALESCE(balance, 0) + $2,
                                        total_earned = COALESCE(total_earned, 0) + $2
                                    WHERE user_id = $1
                                    """,
                                    uid,
                                    amt,
                                )
                                await conn.execute(
                                    """
                                    UPDATE weekly_sprint_winners
                                    SET payout_method = 'vault_usdt',
                                        payout_status = 'paid',
                                        paid_at = NOW()
                                    WHERE id = $1
                                    """,
                                    wid,
                                )
                        method_txt = "Task Mine USDT Vault"

                    total_usdt_paid += amt
                    prize_txt = f"+${amt:.2f} USDT"

                # Celebratory DM to winner
                cat_label = "Top Referrers" if cat == "referrers" else "Top Miners"
                try:
                    await main_bot.send_message(
                        chat_id=uid,
                        text=(
                            f"🏆 <b>Weekly Sprint Winner — #{rank} ({cat_label})!</b>\n\n"
                            f"<blockquote>"
                            f"📅 <b>Week:</b> <code>{escape(week_key)}</code>\n"
                            f"🎁 <b>Prize Won:</b> <b>{escape(prize_txt)}</b>\n"
                            f"💳 <b>Credited To:</b> {escape(method_txt)}"
                            f"</blockquote>\n\n"
                            f"Congratulations! A brand-new Weekly Sprint has already started — climb the board again!"
                        ),
                        disable_web_page_preview=True,
                    )
                except Exception:
                    pass

                try:
                    await publish_user_event(uid, "balance_updated", {"reason": "weekly_sprint_prize"})
                except Exception:
                    pass

            await db.pool.execute(
                """
                UPDATE weekly_sprints
                SET status = 'completed',
                    total_usdt_paid = $2,
                    total_tm_paid = $3,
                    finalized_at = NOW()
                WHERE id = $1
                """,
                sid,
                total_usdt_paid,
                total_tm_paid,
            )
            settled_count += 1

            # Open next week immediately
            await ensure_active_sprint(db)

            # Admin summary report
            fb_block = (
                "\n⚠️ <b>Fallbacks:</b>\n" + "\n".join(f"• {escape(x)}" for x in fallback_notes[:6])
                if fallback_notes
                else ""
            )
            for admin_id in config.admin_ids:
                try:
                    await main_bot.send_message(
                        chat_id=admin_id,
                        text=(
                            f"🏆 <b>Weekly Sprint {escape(week_key)} Settled!</b>\n\n"
                            f"<blockquote>"
                            f"👥 <b>Referrer Winners:</b> <code>{len(top_refs)}</code>\n"
                            f"⛏️ <b>Miner Winners:</b> <code>{len(top_miners)}</code>\n"
                            f"💵 <b>Total USDT Paid:</b> <code>${total_usdt_paid:.2f} USDT</code>\n"
                            f"🪙 <b>Total TM Paid:</b> <code>{int(total_tm_paid):,} TM</code>"
                            f"{fb_block}"
                            f"</blockquote>"
                        ),
                        disable_web_page_preview=True,
                    )
                except Exception:
                    pass

        return settled_count
    finally:
        await db.release_lock(lock_key)


async def list_past_sprints(db: Database, limit: int = 6) -> list[dict[str, Any]]:
    assert db.pool is not None
    rows = await db.pool.fetch(
        """
        SELECT ws.*,
               (SELECT COUNT(*)::INT FROM weekly_sprint_winners w WHERE w.sprint_id = ws.id) AS winner_count
        FROM weekly_sprints ws
        WHERE ws.status = 'completed'
        ORDER BY ws.ends_at DESC
        LIMIT $1
        """,
        max(1, int(limit)),
    )
    return [dict(r) for r in rows]


async def run_weekly_sprint_loop(bot: Bot, db: Database) -> None:
    """Background loop waking every 10 minutes to ensure active sprint and settle completed weeks."""
    logger.info("Weekly Sprint Leaderboard scheduler started.")
    await asyncio.sleep(30)
    while True:
        try:
            await ensure_active_sprint(db)
            settled = await finalize_due_sprints(db, bot)
            if settled > 0:
                logger.info("Weekly Sprint scheduler settled %s sprint(s).", settled)
        except asyncio.CancelledError:
            logger.info("Weekly Sprint Leaderboard scheduler stopped.")
            raise
        except Exception as exc:
            logger.warning("Weekly Sprint scheduler error: %s", exc)
        await asyncio.sleep(600)
