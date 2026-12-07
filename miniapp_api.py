import asyncio
import base64
import hashlib
import hmac
import json
import logging
import time
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Any, Optional
from urllib.parse import parse_qsl

from aiogram import Bot
from aiogram.enums import ChatMemberStatus
from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, Response, WebSocket, WebSocketDisconnect
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from antifraud_service import (
    CONFLICT_IDENTITY_ERROR,
    DEVICE_COOKIE_MAX_AGE,
    DEVICE_COOKIE_NAME,
    check_and_lock_identity,
    check_task_antifraud_eligibility,
    evaluate_user_session,
    resolve_or_issue_device_id,
    verify_device_id,
)
from channels import close_task_channel_post, mask_display_name, parse_chat_id, resolve_channel_url
from config import config
from db import Database
from handlers_user import (
    BEP20_ADDRESS_RE,
    JOINED_STATUSES,
    get_unjoined_channels,
    send_admin_payout_ticket,
)
from payments_service import (
    calculate_payout_breakdown,
    get_payment_methods_config,
    normalize_payment_method,
    validate_destination,
)
import rate_limit_service as rls
from instagram_service import (
    resolve_ig_media_pk,
    verify_ig_bind,
    verify_ig_comment_task,
    verify_ig_follow_task,
)
from realtime import (
    GLOBAL_CHANNEL,
    get_realtime_redis,
    publish_global_event,
    publish_user_event,
    user_channel,
)
from rewards_service import (
    RewardClaimError,
    claim_referral_tier,
    claim_reward_quest,
    credit_task_commission,
    evaluate_adv_referral_qualification,
    get_leaderboard,
    get_rewards_overview,
    get_rewards_summary,
)
from verify_web import extract_client_ip, validate_telegram_init_data
from x_service import (
    XServiceError,
    check_x_task_eligibility,
    ensure_fresh_x_profile,
    serialize_x_account,
    start_x_connect,
    sync_x_account,
    verify_x_connect,
    verify_x_task_action,
)
from xrocket_service import (
    FAILED_STATUSES as XROCKET_FAILED_STATUSES,
    INVOICE_EXPIRED_STATUSES as XROCKET_INVOICE_EXPIRED_STATUSES,
    INVOICE_PAID_STATUSES as XROCKET_INVOICE_PAID_STATUSES,
    SUCCESS_STATUSES as XROCKET_SUCCESS_STATUSES,
    credit_paid_deposit_invoice,
    execute_xrocket_payout,
    get_xrocket_settings,
    mark_deposit_invoice_status,
    notify_user_xrocket_paid,
    notify_user_xrocket_refunded,
    should_auto_payout_xrocket,
    verify_xrocket_webhook_signature,
)
from promo_service import PromoRedeemError, redeem_promo_code
from tm_shop_service import (
    TMShopError,
    buy_reward_booster,
    buy_streak_freeze,
    get_tm_shop_state,
    open_mystery_crate,
    swap_tm_to_usdt,
)
from ads_service import (
    get_user_ads_status,
    log_interstitial_impression,
    process_adsgram_s2s_reward,
)
from tiktok_service import (
    TikTokServiceError,
    check_tiktok_task_eligibility,
    ensure_fresh_tiktok_profile,
    serialize_tiktok_account,
    start_tiktok_connect,
    sync_tiktok_account,
    verify_tiktok_connect,
    verify_tiktok_task_action,
)

logger = logging.getLogger(__name__)

JWT_TTL_SECONDS = 1800  # 30 minutes
WS_HEARTBEAT_SECONDS = 25


class BannedUserError(Exception):
    """Raised when a banned user accesses any Mini App endpoint."""


# ------------------------------------------------------------------
# Lightweight HS256 JWT (Zero External Dependencies)
# ------------------------------------------------------------------
def _jwt_secret() -> bytes:
    raw = f"{config.bot_token}:{config.webhook_secret}:taskmine_jwt"
    return hashlib.sha256(raw.encode("utf-8")).digest()


def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64url_decode(data: str) -> bytes:
    padding = "=" * (-len(data) % 4)
    return base64.urlsafe_b64decode(data + padding)


def create_jwt_token(user_id: int, ttl_seconds: int = JWT_TTL_SECONDS) -> str:
    now = int(time.time())
    header = {"alg": "HS256", "typ": "JWT"}
    payload = {"sub": user_id, "iat": now, "exp": now + ttl_seconds}
    header_b64 = _b64url_encode(json.dumps(header, separators=(",", ":")).encode("utf-8"))
    payload_b64 = _b64url_encode(json.dumps(payload, separators=(",", ":")).encode("utf-8"))
    signing_input = f"{header_b64}.{payload_b64}".encode("ascii")
    sig = hmac.new(_jwt_secret(), signing_input, hashlib.sha256).digest()
    return f"{header_b64}.{payload_b64}.{_b64url_encode(sig)}"


def verify_jwt_token(token: str) -> Optional[int]:
    """Verify HS256 JWT signature and expiration. Returns user_id or None."""
    try:
        parts = token.strip().split(".")
        if len(parts) != 3:
            return None
        header_b64, payload_b64, sig_b64 = parts
        signing_input = f"{header_b64}.{payload_b64}".encode("ascii")
        expected_sig = hmac.new(_jwt_secret(), signing_input, hashlib.sha256).digest()
        received_sig = _b64url_decode(sig_b64)
        if not hmac.compare_digest(expected_sig, received_sig):
            return None

        header = json.loads(_b64url_decode(header_b64))
        if header.get("alg") != "HS256":
            return None

        payload = json.loads(_b64url_decode(payload_b64))
        exp = int(payload.get("exp", 0))
        if exp <= int(time.time()):
            return None

        return int(payload["sub"])
    except Exception:
        return None


# ------------------------------------------------------------------
# Serialization Helpers
# ------------------------------------------------------------------
def _iso_utc(dt: Optional[datetime]) -> Optional[str]:
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).isoformat()


def _server_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _serialize_user(user: dict[str, Any]) -> dict[str, Any]:
    boost_exp = user.get("boost_expires_at")
    if boost_exp is not None and boost_exp.tzinfo is None:
        boost_exp = boost_exp.replace(tzinfo=timezone.utc)
    raw_boost_pct = int(user.get("boost_pct") or 0)
    boost_active = bool(
        boost_exp is not None
        and boost_exp > datetime.now(timezone.utc)
        and raw_boost_pct > 0
    )
    return {
        "user_id": int(user["user_id"]),
        "username": user.get("username"),
        "full_name": user.get("full_name") or "User",
        "balance": float(Decimal(user["balance"])),
        "total_earned": float(Decimal(user["total_earned"])),
        "tm_balance": float(Decimal(user.get("tm_balance") or 0)),
        "tm_total_earned": float(Decimal(user.get("tm_total_earned") or 0)),
        "streak_days": int(user.get("streak_days") or 0),
        "best_streak": int(user.get("best_streak") or 0),
        "streak_freezes": int(user.get("streak_freezes") or 0),
        "boost_pct": raw_boost_pct if boost_active else 0,
        "boost_expires_at": _iso_utc(boost_exp) if boost_active else None,
        "boost_active": boost_active,
        "wallet_bep20": user.get("wallet_bep20"),
        "binance_uid": user.get("binance_uid"),
        "tasks_completed_count": int(user.get("tasks_completed_count", 0)),
        "warnings_count": int(user.get("warnings_count", 0)),
        "force_join_passed": bool(user.get("force_join_passed", False)),
        "terms_accepted": bool(user.get("terms_accepted", False)),
        "notification_prefs": {
            "commission": bool(user.get("notify_commission", True)),
            "tasks": bool(user.get("notify_tasks", True)),
            "streak": bool(user.get("notify_streak", True)),
        },
        "ip_verified": bool(user.get("ip_verified", False)),
        "ip_is_duplicate": bool(user.get("ip_is_duplicate", False)),
        "trust_status": str(user.get("trust_status") or "organic").strip().lower(),
        "is_banned": bool(user.get("is_banned", False)),
        "created_at": _iso_utc(user.get("created_at")),
    }


def _serialize_channel(ch: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": int(ch["id"]),
        "chat_id": ch["chat_id"],
        "title": ch["title"],
        "invite_link": ch["invite_link"],
    }


def _serialize_available_task(
    t: dict[str, Any],
    eligibility: Optional[dict[str, Any]] = None,
    default_countdown: int = 30,
    timer_state: Optional[dict[str, Any]] = None,
) -> dict[str, Any]:
    cd_sec = int(t["countdown_seconds"]) if t.get("countdown_seconds") is not None else int(default_countdown)
    ts = timer_state or {}
    return {
        "id": int(t["id"]),
        "chat_id": t["chat_id"],
        "title": t["title"],
        "invite_link": t["invite_link"],
        "reward": float(Decimal(t["reward"])),
        "stay_hours": int(t["stay_hours"]),
        "max_users": int(t["max_users"]),
        "current_users": int(t["current_users"]),
        "is_active": bool(t["is_active"]),
        "platform": (t.get("platform") or "telegram").lower(),
        "task_type": (t.get("task_type") or "tg_join").lower(),
        "target_x_handle": t.get("target_x_handle"),
        "target_tweet_id": t.get("target_tweet_id"),
        "target_tt_handle": t.get("target_tt_handle"),
        "target_tt_sec_uid": t.get("target_tt_sec_uid"),
        "target_tt_video_id": t.get("target_tt_video_id"),
        "min_followers": int(t.get("min_followers") or 0),
        "min_account_age_days": int(t.get("min_account_age_days") or 0),
        "min_likes": int(t.get("min_likes") or 0),
        "min_videos": int(t.get("min_videos") or 0),
        "instruction_text": t.get("instruction_text"),
        "instruction_image_url": t.get("instruction_image_url"),
        "requires_screenshot": bool(t.get("requires_screenshot", False)),
        "countdown_seconds": cd_sec,
        "ig_required_keyword": t.get("ig_required_keyword"),
        "started": bool(ts.get("started", False)),
        "start_remaining_seconds": int(ts.get("start_remaining_seconds", cd_sec)),
        "fail_cooldown_seconds": int(ts.get("fail_cooldown_seconds", 0)),
        "eligibility": eligibility if eligibility is not None else {"eligible": True, "reasons": []},
    }


def _serialize_monitored_task(item: dict[str, Any]) -> dict[str, Any]:
    return {
        "user_task_id": int(item["user_task_id"]),
        "task_id": int(item["task_id"]),
        "title": item["title"],
        "invite_link": item.get("invite_link"),
        "reward_paid": float(Decimal(item["reward_paid"])),
        "stay_hours": int(item["stay_hours"]),
        "platform": (item.get("platform") or "telegram").lower(),
        "task_type": (item.get("task_type") or "tg_join").lower(),
        "status": item.get("status", "monitoring"),
        "joined_at": _iso_utc(item.get("joined_at")),
        "expires_at": _iso_utc(item.get("expires_at")),
    }


def _serialize_withdrawal(w: dict[str, Any]) -> dict[str, Any]:
    gross = Decimal(w["gross_amount"] if w.get("gross_amount") is not None else w["amount"])
    fee = Decimal(w.get("fee_amount") or 0)
    net = Decimal(w["net_amount"]) if w.get("net_amount") is not None else (gross - fee)
    dest = w.get("wallet_bep20") or ""
    return {
        "id": int(w["id"]),
        "payment_method": (w.get("payment_method") or "bep20").lower(),
        "provider": (w.get("provider") or "manual").lower(),
        "external_payout_id": w.get("external_payout_id"),
        "client_payout_id": w.get("client_payout_id"),
        "provider_status": w.get("provider_status"),
        "amount": float(gross),
        "gross_amount": float(gross),
        "fee_amount": float(fee),
        "net_amount": float(net),
        "reject_reason": w.get("reject_reason"),
        "wallet_address": dest,
        "wallet_bep20": dest,
        "status": w["status"],
        "tx_hash": w.get("tx_hash") or w.get("external_payout_id"),
        "created_at": _iso_utc(w.get("created_at")),
        "processed_at": _iso_utc(w.get("processed_at")),
        "paid_at": _iso_utc(w.get("paid_at")),
    }


def _parse_start_param(raw_param: Optional[str]) -> tuple[Optional[int], Optional[int]]:
    """Parse `ref_<id>` or `task_<id>` into (referrer_id, deep_link_task_id)."""
    if not raw_param:
        return None, None
    cleaned = raw_param.strip()
    if cleaned.startswith("ref_"):
        val = cleaned[4:].strip()
        if val.isdigit():
            return int(val), None
    elif cleaned.startswith("task_"):
        val = cleaned[5:].strip()
        if val.isdigit():
            return None, int(val)
    return None, None


# ------------------------------------------------------------------
# Request Models
# ------------------------------------------------------------------
class AuthRequest(BaseModel):
    initData: str
    startParam: Optional[str] = None


class WalletRequest(BaseModel):
    method: Optional[str] = "bep20"
    address: Optional[str] = None
    wallet_bep20: Optional[str] = None


class WithdrawRequest(BaseModel):
    amount: float | str
    method: Optional[str] = "bep20"


class PreferencesRequest(BaseModel):
    haptics: Optional[bool] = None
    animations: Optional[bool] = None
    toasts: Optional[bool] = None


class XConnectStartRequest(BaseModel):
    username: str


class TikTokConnectStartRequest(BaseModel):
    username: str


class TMSwapRequest(BaseModel):
    tm_amount: int | float | str


class PromoRedeemRequest(BaseModel):
    code: str


# ------------------------------------------------------------------
# Router Factory
# ------------------------------------------------------------------
def create_miniapp_router(
    bot: Bot, db: Database, order_bot: Optional[Bot] = None
) -> APIRouter:
    root_router = APIRouter()
    api_router = APIRouter(prefix="/api/app", tags=["miniapp"])
    _bot_username_cache: dict[str, str] = {}

    async def _get_bot_username() -> str:
        cached = _bot_username_cache.get("username")
        if cached:
            return cached
        try:
            me = await bot.get_me()
            if me.username:
                _bot_username_cache["username"] = me.username
                return me.username
        except Exception:
            pass
        return ""

    async def _build_public_settings() -> dict[str, Any]:
        settings = await db.get_all_settings()
        task_ch_url = await resolve_channel_url(bot, settings.get("task_channel", ""))
        payout_ch_url = await resolve_channel_url(bot, settings.get("payout_channel_id", ""))
        bot_username = await _get_bot_username()
        try:
            x_sync_days = max(1, int(settings.get("x_sync_interval_days", "7")))
        except (TypeError, ValueError):
            x_sync_days = 7
        try:
            tt_sync_days = max(1, int(settings.get("tt_sync_interval_days", "7")))
        except (TypeError, ValueError):
            tt_sync_days = 7
        pm_cfg = get_payment_methods_config(settings)
        xr_cfg = pm_cfg["xrocket"]
        x_enabled = settings.get("x_tasks_enabled", "true").lower() == "true"
        tt_enabled = settings.get("tt_tasks_enabled", "true").lower() == "true"

        def _clean_link(key: str, fallback: str = "") -> str:
            val = (settings.get(key) or "").strip()
            return val if val else (fallback or "")

        official_ch = _clean_link("link_official_channel")
        task_link = _clean_link("link_task_channel", task_ch_url or "")
        payouts_link = _clean_link("link_payouts_channel", payout_ch_url or "")

        community_links = {
            "official_channel": official_ch,
            "task_channel": task_link,
            "payouts_channel": payouts_link,
            "community_group": _clean_link("link_community_group"),
            "support": _clean_link("link_support"),
            "youtube": _clean_link("link_youtube"),
            "twitter": _clean_link("link_twitter"),
            "tiktok": _clean_link("link_tiktok"),
            "instagram": _clean_link("link_instagram"),
        }
        social_providers_config = {
            "x_enabled": x_enabled,
            "tiktok_enabled": tt_enabled,
        }

        return {
            "ref_reward": float(Decimal(settings.get("ref_reward", "0.05"))),
            "ref_condition": settings.get("ref_condition", "BOTH").upper(),
            "min_withdraw": float(Decimal(settings.get("min_withdraw", "1.00"))),
            "max_warnings_ban": int(settings.get("max_warnings_ban", "3")),
            "ip_verify_enabled": settings.get("ip_verify_enabled", "true").lower() == "true",
            "x_tasks_enabled": x_enabled,
            "x_sync_interval_days": x_sync_days,
            "tt_tasks_enabled": tt_enabled,
            "tt_sync_interval_days": tt_sync_days,
            "official_channel_url": official_ch,
            "task_channel_url": task_link,
            "payout_channel_url": payouts_link,
            "community_links": community_links,
            "social_providers_config": social_providers_config,
            "bot_username": bot_username,
            "payment_methods": pm_cfg,
            "xrocket_enabled": bool(xr_cfg["enabled"]),
            "xrocket_min_withdraw": float(xr_cfg["min_withdraw"]),
            "xrocket_fee_pct": float(xr_cfg.get("fee_pct", xr_cfg["fee_value"])),
            "xrocket_fee_fixed": float(xr_cfg.get("fee_fixed", 0.0)),
            "xrocket_payout_mode": str(xr_cfg.get("payout_mode") or "auto_guarded"),
            "tm_shop_enabled": settings.get("tm_shop_enabled", "true").lower() == "true",
            "miniapp_force_join_enabled": settings.get("miniapp_force_join_enabled", "true").lower() == "true",
            "instagram_enabled": settings.get("instagram_enabled", "false").lower() == "true",
            "task_submit_countdown_seconds": int(settings.get("task_submit_countdown_seconds", "30") or 30),
            "task_fail_cooldown_seconds": int(settings.get("task_fail_cooldown_seconds", "120") or 120),
            "social_bind_ttl_seconds": int(settings.get("social_bind_ttl_seconds", "900") or 900),
            "social_bind_verify_cooldown_seconds": int(settings.get("social_bind_verify_cooldown_seconds", "60") or 60),
        }

    async def _check_user_official_channels(bot_instance: Bot, user_id: int) -> dict[str, Any]:
        fj_enabled = (await db.get_setting("miniapp_force_join_enabled", "true")).lower() == "true"
        if not fj_enabled:
            return {
                "enabled": False,
                "required": False,
                "passed": True,
                "channels": [],
                "missing": [],
            }

        active_channels = await db.get_active_force_channels()
        if not active_channels:
            return {
                "enabled": True,
                "required": False,
                "passed": True,
                "channels": [],
                "missing": [],
            }

        results: list[dict[str, Any]] = []
        missing_list: list[dict[str, Any]] = []
        for ch in active_channels:
            raw_chat_id = str(ch.get("chat_id") or "").strip()
            invite_link = str(ch.get("invite_link") or "").strip()
            username = raw_chat_id.lstrip("@") if raw_chat_id.startswith("@") else ""
            if not username and "t.me/" in invite_link and "+" not in invite_link and "joinchat" not in invite_link:
                tail = invite_link.split("t.me/", 1)[1].split("?", 1)[0].strip("/")
                if tail and not tail.startswith("+"):
                    username = tail.lstrip("@")
            join_url = invite_link or (f"https://t.me/{username}" if username else "")

            joined = False
            try:
                member = await bot_instance.get_chat_member(chat_id=raw_chat_id, user_id=user_id)
                status_val = getattr(member.status, "value", str(member.status))
                joined = status_val in ("member", "administrator", "creator")
            except Exception as exc:
                logger.warning(
                    "Official channel membership check failed for user %s in %s: %s",
                    user_id,
                    raw_chat_id,
                    exc,
                )
                joined = False

            entry = {
                "id": int(ch["id"]),
                "chat_id": raw_chat_id,
                "title": ch.get("title") or raw_chat_id,
                "username": f"@{username}" if username else "",
                "url": join_url,
                "invite_link": join_url,
                "joined": joined,
            }
            results.append(entry)
            if not joined:
                missing_list.append(entry)

        return {
            "enabled": True,
            "required": True,
            "passed": len(missing_list) == 0,
            "channels": results,
            "missing": missing_list,
        }

    async def _check_force_join(user_id: int) -> dict[str, Any]:
        return await _check_user_official_channels(bot, user_id)

    async def get_current_user(
        authorization: Optional[str] = Header(default=None),
    ) -> dict[str, Any]:
        if not authorization or not authorization.lower().startswith("bearer "):
            raise HTTPException(status_code=401, detail="Missing Authorization Bearer token")
        token = authorization[7:].strip()
        user_id = verify_jwt_token(token)
        if user_id is None:
            raise HTTPException(status_code=401, detail="Invalid or expired token")

        user = await db.get_user(user_id)
        if not user:
            raise HTTPException(status_code=401, detail="User not found")
        if user["is_banned"]:
            raise BannedUserError()
        return user

    def _set_device_cookie(response: Response, request: Request, device_id: str) -> None:
        forwarded_proto = (request.headers.get("x-forwarded-proto") or "").split(",")[0].strip().lower()
        is_https = (request.url.scheme == "https") or (forwarded_proto == "https")
        response.set_cookie(
            key=DEVICE_COOKIE_NAME,
            value=device_id,
            max_age=DEVICE_COOKIE_MAX_AGE,
            httponly=True,
            samesite="lax",
            secure=is_https,
            path="/",
        )

    def _resolve_request_device_id(request: Request, user: dict[str, Any]) -> Optional[str]:
        valid_cookie = verify_device_id(request.cookies.get(DEVICE_COOKIE_NAME))
        if valid_cookie:
            return valid_cookie
        valid_header = verify_device_id(request.headers.get("x-device-id"))
        if valid_header:
            return valid_header
        primary = user.get("primary_device_id")
        return str(primary).strip() if primary else None

    # --------------------------------------------------------------
    # POST /api/app/auth
    # --------------------------------------------------------------
    @api_router.post("/auth")
    async def api_auth(body: AuthRequest, request: Request, response: Response) -> dict[str, Any]:
        validated = validate_telegram_init_data(body.initData.strip(), config.bot_token)
        user_id: int = validated["user_id"]
        tg_u: dict[str, Any] = validated["user"]

        # Resolve startParam from request body or fallback to initData's start_param
        effective_start_param = body.startParam
        if not effective_start_param:
            pairs = dict(parse_qsl(body.initData.strip(), keep_blank_values=True))
            effective_start_param = pairs.get("start_param") or None

        referrer_id, deep_link_task_id = _parse_start_param(effective_start_param)

        full_name = (
            " ".join(
                p for p in [tg_u.get("first_name", ""), tg_u.get("last_name", "")] if p
            ).strip()
            or "User"
        )
        user, _ = await db.register_or_update_user(
            user_id=user_id,
            username=tg_u.get("username"),
            full_name=full_name,
            referrer_id=referrer_id,
        )

        if user["is_banned"]:
            raise BannedUserError()

        client_ip = extract_client_ip(request)
        cookie_did = request.cookies.get(DEVICE_COOKIE_NAME)
        header_did = request.headers.get("x-device-id")
        hardware_hash = request.headers.get("x-hardware-hash")
        user_agent = request.headers.get("user-agent")

        # Multi-Layer Anti-Fraud: resolve/issue persistent signed device_id & evaluate session
        device_id, _needs_cookie = await resolve_or_issue_device_id(db, cookie_did, header_did)
        _set_device_cookie(response, request, device_id)
        try:
            await evaluate_user_session(
                db=db,
                user_id=user_id,
                device_id=device_id,
                hardware_hash=hardware_hash,
                ip_address=client_ip,
                user_agent=user_agent,
            )
            user = await db.get_user(user_id) or user
        except Exception as exc:
            logger.debug("evaluate_user_session failed on auth for %s: %s", user_id, exc)

        # Automatic IP verification (duplicate IP blocks referral credit ONLY, never tasks)
        ip_verify_enabled = (await db.get_setting("ip_verify_enabled", "true")).lower() == "true"
        if ip_verify_enabled and not user.get("ip_verified"):
            is_duplicate = await db.is_ip_duplicate_for_user(user_id, client_ip)
            await db.mark_ip_verified(user_id, client_ip, is_duplicate)
            if is_duplicate:
                logger.info(
                    "Mini App auth: user %s verified with duplicate IP %s (referral blocked).",
                    user_id,
                    client_ip,
                )
            else:
                logger.info(
                    "Mini App auth: user %s verified with unique IP %s.",
                    user_id,
                    client_ip,
                )
            user = await db.get_user(user_id) or user

        # Live force-join status check
        force_join_status = await _check_user_official_channels(bot, user_id)
        if force_join_status["passed"]:
            if not user.get("force_join_passed"):
                await db.set_force_join_passed(user_id, True)
            await db.try_credit_referral(user_id, bot)
            await evaluate_adv_referral_qualification(db, user_id, bot)
            user = await db.get_user(user_id) or user
        elif user.get("force_join_passed"):
            await db.set_force_join_passed(user_id, False)
            user["force_join_passed"] = False

        token = create_jwt_token(user_id)
        public_settings = await _build_public_settings()

        return {
            "token": token,
            "device_id": device_id,
            "user": _serialize_user(user),
            "settings": public_settings,
            "force_join_status": force_join_status,
            "terms_accepted": bool(user.get("terms_accepted", False)),
            "deep_link_task_id": deep_link_task_id,
        }

    # --------------------------------------------------------------
    # POST /api/app/verify-device (4-Layer Device & Network Security Check)
    # --------------------------------------------------------------
    @api_router.post("/verify-device")
    async def verify_device_4layer(request: Request, response: Response) -> dict[str, Any]:
        try:
            body = await request.json()
        except Exception:
            body = {}

        init_data = str(body.get("initData") or body.get("init_data") or "").strip()
        validated = validate_telegram_init_data(init_data, config.bot_token)
        user_id: int = int(validated["user_id"])
        tg_u = validated["user"]

        user = await db.get_user(user_id)
        if not user:
            full_name = (
                " ".join(p for p in [tg_u.get("first_name", ""), tg_u.get("last_name", "")] if p)
                or "User"
            )
            user, _ = await db.register_or_update_user(
                user_id=user_id,
                username=tg_u.get("username"),
                full_name=full_name,
            )

        if user.get("is_banned"):
            raise BannedUserError()

        client_ip = extract_client_ip(request)
        cookie_did = request.cookies.get(DEVICE_COOKIE_NAME)
        header_did = request.headers.get("x-device-id") or body.get("device_id")
        hardware_hash = request.headers.get("x-hardware-hash") or body.get("hardware_hash")
        user_agent = request.headers.get("user-agent")

        # Layer 1: Resolve/issue signed persistent tm_did across 4 stores
        device_id, _needs_cookie = await resolve_or_issue_device_id(db, cookie_did, header_did)
        _set_device_cookie(response, request, device_id)

        # Layers 1, 2, 3: Device Cluster, Hardware & Same-Phone Self-Referral, Network/VPN
        eval_res = await evaluate_user_session(
            db=db,
            user_id=user_id,
            device_id=device_id,
            hardware_hash=hardware_hash,
            ip_address=client_ip,
            user_agent=user_agent,
        )

        trust_status = str(eval_res.get("trust_status") or "organic").lower()
        is_duplicate = trust_status == "duplicate"
        layers = eval_res.get("layers") or {
            "device": not is_duplicate,
            "hardware": not is_duplicate,
            "network": not is_duplicate,
            "referral": not is_duplicate,
        }
        reason_label = str(
            eval_res.get("reason_label")
            or ("Verified Organic Device" if not is_duplicate else "Duplicate Device Detected")
        )

        # Mark device verification completed (syncs legacy ip_verified / ip_is_duplicate flags)
        await db.mark_ip_verified(user_id, client_ip, is_duplicate)

        # Layer 4: Idempotent Referral Qualification (only for organic / whitelisted accounts)
        if not is_duplicate:
            lock_key = f"lock:verify_device:{user_id}"
            acquired = await db.acquire_lock(lock_key, ttl=10)
            if acquired:
                try:
                    force_join_status = await _check_user_official_channels(bot, user_id)
                    if force_join_status["passed"]:
                        if not user.get("force_join_passed"):
                            await db.set_force_join_passed(user_id, True)
                        await db.try_credit_referral(user_id, bot)
                        await evaluate_adv_referral_qualification(db, user_id, bot)
                except Exception as exc:
                    logger.debug("verify-device referral qualification error for %s: %s", user_id, exc)
                finally:
                    await db.release_lock(lock_key)

        return {
            "ok": True,
            "verified": not is_duplicate,
            "trust_status": "organic" if not is_duplicate else "duplicate",
            "device_id": device_id,
            "reason": reason_label,
            "layers": layers,
        }

    # --------------------------------------------------------------
    # GET /api/app/bootstrap
    # --------------------------------------------------------------
    @api_router.get("/bootstrap")
    async def api_bootstrap(
        request: Request,
        response: Response,
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict[str, Any]:
        user_id = int(user["user_id"])

        client_ip = extract_client_ip(request)
        cookie_did = request.cookies.get(DEVICE_COOKIE_NAME)
        header_did = request.headers.get("x-device-id")
        hardware_hash = request.headers.get("x-hardware-hash")
        user_agent = request.headers.get("user-agent")

        device_id, _needs_cookie = await resolve_or_issue_device_id(db, cookie_did, header_did)
        _set_device_cookie(response, request, device_id)
        try:
            await evaluate_user_session(
                db=db,
                user_id=user_id,
                device_id=device_id,
                hardware_hash=hardware_hash,
                ip_address=client_ip,
                user_agent=user_agent,
            )
            user = await db.get_user(user_id) or user
        except Exception as exc:
            logger.debug("evaluate_user_session failed on bootstrap for %s: %s", user_id, exc)

        async def _safe_get_x_account() -> Optional[dict[str, Any]]:
            try:
                return await db.get_user_x_account(user_id)
            except Exception as exc:
                logger.warning("Could not fetch user_x_accounts for %s: %s", user_id, exc)
                return None

        async def _safe_get_tiktok_account() -> Optional[dict[str, Any]]:
            try:
                return await db.get_user_tiktok_account(user_id)
            except Exception as exc:
                logger.warning("Could not fetch user_tiktok_accounts for %s: %s", user_id, exc)
                return None

        async def _safe_get_rewards_summary() -> dict[str, Any]:
            try:
                return await get_rewards_summary(db, user_id)
            except Exception as exc:
                logger.warning("Could not fetch rewards_summary for %s: %s", user_id, exc)
                return {
                    "unclaimed_count": 0,
                    "active_commission_percent": 0.0,
                    "qualified_ref_count": 0,
                    "adv_ref_enabled": True,
                    "simple_ref_enabled": True,
                }

        async def _safe_get_ads_status() -> dict[str, Any]:
            try:
                return await get_user_ads_status(db, user_id)
            except Exception as exc:
                logger.warning("Could not fetch ads_status for %s: %s", user_id, exc)
                return {
                    "enabled": False,
                    "rewarded": {
                        "enabled": False,
                        "block_id": "",
                        "payout": 0.0005,
                        "daily_limit": 15,
                        "used_today": 0,
                        "remaining_today": 0,
                        "cooldown_sec": 60,
                        "cooldown_remaining_sec": 0,
                        "can_watch": False,
                    },
                    "task": {
                        "enabled": False,
                        "block_id": "",
                        "payout": 0.001,
                        "daily_limit": 20,
                        "used_today": 0,
                        "remaining_today": 0,
                        "can_complete": False,
                    },
                    "interstitial": {
                        "enabled": False,
                        "block_id": "",
                        "cooldown_sec": 600,
                        "cooldown_remaining_sec": 0,
                        "every_n_tasks": 3,
                        "can_show": False,
                    },
                }

        async def _safe_get_streak_status() -> dict[str, Any]:
            try:
                from streak_service import get_user_streak_status

                return await get_user_streak_status(db, user_id)
            except Exception as exc:
                logger.warning("Could not fetch streak_status for %s: %s", user_id, exc)
                return {
                    "enabled": False,
                    "tm_balance": float(Decimal(user.get("tm_balance") or 0)),
                    "tm_total_earned": float(Decimal(user.get("tm_total_earned") or 0)),
                    "streak_days": int(user.get("streak_days") or 0),
                    "best_streak": int(user.get("best_streak") or 0),
                    "checked_in_today": False,
                    "today_reward_tm": 10,
                    "schedule": [],
                    "requirement": {"type": "none", "required": 0, "current": 0, "met": True, "description": ""},
                    "can_checkin": False,
                }

        (
            ref_stats,
            recent_refs,
            public_settings,
            force_join,
            recent_payouts,
            x_account_row,
            tiktok_account_row,
            rewards_summary,
            ads_status,
            streak_status,
            _touch_ok,
        ) = await asyncio.gather(
            db.get_referral_stats(user_id),
            db.get_recent_referrals(user_id, limit=20),
            _build_public_settings(),
            _check_force_join(user_id),
            db.get_recent_approved_payouts(limit=10),
            _safe_get_x_account(),
            _safe_get_tiktok_account(),
            _safe_get_rewards_summary(),
            _safe_get_ads_status(),
            _safe_get_streak_status(),
            db.touch_user_active(user_id),
        )

        bot_username = public_settings.get("bot_username", "")
        ref_link = f"https://t.me/{bot_username}?start=ref_{user_id}" if bot_username else ""

        formatted_refs = []
        for r in recent_refs:
            if r.get("referral_credited"):
                status = "Credited"
            elif r.get("ip_is_duplicate") or str(r.get("trust_status") or "").lower() == "duplicate":
                status = "Duplicate Device"
            else:
                status = "Pending"
            formatted_refs.append(
                {
                    "masked_name": mask_display_name(r.get("full_name"), r.get("username")),
                    "status": status,
                    "created_at": _iso_utc(r.get("created_at")),
                }
            )

        formatted_payouts = [
            {
                "id": int(p["id"]),
                "masked_user": mask_display_name(p.get("full_name"), p.get("username")),
                "amount": float(Decimal(p["amount"])),
                "tx_hash": p.get("tx_hash"),
                "created_at": _iso_utc(p.get("created_at")),
            }
            for p in recent_payouts
        ]

        x_account = serialize_x_account(
            x_account_row,
            sync_interval_days=int(public_settings.get("x_sync_interval_days", 7)),
        )
        tiktok_account = serialize_tiktok_account(
            tiktok_account_row,
            sync_interval_days=int(public_settings.get("tt_sync_interval_days", 7)),
        )

        notification_prefs = {
            "commission": bool(user.get("notify_commission", True)),
            "tasks": bool(user.get("notify_tasks", True)),
            "streak": bool(user.get("notify_streak", True)),
        }

        try:
            max_w_val = max(1, int(await db.get_setting("antileave_max_warnings", "5")))
        except Exception:
            max_w_val = 5
        try:
            assert db.pool is not None
            active_hold_count = int(
                (
                    await db.pool.fetchval(
                        """
                        SELECT COUNT(*)::INT FROM task_retention_watches
                        WHERE user_id = $1 AND status = 'watching' AND expires_at > NOW()
                        """,
                        user_id,
                    )
                )
                or 0
            )
        except Exception:
            active_hold_count = 0

        warn_cnt = int(user.get("warning_count") or user.get("warnings_count") or 0)

        try:
            ig_account_row = await db.get_user_instagram_account(user_id)
        except Exception:
            ig_account_row = None

        instagram_account = (
            {
                "ig_user_id": str(ig_account_row["ig_user_id"]),
                "username": ig_account_row["username"],
                "full_name": ig_account_row.get("full_name"),
                "follower_count": int(ig_account_row.get("follower_count") or 0),
                "following_count": int(ig_account_row.get("following_count") or 0),
                "media_count": int(ig_account_row.get("media_count") or 0),
                "is_private": bool(ig_account_row.get("is_private", False)),
                "is_verified": bool(ig_account_row.get("is_verified", False)),
                "profile_pic_url": ig_account_row.get("profile_pic_url"),
                "verified_at": _iso_utc(ig_account_row.get("verified_at")),
                "last_synced_at": _iso_utc(ig_account_row.get("last_synced_at")),
            }
            if ig_account_row
            else None
        )

        bind_sessions: dict[str, Any] = {}
        for prov in ("x", "tiktok", "instagram"):
            s = await rls.get_bind_session(db, prov, user_id)
            cd = await rls.get_bind_verify_cooldown(db, prov, user_id)
            bind_sessions[prov] = {
                **(s or {}),
                "active": bool(s and s.get("code")),
                "verify_cooldown_seconds": cd,
            }

        return {
            "device_id": device_id,
            "user": _serialize_user(user),
            "balance": float(Decimal(user["balance"])),
            "tm_balance": float(Decimal(user.get("tm_balance") or 0)),
            "streak": streak_status,
            "notification_prefs": notification_prefs,
            "warnings": warn_cnt,
            "warning_count": warn_cnt,
            "max_warnings": max_w_val,
            "active_hold_count": active_hold_count,
            "community_links": public_settings.get("community_links", {}),
            "official_channel_url": public_settings.get("official_channel_url", ""),
            "social_providers_config": public_settings.get("social_providers_config", {}),
            "instagram_account": instagram_account,
            "bind_sessions": bind_sessions,
            "wallet_bep20": user.get("wallet_bep20"),
            "binance_uid": user.get("binance_uid"),
            "payment_methods": public_settings.get("payment_methods"),
            "x_account": x_account,
            "tiktok_account": tiktok_account,
            "tt_tasks_enabled": bool(public_settings.get("tt_tasks_enabled", True)),
            "referrals": {
                "total_referrals": ref_stats["total_referrals"],
                "credited_referrals": ref_stats["credited_referrals"],
                "ref_link": ref_link,
                "recent": formatted_refs,
            },
            "rewards_summary": rewards_summary,
            "ads_status": ads_status,
            "settings": public_settings,
            "force_join": force_join,
            "terms_accepted": bool(user.get("terms_accepted", False)),
            "recent_payouts": formatted_payouts,
            "server_now": _server_now_iso(),
        }

    # --------------------------------------------------------------
    # POST /api/app/force-join/verify
    # --------------------------------------------------------------
    @api_router.post("/force-join/verify")
    async def api_force_join_verify(
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict[str, Any]:
        user_id = int(user["user_id"])
        status = await _check_user_official_channels(bot, user_id)
        if status["passed"]:
            await db.set_force_join_passed(user_id, True)
            await db.try_credit_referral(user_id, bot)
            await evaluate_adv_referral_qualification(db, user_id, bot)
            return {
                "ok": True,
                "passed": True,
                "missing_count": 0,
                "channels": status["channels"],
                "missing": [],
            }

        await db.set_force_join_passed(user_id, False)
        return {
            "ok": True,
            "passed": False,
            "missing_count": len(status["missing"]),
            "channels": status["channels"],
            "missing": status["missing"],
        }

    # --------------------------------------------------------------
    # POST /api/app/terms/accept
    # --------------------------------------------------------------
    @api_router.post("/terms/accept")
    async def api_terms_accept(
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict[str, Any]:
        user_id = int(user["user_id"])
        await db.mark_user_terms_accepted(user_id)
        return {"ok": True, "terms_accepted": True}

    # --------------------------------------------------------------
    # GET /api/app/tasks
    # --------------------------------------------------------------
    @api_router.get("/tasks")
    async def api_get_tasks(
        request: Request,
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict[str, Any]:
        user_id = int(user["user_id"])
        device_id = _resolve_request_device_id(request, user)
        x_enabled = (await db.get_setting("x_tasks_enabled", "true")).lower() == "true"
        tt_enabled = (await db.get_setting("tt_tasks_enabled", "true")).lower() == "true"

        async def _safe_get_x_account() -> Optional[dict[str, Any]]:
            try:
                return await db.get_user_x_account(user_id)
            except Exception:
                return None

        async def _safe_get_tt_account() -> Optional[dict[str, Any]]:
            try:
                return await db.get_user_tiktok_account(user_id)
            except Exception:
                return None

        available, monitoring, history, x_account, tt_account = await asyncio.gather(
            db.get_available_tasks_for_user(
                user_id,
                include_x=x_enabled,
                include_tiktok=tt_enabled,
                device_id=device_id,
            ),
            db.get_active_monitored_tasks(user_id),
            db.get_user_task_history(user_id, limit=50),
            _safe_get_x_account(),
            _safe_get_tt_account(),
        )

        default_countdown = int(await db.get_setting("task_submit_countdown_seconds", "30") or 30)

        async def _safe_get_ig_account() -> Optional[dict[str, Any]]:
            try:
                return await db.get_user_instagram_account(user_id)
            except Exception:
                return None

        ig_account = await _safe_get_ig_account()

        def _compute_elig(t: dict[str, Any]) -> dict[str, Any]:
            plat = (t.get("platform") or "telegram").lower()
            if plat == "twitter":
                return check_x_task_eligibility(x_account, t)
            if plat == "tiktok":
                return check_tiktok_task_eligibility(tt_account, t)
            if plat == "instagram":
                if not ig_account:
                    return {"eligible": False, "reasons": ["Connect your Instagram account first."]}
                return {"eligible": True, "reasons": []}
            return {"eligible": True, "reasons": []}

        async def _timer_for(t: dict[str, Any]) -> dict[str, Any]:
            tid = int(t["id"])
            req_sec = int(t["countdown_seconds"]) if t.get("countdown_seconds") is not None else default_countdown
            start_info, fail_cd = await asyncio.gather(
                rls.check_task_start_ready(db, user_id, tid, req_sec),
                rls.get_task_fail_cooldown(db, user_id, tid),
            )
            return {
                "started": bool(start_info.get("started", False)),
                "start_remaining_seconds": int(start_info.get("remaining_seconds", req_sec)),
                "fail_cooldown_seconds": int(fail_cd or 0),
            }

        timer_states = await asyncio.gather(*[_timer_for(t) for t in available]) if available else []

        return {
            "available": [
                _serialize_available_task(
                    t,
                    eligibility=_compute_elig(t),
                    default_countdown=default_countdown,
                    timer_state=ts,
                )
                for t, ts in zip(available, timer_states)
            ],
            "monitoring": [_serialize_monitored_task(m) for m in monitoring],
            "history": [_serialize_monitored_task(h) for h in history],
            "server_now": _server_now_iso(),
        }

    # --------------------------------------------------------------
    # POST /api/app/tasks/{task_id}/start
    # --------------------------------------------------------------
    @api_router.post("/tasks/{task_id}/start")
    async def api_start_task(
        task_id: int,
        user: dict[str, Any] = Depends(get_current_user),
    ) -> JSONResponse:
        user_id = int(user["user_id"])
        task = await db.get_task_by_id(task_id)
        if not task or not task["is_active"]:
            return JSONResponse(
                status_code=400,
                content={"ok": False, "message": "This task is no longer active."},
            )
        if task["max_users"] > 0 and task["current_users"] >= task["max_users"]:
            return JSONResponse(
                status_code=400,
                content={"ok": False, "message": "This task has reached its maximum participants."},
            )

        platform = (task.get("platform") or "telegram").lower()
        if platform == "twitter":
            if not await db.get_user_x_account(user_id):
                return JSONResponse(status_code=400, content={"ok": False, "message": "Connect your X (Twitter) account first."})
        elif platform == "tiktok":
            if not await db.get_user_tiktok_account(user_id):
                return JSONResponse(status_code=400, content={"ok": False, "message": "Connect your TikTok account first."})
        elif platform == "instagram":
            if not await db.get_user_instagram_account(user_id):
                return JSONResponse(status_code=400, content={"ok": False, "message": "Connect your Instagram account first."})

        default_cd = int(await db.get_setting("task_submit_countdown_seconds", "30") or 30)
        req_sec = int(task["countdown_seconds"]) if task.get("countdown_seconds") is not None else default_cd
        start_res = await rls.record_task_start(db, user_id, task_id, req_sec)
        return JSONResponse(
            status_code=200,
            content={
                "ok": True,
                "task_url": task.get("invite_link"),
                **start_res,
            },
        )

    # --------------------------------------------------------------
    # POST /api/app/tasks/{task_id}/verify
    # --------------------------------------------------------------
    @api_router.post("/tasks/{task_id}/verify")
    async def api_verify_task(
        task_id: int,
        request: Request,
        user: dict[str, Any] = Depends(get_current_user),
    ) -> JSONResponse:
        user_id = int(user["user_id"])
        device_id = _resolve_request_device_id(request, user)
        client_ip = extract_client_ip(request)
        lock_key = f"lock:task:{user_id}:{task_id}"
        rl_key = f"rl:task:{user_id}"

        if not await rls.acquire_verify_burst_lock(db, user_id, ttl_seconds=5):
            return JSONResponse(
                status_code=429,
                content={"joined": False, "message": "Please wait a few seconds between task verifications."},
            )
        if not await db.acquire_lock(rl_key, ttl=2):
            return JSONResponse(
                status_code=429,
                content={"joined": False, "message": "Too many attempts. Please wait a moment."},
            )
        if not await db.acquire_lock(lock_key, ttl=5):
            return JSONResponse(
                status_code=429,
                content={"joined": False, "message": "Verification already in progress."},
            )

        try:
            fail_cd = await rls.get_task_fail_cooldown(db, user_id, task_id)
            if fail_cd > 0:
                return JSONResponse(
                    status_code=429,
                    content={
                        "joined": False,
                        "retry_after_seconds": fail_cd,
                        "cooldown_seconds": fail_cd,
                        "message": f"Please wait {fail_cd}s before retrying verification.",
                        "detail": "Please wait before retrying verification.",
                    },
                )

            # 1. Verify force-join compliance
            force_join = await _check_force_join(user_id)
            if not force_join["passed"]:
                await db.set_force_join_passed(user_id, False)
                return JSONResponse(
                    status_code=400,
                    content={
                        "joined": False,
                        "force_join_required": True,
                        "missing": force_join["missing"],
                        "message": "Please join all required channels first!",
                    },
                )

            # 2. Verify task active & capacity
            task = await db.get_task_by_id(task_id)
            if not task or not task["is_active"]:
                return JSONResponse(
                    status_code=400,
                    content={"joined": False, "message": "This task is no longer active."},
                )
            if task["max_users"] > 0 and task["current_users"] >= task["max_users"]:
                return JSONResponse(
                    status_code=400,
                    content={"joined": False, "message": "This task has reached its maximum participants."},
                )

            default_cd = int(await db.get_setting("task_submit_countdown_seconds", "30") or 30)
            req_sec = int(task["countdown_seconds"]) if task.get("countdown_seconds") is not None else default_cd
            start_check = await rls.check_task_start_ready(db, user_id, task_id, req_sec)
            if not start_check["can_submit"]:
                return JSONResponse(
                    status_code=400,
                    content={
                        "joined": False,
                        "needs_start": bool(start_check.get("needs_start", False)),
                        "remaining_seconds": int(start_check.get("remaining_seconds", req_sec)),
                        "message": "Please start the task and wait for the countdown to finish.",
                        "detail": "Please complete the task and wait for the countdown.",
                    },
                )

            fail_cooldown_sec = int(await db.get_setting("task_fail_cooldown_seconds", "120") or 120)

            # 2b. Multi-Layer Anti-Fraud organic filter & 1-claim-per-device guard
            af_ok, af_err = await check_task_antifraud_eligibility(db, user, task, device_id)
            if not af_ok:
                return JSONResponse(
                    status_code=403,
                    content={
                        "joined": False,
                        "message": af_err or "This task is restricted to verified organic accounts.",
                    },
                )

            platform = (task.get("platform") or "telegram").lower()

            # 3. Platform-specific live verification
            if platform == "twitter":
                if (await db.get_setting("x_tasks_enabled", "true")).lower() != "true":
                    return JSONResponse(
                        status_code=403,
                        content={"joined": False, "message": "X (Twitter) tasks are currently paused."},
                    )

                # Per-user X verify cooldown (15s) to prevent API credit spam
                cd_remaining = await db.check_and_set_cooldown(
                    f"x:cd:{user_id}:{task_id}", ttl=15
                )
                if cd_remaining > 0:
                    return JSONResponse(
                        status_code=429,
                        content={
                            "joined": False,
                            "cooldown_seconds": cd_remaining,
                            "message": f"Please wait {cd_remaining}s before retrying verification.",
                        },
                    )

                x_account = await ensure_fresh_x_profile(db, user_id)
                elig = check_x_task_eligibility(x_account, task)
                if not elig["eligible"]:
                    return JSONResponse(
                        status_code=403,
                        content={
                            "joined": False,
                            "eligible": False,
                            "reasons": elig["reasons"],
                            "message": elig["reasons"][0],
                        },
                    )

                assert x_account is not None
                try:
                    verified, fail_msg = await verify_x_task_action(x_account, task)
                except XServiceError as exc:
                    return JSONResponse(
                        status_code=exc.status_code,
                        content={"joined": False, "message": exc.message, **exc.extra},
                    )

                if not verified:
                    await rls.set_task_fail_cooldown(db, user_id, task_id, fail_cooldown_sec)
                    return JSONResponse(
                        status_code=400,
                        content={
                            "joined": False,
                            "retry_after_seconds": fail_cooldown_sec,
                            "message": fail_msg,
                            "detail": fail_msg,
                        },
                    )
            elif platform == "tiktok":
                if (await db.get_setting("tt_tasks_enabled", "true")).lower() != "true":
                    return JSONResponse(
                        status_code=403,
                        content={"joined": False, "message": "TikTok tasks are currently paused."},
                    )

                # Per-user TikTok verify cooldown (15s)
                cd_remaining = await db.check_and_set_cooldown(
                    f"tt:cd:{user_id}:{task_id}", ttl=15
                )
                if cd_remaining > 0:
                    return JSONResponse(
                        status_code=429,
                        content={
                            "joined": False,
                            "cooldown_seconds": cd_remaining,
                            "retry_after_seconds": cd_remaining,
                            "message": f"Please wait {cd_remaining}s before retrying verification.",
                        },
                    )

                tt_account = await ensure_fresh_tiktok_profile(db, user_id)
                elig = check_tiktok_task_eligibility(tt_account, task)
                if not elig["eligible"]:
                    return JSONResponse(
                        status_code=403,
                        content={
                            "joined": False,
                            "eligible": False,
                            "reasons": elig["reasons"],
                            "message": elig["reasons"][0],
                        },
                    )

                assert tt_account is not None
                try:
                    verified, fail_msg = await verify_tiktok_task_action(tt_account, task)
                except TikTokServiceError as exc:
                    return JSONResponse(
                        status_code=exc.status_code,
                        content={"joined": False, "message": exc.message, **exc.extra},
                    )

                if not verified:
                    await rls.set_task_fail_cooldown(db, user_id, task_id, fail_cooldown_sec)
                    return JSONResponse(
                        status_code=400,
                        content={
                            "joined": False,
                            "retry_after_seconds": fail_cooldown_sec,
                            "message": fail_msg,
                            "detail": fail_msg,
                        },
                    )
            elif platform == "instagram":
                if (await db.get_setting("instagram_enabled", "false")).lower() != "true":
                    return JSONResponse(
                        status_code=403,
                        content={"joined": False, "message": "Instagram tasks are currently paused."},
                    )
                hiker_key = (await db.get_setting("hikerapi_api_key", "") or "").strip()
                if not hiker_key:
                    return JSONResponse(
                        status_code=503,
                        content={"joined": False, "message": "Instagram verification is not configured yet."},
                    )
                ig_account = await db.get_user_instagram_account(user_id)
                if not ig_account:
                    return JSONResponse(
                        status_code=403,
                        content={
                            "joined": False,
                            "eligible": False,
                            "reasons": ["Connect your Instagram account first."],
                            "message": "Connect your Instagram account first.",
                        },
                    )
                ttype = str(task.get("task_type") or "ig_follow").lower()
                if ttype == "ig_comment":
                    media_pk = (task.get("ig_media_pk") or "").strip()
                    if not media_pk:
                        media_pk = await resolve_ig_media_pk(hiker_key, str(task.get("invite_link") or "")) or ""
                        if media_pk:
                            await db.set_task_ig_media_pk(task_id, media_pk)
                    ok_ig = bool(
                        media_pk
                        and await verify_ig_comment_task(
                            api_key=hiker_key,
                            media_pk=media_pk,
                            worker_ig_user_id=str(ig_account["ig_user_id"]),
                            worker_username=str(ig_account["username"]),
                            required_keyword=task.get("ig_required_keyword"),
                        )
                    )
                    fail_msg = (
                        f"Could not find your comment"
                        + (f" containing '{task['ig_required_keyword']}'" if task.get("ig_required_keyword") else "")
                        + " on this Instagram post."
                    )
                else:
                    target_ig = str(task.get("chat_id") or task.get("invite_link") or "")
                    ok_ig = await verify_ig_follow_task(
                        api_key=hiker_key,
                        worker_ig_user_id=str(ig_account["ig_user_id"]),
                        target_username=target_ig,
                    )
                    fail_msg = "We couldn't verify that you followed the target Instagram account."

                if not ok_ig:
                    await rls.set_task_fail_cooldown(db, user_id, task_id, fail_cooldown_sec)
                    return JSONResponse(
                        status_code=400,
                        content={
                            "joined": False,
                            "retry_after_seconds": fail_cooldown_sec,
                            "message": fail_msg,
                            "detail": fail_msg,
                        },
                    )
            else:
                chat_id = parse_chat_id(task["chat_id"])
                try:
                    member = await bot.get_chat_member(chat_id=chat_id, user_id=user_id)
                    is_joined = member.status in JOINED_STATUSES or (
                        member.status == ChatMemberStatus.RESTRICTED
                        and getattr(member, "is_member", False)
                    )
                except Exception as exc:
                    logger.warning(
                        "Mini App task %s membership check failed for user %s: %s",
                        task_id,
                        user_id,
                        exc,
                    )
                    is_joined = False

                if not is_joined:
                    await rls.set_task_fail_cooldown(db, user_id, task_id, fail_cooldown_sec)
                    return JSONResponse(
                        status_code=400,
                        content={
                            "joined": False,
                            "retry_after_seconds": fail_cooldown_sec,
                            "message": "Please join the channel first!",
                            "detail": "Please join the channel first!",
                        },
                    )

            # 4. Atomic claim & reward credit
            result = await db.complete_task_atomic(user_id=user_id, task_id=task_id)
            if not result:
                return JSONResponse(
                    status_code=409,
                    content={"joined": True, "message": "Task already completed or no longer available."},
                )
            await rls.clear_task_start(db, user_id, task_id)
            await rls.clear_task_fail_cooldown(db, user_id, task_id)

            # 4a. Register Telegram Anti-Leave retention watch
            if str(result.get("platform") or "telegram").lower() == "telegram" and int(result.get("stay_hours") or 0) > 0:
                try:
                    from retention_watcher_service import register_retention_watch

                    await register_retention_watch(
                        db=db,
                        user_id=user_id,
                        task_id=task_id,
                        client_order_id=result.get("client_order_id"),
                        chat_id=str(result.get("chat_id") or ""),
                        task_title=str(result.get("title") or ""),
                        reward_usdt=result["reward"],
                        retention_hours=int(result.get("stay_hours") or 24),
                    )
                except Exception as exc:
                    logger.debug("register_retention_watch failed for task %s: %s", task_id, exc)

            # 4b. Record persistent device claim lock for this task
            if device_id:
                try:
                    await db.record_task_device_claim(
                        task_id=task_id,
                        device_id=device_id,
                        user_id=user_id,
                        ip_address=client_ip,
                    )
                except Exception as exc:
                    logger.debug("record_task_device_claim failed for task %s: %s", task_id, exc)

            # 5. Auto-close Task Channel post if max_users reached
            if result["max_users"] > 0 and result["current_users"] >= result["max_users"]:
                await close_task_channel_post(bot, db, result)
                if result.get("client_order_id"):
                    from order_service import handle_task_slot_filled_for_order

                    await handle_task_slot_filled_for_order(db, order_bot, result)
                await publish_global_event(
                    "task_updated",
                    {
                        "action": "closed",
                        "task_id": task_id,
                        "title": result["title"],
                        "is_active": False,
                    },
                )

            # 6. Trigger referral credit, adv qualification, commission & real-time balance update
            await db.try_credit_referral(user_id, bot)
            await evaluate_adv_referral_qualification(db, user_id, bot)
            await credit_task_commission(db, user_id, task_id, result["reward"], bot)
            await publish_user_event(
                user_id,
                "balance_updated",
                {
                    "balance": float(result["new_balance"]),
                    "reason": "task",
                    "amount": float(result["reward"]),
                    "task_id": task_id,
                },
            )

            now_iso = _server_now_iso()
            monitor_record = {
                "user_task_id": int(result["user_task_id"]),
                "task_id": int(result["task_id"]),
                "title": result["title"],
                "invite_link": task.get("invite_link"),
                "reward_paid": float(result["reward"]),
                "stay_hours": int(result["stay_hours"]),
                "platform": result.get("platform", platform),
                "task_type": result.get("task_type", task.get("task_type", "tg_join")),
                "status": result.get("status", "monitoring"),
                "joined_at": now_iso,
                "expires_at": _iso_utc(result["expires_at"]),
            }

            return JSONResponse(
                status_code=200,
                content={
                    "ok": True,
                    "joined": True,
                    "balance": float(result["new_balance"]),
                    "reward": float(result["reward"]),
                    "monitor": monitor_record,
                    "server_now": now_iso,
                },
            )
        finally:
            await db.release_lock(lock_key)

    # --------------------------------------------------------------
    # POST /api/app/wallet
    # --------------------------------------------------------------
    @api_router.post("/wallet")
    async def api_set_wallet(
        body: WalletRequest,
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict[str, Any]:
        # Backward compatibility: accept { wallet_bep20 } OR { method, address }
        if body.address is not None:
            method = normalize_payment_method(body.method or "bep20")
            destination = body.address.strip()
        elif body.wallet_bep20 is not None:
            method = "bep20"
            destination = body.wallet_bep20.strip()
        else:
            raise HTTPException(
                status_code=400,
                detail="Please provide a valid payout destination.",
            )

        valid, err_msg = validate_destination(method, destination)
        if not valid:
            raise HTTPException(status_code=400, detail=err_msg)

        id_type = "binance_uid" if method == "binance_uid" else "bep20_wallet"
        lock_ok, _conflict_owner = await check_and_lock_identity(
            db, int(user["user_id"]), id_type, destination
        )
        if not lock_ok:
            raise HTTPException(status_code=409, detail=CONFLICT_IDENTITY_ERROR)

        await db.set_user_payout_destination(int(user["user_id"]), method, destination)
        return {
            "ok": True,
            "method": method,
            "address": destination,
            "wallet_bep20": destination if method == "bep20" else user.get("wallet_bep20"),
            "binance_uid": destination if method == "binance_uid" else user.get("binance_uid"),
        }

    # --------------------------------------------------------------
    # GET /api/app/withdrawals
    # --------------------------------------------------------------
    @api_router.get("/withdrawals")
    async def api_get_withdrawals(
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict[str, Any]:
        user_id = int(user["user_id"])
        withdrawals, all_settings = await asyncio.gather(
            db.get_user_withdrawals(user_id, limit=50),
            db.get_all_settings(),
        )
        pm_config = get_payment_methods_config(all_settings)
        return {
            "withdrawals": [_serialize_withdrawal(w) for w in withdrawals],
            "min_withdraw": float(Decimal(all_settings.get("min_withdraw", "1.00"))),
            "balance": float(Decimal(user["balance"])),
            "wallet_bep20": user.get("wallet_bep20"),
            "binance_uid": user.get("binance_uid"),
            "payment_methods": pm_config,
        }

    # --------------------------------------------------------------
    # POST /api/app/withdrawals (and alias POST /api/app/withdraw)
    # --------------------------------------------------------------
    @api_router.post("/withdrawals")
    @api_router.post("/withdraw")
    async def api_create_withdrawal(
        body: WithdrawRequest,
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict[str, Any]:
        user_id = int(user["user_id"])
        lock_key = f"lock:wd:{user_id}"

        if not await db.acquire_lock(lock_key, ttl=5):
            raise HTTPException(
                status_code=429,
                detail="Please wait a few seconds before submitting another withdrawal.",
            )

        try:
            # 1. Force-join check
            force_join = await _check_force_join(user_id)
            if not force_join["passed"]:
                await db.set_force_join_passed(user_id, False)
                raise HTTPException(
                    status_code=400,
                    detail="You must remain joined in all required channels to withdraw.",
                )

            # 2. Method & destination validation
            method = normalize_payment_method(body.method or "bep20")
            all_settings = await db.get_all_settings()
            pm_config = get_payment_methods_config(all_settings)
            if method not in pm_config:
                raise HTTPException(status_code=400, detail="Unsupported payment method.")
            if not pm_config[method]["enabled"]:
                raise HTTPException(
                    status_code=400,
                    detail=f"{pm_config[method]['label']} withdrawals are currently disabled.",
                )

            if method == "xrocket":
                destination = str(user_id)
            elif method == "binance_uid":
                destination = (user.get("binance_uid") or "").strip()
            else:
                destination = (user.get("wallet_bep20") or "").strip()

            valid_dest, dest_err = validate_destination(method, destination)
            if not valid_dest:
                missing_hint = (
                    "Please save a valid Binance UID first."
                    if method == "binance_uid"
                    else "Please save a valid BEP-20 wallet address first."
                )
                raise HTTPException(status_code=400, detail=missing_hint if not destination else dest_err)

            # 2b. Permanent Payout History Lock verification (for external wallets / Binance UID)
            if method in ("binance_uid", "bep20"):
                id_type = "binance_uid" if method == "binance_uid" else "bep20_wallet"
                lock_ok, _conflict_owner = await check_and_lock_identity(
                    db, user_id, id_type, destination
                )
                if not lock_ok:
                    raise HTTPException(status_code=409, detail=CONFLICT_IDENTITY_ERROR)

            # 3. Amount & fee breakdown validation
            try:
                amount = Decimal(str(body.amount).strip())
            except InvalidOperation:
                raise HTTPException(status_code=400, detail="Invalid withdrawal amount.")

            if not amount.is_finite() or amount <= 0:
                raise HTTPException(status_code=400, detail="Withdrawal amount must be positive.")

            try:
                breakdown = calculate_payout_breakdown(method, amount, all_settings)
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc))

            balance = Decimal(user["balance"])
            if breakdown["gross_amount"] > balance:
                raise HTTPException(
                    status_code=400,
                    detail=f"Insufficient balance. Available: ${balance:.4f} USDT.",
                )

            # 4. Atomic deduction of full gross amount + pending withdrawal insert
            wd = await db.create_withdrawal_atomic(
                user_id=user_id,
                amount=breakdown["gross_amount"],
                wallet_bep20=destination,
                payment_method=method,
                fee_amount=breakdown["fee_amount"],
                net_amount=breakdown["net_amount"],
                provider="xrocket" if method == "xrocket" else "manual",
            )
            if not wd:
                raise HTTPException(
                    status_code=400,
                    detail="Insufficient balance or account restricted.",
                )

            new_balance_val = Decimal(wd["new_balance"])
            xrocket_auto_result: Optional[dict[str, Any]] = None

            # 5. Route xRocket payouts vs manual payout ticket
            if method == "xrocket":
                eligible_auto, _skip_reason = should_auto_payout_xrocket(
                    user, breakdown["gross_amount"], all_settings
                )
                if eligible_auto:
                    xrocket_auto_result = await execute_xrocket_payout(
                        db, bot, int(wd["id"]), force_admin=False
                    )
                    refreshed = await db.get_withdrawal_by_id(int(wd["id"]))
                    if refreshed:
                        wd = {**wd, **refreshed, "new_balance": new_balance_val}
                else:
                    await send_admin_payout_ticket(bot, wd)
            else:
                await send_admin_payout_ticket(bot, wd)

            # 6. Publish real-time balance update
            await publish_user_event(
                user_id,
                "balance_updated",
                {
                    "balance": float(new_balance_val),
                    "reason": (
                        "withdrawal_paid"
                        if str(wd.get("status") or "").lower() == "paid"
                        else "withdrawal_pending"
                    ),
                    "amount": float(-breakdown["gross_amount"]),
                },
            )

            resp_payload: dict[str, Any] = {
                "ok": True,
                "withdrawal": _serialize_withdrawal(wd),
                "balance": float(new_balance_val),
            }
            if xrocket_auto_result is not None:
                resp_payload["auto_payout_status"] = xrocket_auto_result.get("status")
            return resp_payload
        finally:
            await db.release_lock(lock_key)

    # --------------------------------------------------------------
    # GET & POST /api/app/settings/preferences
    # --------------------------------------------------------------
    @api_router.get("/settings/preferences")
    async def api_get_preferences(
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict[str, bool]:
        return await db.get_user_preferences(int(user["user_id"]))

    @api_router.post("/settings/preferences")
    async def api_set_preferences(
        body: PreferencesRequest,
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict[str, bool]:
        updates: dict[str, bool] = {}
        if body.haptics is not None:
            updates["haptics"] = body.haptics
        if body.animations is not None:
            updates["animations"] = body.animations
        if body.toasts is not None:
            updates["toasts"] = body.toasts
        return await db.set_user_preferences(int(user["user_id"]), updates)

    # --------------------------------------------------------------
    # Unified 15-Min Social Bind Sessions (X, TikTok, Instagram)
    # --------------------------------------------------------------
    @api_router.get("/social/bind-sessions")
    async def api_get_social_bind_sessions(
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict[str, Any]:
        user_id = int(user["user_id"])
        sessions: dict[str, Any] = {}
        for prov in ("x", "tiktok", "instagram"):
            s = await rls.get_bind_session(db, prov, user_id)
            cd = await rls.get_bind_verify_cooldown(db, prov, user_id)
            sessions[prov] = {
                **(s or {}),
                "active": bool(s and s.get("code")),
                "verify_cooldown_seconds": cd,
            }
        return {"ok": True, "sessions": sessions}

    @api_router.post("/social/instagram/start-bind")
    async def api_ig_start_bind(
        body: TikTokConnectStartRequest,
        user: dict[str, Any] = Depends(get_current_user),
    ) -> JSONResponse:
        user_id = int(user["user_id"])
        if (await db.get_setting("instagram_enabled", "false")).lower() != "true":
            return JSONResponse(status_code=403, content={"ok": False, "message": "Instagram linking is currently disabled."})
        ttl_sec = int(await db.get_setting("social_bind_ttl_seconds", "900") or 900)
        sess = await rls.get_or_create_bind_session(db, "instagram", user_id, body.username, ttl_seconds=ttl_sec)
        cd = await rls.get_bind_verify_cooldown(db, "instagram", user_id)
        return JSONResponse(status_code=200, content={"ok": True, **sess, "verify_cooldown_seconds": cd})

    @api_router.post("/social/instagram/verify-bind")
    async def api_ig_verify_bind(
        body: TikTokConnectStartRequest,
        user: dict[str, Any] = Depends(get_current_user),
    ) -> JSONResponse:
        user_id = int(user["user_id"])
        res = await verify_ig_bind(db, user_id, body.username)
        if not res.get("ok"):
            status_code = 429 if res.get("rate_limited") else 400
            return JSONResponse(
                status_code=status_code,
                content={
                    "ok": False,
                    "error": "rate_limited" if res.get("rate_limited") else "verify_failed",
                    "message": res.get("error", "Verification failed."),
                    "retry_after_seconds": int(res.get("retry_after_seconds") or 0),
                },
            )
        await evaluate_adv_referral_qualification(db, user_id, bot)
        return JSONResponse(status_code=200, content={"ok": True, "instagram_account": res["account"]})

    @api_router.post("/social/instagram/sync")
    async def api_ig_sync(
        user: dict[str, Any] = Depends(get_current_user),
    ) -> JSONResponse:
        user_id = int(user["user_id"])
        cd_rem = await db.check_and_set_cooldown(f"ig:sync:{user_id}", ttl=300)
        if cd_rem > 0:
            return JSONResponse(
                status_code=429,
                content={"ok": False, "message": f"Please wait {cd_rem}s before syncing again.", "retry_after_seconds": cd_rem},
            )
        existing = await db.get_user_instagram_account(user_id)
        if not existing:
            return JSONResponse(status_code=404, content={"ok": False, "message": "No Instagram account linked."})
        api_key = (await db.get_setting("hikerapi_api_key", "") or "").strip()
        if not api_key:
            return JSONResponse(status_code=503, content={"ok": False, "message": "HikerAPI is not configured."})
        from instagram_service import fetch_ig_user_by_username
        fresh = await fetch_ig_user_by_username(api_key, existing["username"])
        if not fresh:
            return JSONResponse(status_code=400, content={"ok": False, "message": "Could not fetch Instagram profile."})
        saved = await db.upsert_user_instagram_account(
            user_id=user_id,
            ig_user_id=fresh["ig_user_id"],
            username=fresh["username"],
            full_name=fresh["full_name"],
            follower_count=fresh["follower_count"],
            following_count=fresh["following_count"],
            media_count=fresh["media_count"],
            is_private=fresh["is_private"],
            is_verified=fresh["is_verified"],
            profile_pic_url=fresh["profile_pic_url"],
        )
        return JSONResponse(status_code=200, content={"ok": True, "instagram_account": saved})

    # --------------------------------------------------------------
    # X (Twitter) Bio-Code Linking & 7-Day Profile Sync (Phase X-1)
    # --------------------------------------------------------------
    @api_router.post("/x/connect/start")
    async def api_x_connect_start(
        body: XConnectStartRequest,
        user: dict[str, Any] = Depends(get_current_user),
    ) -> JSONResponse:
        user_id = int(user["user_id"])
        try:
            ttl_sec = int(await db.get_setting("social_bind_ttl_seconds", "900") or 900)
            sess = await rls.get_or_create_bind_session(db, "x", user_id, body.username, ttl_seconds=ttl_sec)
            res = await start_x_connect(db, user_id, body.username)
            res["code"] = sess["code"]
            res["expires_in_seconds"] = sess["expires_in_seconds"]
            res["verify_cooldown_seconds"] = await rls.get_bind_verify_cooldown(db, "x", user_id)
            return JSONResponse(status_code=200, content=res)
        except XServiceError as exc:
            return JSONResponse(
                status_code=exc.status_code,
                content={"ok": False, "message": exc.message, **exc.extra},
            )

    @api_router.post("/x/connect/verify")
    async def api_x_connect_verify(
        user: dict[str, Any] = Depends(get_current_user),
    ) -> JSONResponse:
        user_id = int(user["user_id"])
        cd_rem = await rls.get_bind_verify_cooldown(db, "x", user_id)
        if cd_rem > 0:
            return JSONResponse(
                status_code=429,
                content={
                    "ok": False,
                    "error": "rate_limited",
                    "retry_after_seconds": cd_rem,
                    "message": f"Please wait {cd_rem}s before retrying X verification.",
                },
            )
        try:
            account = await verify_x_connect(db, user_id)
            await rls.clear_bind_session(db, "x", user_id)
            await evaluate_adv_referral_qualification(db, user_id, bot)
            return JSONResponse(
                status_code=200,
                content={"ok": True, "x_account": account},
            )
        except XServiceError as exc:
            cd_sec = int(await db.get_setting("social_bind_verify_cooldown_seconds", "60") or 60)
            fail_info = await rls.record_bind_verify_failure(db, "x", user_id, cd_sec)
            return JSONResponse(
                status_code=exc.status_code,
                content={"ok": False, "message": exc.message, "retry_after_seconds": fail_info["retry_after_seconds"], **exc.extra},
            )

    @api_router.post("/x/sync")
    async def api_x_sync(
        user: dict[str, Any] = Depends(get_current_user),
    ) -> JSONResponse:
        try:
            account = await sync_x_account(
                db, int(user["user_id"]), enforce_cooldown=True
            )
            return JSONResponse(
                status_code=200,
                content={"ok": True, "x_account": account},
            )
        except XServiceError as exc:
            return JSONResponse(
                status_code=exc.status_code,
                content={"ok": False, "message": exc.message, **exc.extra},
            )

    # --------------------------------------------------------------
    # TikTok Bio-Code Linking & 7-Day Profile Sync (Phase TT-1)
    # --------------------------------------------------------------
    @api_router.post("/tiktok/connect/start")
    async def api_tiktok_connect_start(
        body: TikTokConnectStartRequest,
        user: dict[str, Any] = Depends(get_current_user),
    ) -> JSONResponse:
        user_id = int(user["user_id"])
        try:
            ttl_sec = int(await db.get_setting("social_bind_ttl_seconds", "900") or 900)
            sess = await rls.get_or_create_bind_session(db, "tiktok", user_id, body.username, ttl_seconds=ttl_sec)
            res = await start_tiktok_connect(db, user_id, body.username)
            res["code"] = sess["code"]
            res["expires_in_seconds"] = sess["expires_in_seconds"]
            res["verify_cooldown_seconds"] = await rls.get_bind_verify_cooldown(db, "tiktok", user_id)
            return JSONResponse(status_code=200, content=res)
        except TikTokServiceError as exc:
            return JSONResponse(
                status_code=exc.status_code,
                content={"ok": False, "message": exc.message, **exc.extra},
            )

    @api_router.post("/tiktok/connect/verify")
    async def api_tiktok_connect_verify(
        user: dict[str, Any] = Depends(get_current_user),
    ) -> JSONResponse:
        user_id = int(user["user_id"])
        cd_rem = await rls.get_bind_verify_cooldown(db, "tiktok", user_id)
        if cd_rem > 0:
            return JSONResponse(
                status_code=429,
                content={
                    "ok": False,
                    "error": "rate_limited",
                    "retry_after_seconds": cd_rem,
                    "message": f"Please wait {cd_rem}s before retrying TikTok verification.",
                },
            )
        try:
            account = await verify_tiktok_connect(db, user_id)
            await rls.clear_bind_session(db, "tiktok", user_id)
            await evaluate_adv_referral_qualification(db, user_id, bot)
            return JSONResponse(
                status_code=200,
                content={"ok": True, "tiktok_account": account},
            )
        except TikTokServiceError as exc:
            cd_sec = int(await db.get_setting("social_bind_verify_cooldown_seconds", "60") or 60)
            fail_info = await rls.record_bind_verify_failure(db, "tiktok", user_id, cd_sec)
            return JSONResponse(
                status_code=exc.status_code,
                content={"ok": False, "message": exc.message, "retry_after_seconds": fail_info["retry_after_seconds"], **exc.extra},
            )

    @api_router.post("/tiktok/sync")
    async def api_tiktok_sync(
        user: dict[str, Any] = Depends(get_current_user),
    ) -> JSONResponse:
        try:
            account = await sync_tiktok_account(
                db, int(user["user_id"]), enforce_cooldown=True
            )
            return JSONResponse(
                status_code=200,
                content={"ok": True, "tiktok_account": account},
            )
        except TikTokServiceError as exc:
            return JSONResponse(
                status_code=exc.status_code,
                content={"ok": False, "message": exc.message, **exc.extra},
            )

    # --------------------------------------------------------------
    # Rewards Hub & 3-Category Leaderboard (Phase R-1)
    # --------------------------------------------------------------
    @api_router.get("/rewards")
    async def api_get_rewards(
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict[str, Any]:
        return await get_rewards_overview(db, user)

    @api_router.post("/rewards/claim/tier/{tier_id}")
    async def api_claim_tier(
        tier_id: int,
        user: dict[str, Any] = Depends(get_current_user),
    ) -> JSONResponse:
        try:
            res = await claim_referral_tier(db, int(user["user_id"]), tier_id)
            return JSONResponse(status_code=200, content=res)
        except RewardClaimError as exc:
            return JSONResponse(
                status_code=exc.status_code,
                content={"ok": False, "message": exc.message},
            )

    @api_router.post("/rewards/claim/quest/{quest_id}")
    async def api_claim_quest(
        quest_id: int,
        user: dict[str, Any] = Depends(get_current_user),
    ) -> JSONResponse:
        try:
            res = await claim_reward_quest(db, int(user["user_id"]), quest_id)
            return JSONResponse(status_code=200, content=res)
        except RewardClaimError as exc:
            return JSONResponse(
                status_code=exc.status_code,
                content={"ok": False, "message": exc.message},
            )

    @api_router.get("/leaderboard")
    async def api_get_leaderboard(
        category: str = Query(default="earners"),
        user: dict[str, Any] = Depends(get_current_user),
    ) -> JSONResponse:
        try:
            res = await get_leaderboard(db, category, user)
            return JSONResponse(status_code=200, content=res)
        except RewardClaimError as exc:
            return JSONResponse(
                status_code=exc.status_code,
                content={"ok": False, "message": exc.message},
            )

    # --------------------------------------------------------------
    # AdsGram Monetization — Authenticated Mini App Routes (Phase A-1)
    # --------------------------------------------------------------
    @api_router.get("/ads/status")
    async def api_get_ads_status(
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict[str, Any]:
        return await get_user_ads_status(db, int(user["user_id"]))

    @api_router.post("/ads/interstitial/log")
    async def api_log_interstitial(
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict[str, Any]:
        return await log_interstitial_impression(db, int(user["user_id"]))

    # --------------------------------------------------------------
    # Phase N-1: Daily Streak (TM Token) & Notification Preferences
    # --------------------------------------------------------------
    @api_router.get("/streak/status")
    async def api_get_streak_status(
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict[str, Any]:
        from streak_service import get_user_streak_status

        return await get_user_streak_status(db, int(user["user_id"]))

    @api_router.post("/streak/checkin")
    async def api_streak_checkin(
        user: dict[str, Any] = Depends(get_current_user),
    ) -> JSONResponse:
        from streak_service import StreakCheckInError, perform_daily_checkin

        try:
            res = await perform_daily_checkin(db, int(user["user_id"]))
            return JSONResponse(status_code=200, content=res)
        except StreakCheckInError as exc:
            return JSONResponse(
                status_code=exc.status_code,
                content={"ok": False, "message": exc.message},
            )

    # --------------------------------------------------------------
    # Phase F-1: TM Token Shop, Exchange Vault & Promo Codes
    # --------------------------------------------------------------
    @api_router.get("/tm-shop")
    async def api_get_tm_shop(
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict[str, Any]:
        return await get_tm_shop_state(db, int(user["user_id"]))

    @api_router.post("/tm-shop/buy-freeze")
    async def api_tm_shop_buy_freeze(
        user: dict[str, Any] = Depends(get_current_user),
    ) -> JSONResponse:
        try:
            res = await buy_streak_freeze(db, int(user["user_id"]))
            return JSONResponse(status_code=200, content=res)
        except TMShopError as exc:
            return JSONResponse(
                status_code=exc.status_code,
                content={"ok": False, "detail": exc.message, "message": exc.message},
            )

    @api_router.post("/tm-shop/buy-booster")
    async def api_tm_shop_buy_booster(
        user: dict[str, Any] = Depends(get_current_user),
    ) -> JSONResponse:
        try:
            res = await buy_reward_booster(db, int(user["user_id"]))
            return JSONResponse(status_code=200, content=res)
        except TMShopError as exc:
            return JSONResponse(
                status_code=exc.status_code,
                content={"ok": False, "detail": exc.message, "message": exc.message},
            )

    @api_router.post("/tm-shop/open-crate")
    async def api_tm_shop_open_crate(
        user: dict[str, Any] = Depends(get_current_user),
    ) -> JSONResponse:
        try:
            res = await open_mystery_crate(db, int(user["user_id"]))
            return JSONResponse(status_code=200, content=res)
        except TMShopError as exc:
            return JSONResponse(
                status_code=exc.status_code,
                content={"ok": False, "detail": exc.message, "message": exc.message},
            )

    @api_router.post("/tm-shop/swap")
    async def api_tm_shop_swap(
        body: TMSwapRequest,
        user: dict[str, Any] = Depends(get_current_user),
    ) -> JSONResponse:
        try:
            tm_int = int(float(str(body.tm_amount).strip()))
        except (TypeError, ValueError):
            return JSONResponse(
                status_code=400,
                content={"ok": False, "detail": "Invalid TM amount.", "message": "Invalid TM amount."},
            )
        try:
            res = await swap_tm_to_usdt(db, int(user["user_id"]), tm_int)
            return JSONResponse(status_code=200, content=res)
        except TMShopError as exc:
            return JSONResponse(
                status_code=exc.status_code,
                content={"ok": False, "detail": exc.message, "message": exc.message},
            )

    @api_router.post("/promo/redeem")
    async def api_promo_redeem(
        body: PromoRedeemRequest,
        request: Request,
        user: dict[str, Any] = Depends(get_current_user),
    ) -> JSONResponse:
        device_id = _resolve_request_device_id(request, user)
        try:
            res = await redeem_promo_code(db, int(user["user_id"]), body.code, device_id)
            return JSONResponse(status_code=200, content=res)
        except PromoRedeemError as exc:
            return JSONResponse(
                status_code=exc.status_code,
                content={"ok": False, "detail": exc.message, "message": exc.message},
            )

    @api_router.patch("/notifications/preferences")
    async def api_update_notification_prefs(
        request: Request,
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict[str, Any]:
        try:
            body = await request.json()
        except Exception:
            body = {}
        if not isinstance(body, dict):
            body = {}

        notify_commission = (
            bool(body["commission"]) if "commission" in body and body["commission"] is not None else None
        )
        notify_tasks = (
            bool(body["tasks"]) if "tasks" in body and body["tasks"] is not None else None
        )
        notify_streak = (
            bool(body["streak"]) if "streak" in body and body["streak"] is not None else None
        )

        updated = await db.update_user_notification_prefs(
            user_id=int(user["user_id"]),
            notify_commission=notify_commission,
            notify_tasks=notify_tasks,
            notify_streak=notify_streak,
        )
        return {"ok": True, "notification_prefs": updated}

    # --------------------------------------------------------------
    # AdsGram Monetization — S2S Reward Callback Webhooks (Phase A-1)
    # --------------------------------------------------------------
    async def _handle_adsgram_s2s(
        request: Request,
        forced_ad_type: Optional[str] = None,
    ) -> JSONResponse:
        if not config.adsgram_webhook_secret:
            raise HTTPException(
                status_code=503,
                detail="AdsGram S2S webhook secret is not configured",
            )

        params: dict[str, Any] = dict(request.query_params)
        if request.method == "POST":
            try:
                content_type = (request.headers.get("content-type") or "").lower()
                if "application/json" in content_type:
                    body_data = await request.json()
                    if isinstance(body_data, dict):
                        for k, v in body_data.items():
                            params.setdefault(str(k), v)
                elif "application/x-www-form-urlencoded" in content_type:
                    form_data = await request.form()
                    for k, v in form_data.items():
                        params.setdefault(str(k), v)
            except Exception:
                pass

        provided_secret = str(params.get("secret") or "").strip()
        if not provided_secret or not hmac.compare_digest(
            provided_secret, config.adsgram_webhook_secret
        ):
            raise HTTPException(status_code=403, detail="Invalid AdsGram webhook secret")

        raw_user_id = (
            params.get("userid")
            if params.get("userid") is not None
            else (
                params.get("userId")
                if params.get("userId") is not None
                else params.get("user_id")
            )
        )
        raw_user_id_str = str(raw_user_id).strip() if raw_user_id is not None else ""
        if not raw_user_id_str or not raw_user_id_str.isdigit():
            raise HTTPException(status_code=400, detail="Invalid or missing userid")

        user_id = int(raw_user_id_str)
        if user_id <= 0:
            raise HTTPException(status_code=400, detail="Invalid userid")

        ad_type = (
            forced_ad_type
            if forced_ad_type is not None
            else str(params.get("type") or "rewarded").strip().lower()
        )
        if ad_type not in ("rewarded", "task"):
            raise HTTPException(status_code=400, detail="Invalid ad type")

        result = await process_adsgram_s2s_reward(
            db=db,
            user_id=user_id,
            ad_type=ad_type,
            raw_query=params,
            bot=bot,
        )
        return JSONResponse(status_code=200, content=result)

    @root_router.api_route(
        "/api/webhooks/adsgram/reward",
        methods=["GET", "POST"],
        tags=["adsgram"],
    )
    async def adsgram_s2s_reward_webhook(request: Request) -> JSONResponse:
        return await _handle_adsgram_s2s(request, forced_ad_type=None)

    @root_router.api_route(
        "/api/webhooks/adsgram/task",
        methods=["GET", "POST"],
        tags=["adsgram"],
    )
    async def adsgram_s2s_task_webhook(request: Request) -> JSONResponse:
        return await _handle_adsgram_s2s(request, forced_ad_type="task")

    # --------------------------------------------------------------
    # xRocket Pay Webhook (POST /webhook/xrocket & POST /api/webhooks/xrocket)
    # --------------------------------------------------------------
    async def _handle_xrocket_webhook(request: Request) -> JSONResponse:
        raw_body = await request.body()
        xr_cfg = await get_xrocket_settings(db)
        if not verify_xrocket_webhook_signature(
            raw_body=raw_body,
            headers=request.headers,
            api_key=xr_cfg["api_key"],
            custom_secret=xr_cfg["webhook_secret"],
        ):
            logger.warning("xRocket webhook rejected: invalid HMAC signature.")
            raise HTTPException(status_code=401, detail="Invalid xRocket webhook signature")

        try:
            body = json.loads(raw_body.decode("utf-8")) if raw_body else {}
        except Exception:
            return JSONResponse(status_code=200, content={"ok": True, "ignored": "invalid_json"})

        if not isinstance(body, dict):
            return JSONResponse(status_code=200, content={"ok": True, "ignored": "non_object"})

        # Branch 1: xRocket Pay API v1 Invoice Webhook (Client Deposit Top-Ups)
        event_type = str(body.get("type") or body.get("event") or "").strip().lower()
        data_obj = body.get("data") if isinstance(body.get("data"), dict) else body
        inv_client_id = str(
            data_obj.get("clientInvoiceId")
            or data_obj.get("client_invoice_id")
            or body.get("clientInvoiceId")
            or body.get("client_invoice_id")
            or ""
        ).strip() or None
        inv_external_id = str(
            data_obj.get("invoiceId")
            or data_obj.get("invoice_id")
            or (data_obj.get("id") if "invoice" in event_type else "")
            or body.get("invoiceId")
            or body.get("invoice_id")
            or ""
        ).strip() or None

        is_invoice_event = (
            "invoice" in event_type
            or bool(inv_client_id and inv_client_id.startswith("tm_dep_"))
            or bool(data_obj.get("clientInvoiceId") or body.get("clientInvoiceId"))
            or bool(data_obj.get("invoiceId") or body.get("invoiceId"))
        )
        if is_invoice_event:
            top_event_id = str(body.get("id") or data_obj.get("paymentId") or "").strip() or None
            inv_status = str(
                data_obj.get("status")
                or data_obj.get("event")
                or body.get("status")
                or ""
            ).strip().lower()
            if not inv_status and "." in event_type:
                inv_status = event_type.rsplit(".", 1)[-1]
            if not inv_status and "_" in event_type:
                inv_status = event_type.rsplit("_", 1)[-1]

            if inv_status in XROCKET_INVOICE_PAID_STATUSES or "pay" in event_type or "paid" in event_type:
                await credit_paid_deposit_invoice(
                    db=db,
                    order_bot=order_bot,
                    main_bot=bot,
                    client_invoice_id=inv_client_id,
                    external_invoice_id=inv_external_id,
                    webhook_event_id=top_event_id,
                )
            elif inv_status in XROCKET_INVOICE_EXPIRED_STATUSES:
                await mark_deposit_invoice_status(
                    db=db,
                    new_status="expired" if "expir" in inv_status else "cancelled",
                    client_invoice_id=inv_client_id,
                    external_invoice_id=inv_external_id,
                )
            return JSONResponse(status_code=200, content={"ok": True, "handled": "invoice"})

        # Branch 2: xRocket Worker Auto-Payout Webhook
        data = body
        if isinstance(body.get("data"), dict):
            data = body["data"]
        elif isinstance(body.get("payout"), dict):
            data = body["payout"]

        client_payout_id = str(
            data.get("clientPayoutId")
            or data.get("client_payout_id")
            or body.get("clientPayoutId")
            or body.get("client_payout_id")
            or ""
        ).strip() or None
        external_payout_id = str(
            data.get("payoutId")
            or data.get("payout_id")
            or data.get("id")
            or body.get("payoutId")
            or body.get("payout_id")
            or ""
        ).strip() or None
        raw_status = str(
            data.get("status")
            or body.get("status")
            or ""
        ).strip().lower()
        if not raw_status:
            event_name = str(body.get("event") or body.get("type") or "").strip().lower()
            if "." in event_name:
                raw_status = event_name.rsplit(".", 1)[-1]

        wd = await db.get_withdrawal_by_payout_ref(
            client_payout_id=client_payout_id,
            external_payout_id=external_payout_id,
        )
        if not wd:
            logger.info(
                "xRocket webhook: no matching withdrawal for clientPayoutId=%s externalId=%s",
                client_payout_id,
                external_payout_id,
            )
            return JSONResponse(status_code=200, content={"ok": True})

        wd_id = int(wd["id"])
        lock_key = f"xrocket_wd:{wd_id}"
        acquired = await db.acquire_lock(lock_key, ttl=20)
        try:
            # Re-fetch under lock for strict idempotency
            fresh_wd = await db.get_withdrawal_by_id(wd_id) or wd
            cur_status = str(fresh_wd.get("status") or "").lower()

            if raw_status in XROCKET_SUCCESS_STATUSES:
                if cur_status not in ("paid", "approved"):
                    updated = await db.mark_withdrawal_paid_atomic(
                        wd_id=wd_id,
                        provider="xrocket",
                        external_payout_id=external_payout_id,
                        client_payout_id=client_payout_id,
                        provider_status=raw_status,
                        processed_by=0,
                        processed_by_name="Auto-System",
                        processed_mode="auto_xrocket",
                    )
                    if updated:
                        await notify_user_xrocket_paid(db, bot, updated)
            elif raw_status in XROCKET_FAILED_STATUSES:
                if cur_status != "rejected":
                    err_reason = str(
                        data.get("error") or data.get("message") or f"xRocket status: {raw_status}"
                    ).strip()
                    refunded = await db.reject_withdrawal_and_refund_atomic(
                        wd_id=wd_id,
                        provider_status=raw_status,
                        provider_error=err_reason,
                        reject_reason=err_reason,
                        processed_by=0,
                        processed_by_name="Auto-System",
                        processed_mode="webhook_refund",
                    )
                    if refunded:
                        await notify_user_xrocket_refunded(bot, refunded, reason=err_reason)
        finally:
            if acquired:
                await db.release_lock(lock_key)

        return JSONResponse(status_code=200, content={"ok": True})

    @root_router.post("/webhook/xrocket", tags=["xrocket"])
    async def xrocket_webhook_primary(request: Request) -> JSONResponse:
        return await _handle_xrocket_webhook(request)

    @root_router.post("/api/webhooks/xrocket", tags=["xrocket"])
    async def xrocket_webhook_alias(request: Request) -> JSONResponse:
        return await _handle_xrocket_webhook(request)

    # --------------------------------------------------------------
    # WS /ws/app?token=<jwt>
    # --------------------------------------------------------------
    @root_router.websocket("/ws/app")
    async def ws_app(
        websocket: WebSocket,
        token: str = Query(default=""),
    ) -> None:
        user_id = verify_jwt_token(token)
        if user_id is None:
            await websocket.close(code=4001, reason="Unauthorized")
            return

        user = await db.get_user(user_id)
        if not user:
            await websocket.close(code=4001, reason="User not found")
            return
        if user["is_banned"]:
            await websocket.close(code=4003, reason="Banned")
            return

        await websocket.accept()

        redis = get_realtime_redis()
        pubsub = None
        channels = [user_channel(user_id), GLOBAL_CHANNEL]

        async def _redis_forwarder() -> None:
            nonlocal pubsub
            if redis is None:
                return
            pubsub = redis.pubsub()
            await pubsub.subscribe(*channels)
            try:
                async for msg in pubsub.listen():
                    if msg.get("type") != "message":
                        continue
                    data = msg.get("data")
                    if isinstance(data, bytes):
                        data = data.decode("utf-8", errors="replace")
                    if isinstance(data, str):
                        await websocket.send_text(data)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.debug("WS redis forwarder stopped for user %s: %s", user_id, exc)

        async def _heartbeat_sender() -> None:
            try:
                while True:
                    await asyncio.sleep(WS_HEARTBEAT_SECONDS)
                    await websocket.send_json(
                        {"type": "ping", "ts": _server_now_iso()}
                    )
            except asyncio.CancelledError:
                raise
            except Exception:
                return

        async def _client_reader() -> None:
            try:
                while True:
                    raw = await websocket.receive_text()
                    if raw.strip().lower() == "ping":
                        await websocket.send_json({"type": "pong", "ts": _server_now_iso()})
                        continue
                    try:
                        parsed = json.loads(raw)
                        if isinstance(parsed, dict) and parsed.get("type") == "ping":
                            await websocket.send_json({"type": "pong", "ts": _server_now_iso()})
                    except Exception:
                        pass
            except WebSocketDisconnect:
                return
            except asyncio.CancelledError:
                raise
            except Exception:
                return

        tasks = [
            asyncio.create_task(_client_reader()),
            asyncio.create_task(_heartbeat_sender()),
        ]
        if redis is not None:
            tasks.append(asyncio.create_task(_redis_forwarder()))

        try:
            done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            for t in pending:
                t.cancel()
            await asyncio.gather(*pending, return_exceptions=True)
            for t in done:
                _ = t.exception() if not t.cancelled() else None
        finally:
            if pubsub is not None:
                try:
                    await pubsub.unsubscribe(*channels)
                except Exception:
                    pass
                try:
                    await pubsub.aclose()
                except Exception:
                    pass

    # --------------------------------------------------------------
    # Phase F-3: Weekly Sprint Leaderboard & Account Health
    # --------------------------------------------------------------
    @api_router.get("/sprint/leaderboard")
    async def api_sprint_leaderboard(
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict[str, Any]:
        from sprint_service import get_sprint_leaderboard

        user_id = int(user["user_id"])
        return await get_sprint_leaderboard(db, viewer_user_id=user_id)

    @api_router.get("/account-health")
    async def api_account_health(
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict[str, Any]:
        from retention_watcher_service import get_user_account_health

        user_id = int(user["user_id"])
        return await get_user_account_health(db, user_id)

    root_router.include_router(api_router)
    return root_router
