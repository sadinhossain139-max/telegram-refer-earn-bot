import hashlib
import hmac
import logging
import os
import secrets
import time
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from html import escape
from typing import Any, Mapping, Optional

import httpx
from aiogram import Bot
from aiogram.types import InlineKeyboardMarkup

from channels import post_payout_proof
from config import config
from db import Database
from emojis import btn, e
from payments_service import calculate_withdrawal_fee
from realtime import publish_user_event

logger = logging.getLogger(__name__)

DEFAULT_XROCKET_BASE_URL = "https://pay.api.xrocket.exchange"

SUCCESS_STATUSES = {"succeeded", "paid", "completed", "done", "success"}
PROCESSING_STATUSES = {"pending", "processing", "created", "in_progress", "queued"}
FAILED_STATUSES = {"failed", "cancelled", "canceled", "rejected", "error"}


def _normalize_base_url(raw_url: str) -> str:
    """Normalize xRocket Pay API base URL, stripping trailing slashes and any /api/v1 suffix."""
    url = (raw_url or "").strip().rstrip("/")
    if not url:
        return DEFAULT_XROCKET_BASE_URL
    lower = url.lower()
    if lower.endswith("/api/v1"):
        url = url[:-7].rstrip("/")
    return url or DEFAULT_XROCKET_BASE_URL


def _build_headers(api_key: str) -> dict[str, str]:
    return {
        "Authorization": f"Bearer {api_key.strip()}",
        "Accept": "application/json",
        "Content-Type": "application/json",
    }


def _sanitize_error(raw_error: str, api_key: str = "") -> str:
    msg = str(raw_error or "Unknown xRocket API error").strip()
    if api_key and api_key in msg:
        msg = msg.replace(api_key, "***")
    if len(msg) > 280:
        msg = msg[:277] + "..."
    return msg


def _extract_error_message(body: Any, fallback_text: str = "") -> str:
    """Extract clean error message from RFC 9457 (detail/title) or legacy JSON error bodies."""
    if isinstance(body, dict):
        detail = str(body.get("detail") or "").strip()
        title = str(body.get("title") or "").strip()
        message = str(body.get("message") or "").strip()
        error = str(body.get("error") or "").strip()
        errors = body.get("errors")

        if detail and title and detail.lower() != title.lower():
            return f"{title}: {detail}"
        if detail:
            return detail
        if message:
            return message
        if title:
            return title
        if error:
            return error
        if errors:
            return str(errors)
    return (fallback_text or "").strip()[:200]


def mask_secret_tail(secret: str) -> str:
    s = (secret or "").strip()
    if not s:
        return "Not Configured"
    if len(s) <= 4:
        return "Set (••••)"
    return f"Set (••••{s[-4:]})"


async def get_xrocket_settings(db: Database) -> dict[str, str]:
    """
    Resolve xRocket configuration from DB settings with optional .env fallback.
    DB values always take precedence when non-empty.
    """
    all_settings = await db.get_all_settings()
    api_key = (all_settings.get("xrocket_api_key") or "").strip() or os.getenv("XROCKET_API_KEY", "").strip()
    raw_base_url = (
        (all_settings.get("xrocket_api_base_url") or "").strip()
        or os.getenv("XROCKET_API_BASE_URL", "").strip()
        or DEFAULT_XROCKET_BASE_URL
    )
    base_url = _normalize_base_url(raw_base_url)
    webhook_secret = (
        (all_settings.get("xrocket_webhook_secret") or "").strip()
        or os.getenv("XROCKET_WEBHOOK_SECRET", "").strip()
    )
    payout_mode = (all_settings.get("xrocket_payout_mode") or "auto_guarded").strip().lower()
    if payout_mode not in ("auto_guarded", "manual_approve"):
        payout_mode = "auto_guarded"

    return {
        "enabled": str(all_settings.get("xrocket_enabled", "false")).strip().lower(),
        "api_key": api_key,
        "api_base_url": base_url,
        "webhook_secret": webhook_secret,
        "payout_mode": payout_mode,
        "asset": (all_settings.get("xrocket_asset") or "USDT").strip().upper() or "USDT",
        "min_withdraw": str(all_settings.get("xrocket_min_withdraw", "0.10")).strip() or "0.10",
        "max_auto_amount": str(all_settings.get("xrocket_max_auto_amount", "2.00")).strip() or "2.00",
        "fee_pct": str(all_settings.get("xrocket_fee_pct", "0")).strip() or "0",
        "fee_fixed": str(all_settings.get("xrocket_fee_fixed", "0")).strip() or "0",
        "require_organic": str(all_settings.get("xrocket_require_organic", "true")).strip().lower(),
    }


def should_auto_payout_xrocket(
    user: Mapping[str, Any],
    gross_amount: Decimal,
    settings: Mapping[str, str],
) -> tuple[bool, str]:
    """
    Determine whether an xRocket withdrawal qualifies for instant automatic payout.
    Anti-fraud guard: 'duplicate' accounts NEVER auto-payout when require_organic is ON.
    Returns (eligible, reason_if_not_eligible).
    """
    mode = str(settings.get("xrocket_payout_mode", "auto_guarded")).strip().lower()
    if mode != "auto_guarded":
        return False, "Manual Admin Approval mode is active"

    try:
        max_auto = Decimal(str(settings.get("xrocket_max_auto_amount", "2.00")).strip())
    except Exception:
        max_auto = Decimal("2.00")

    if gross_amount > max_auto:
        return False, f"Amount ${gross_amount:.2f} exceeds auto-payout cap (${max_auto:.2f})"

    require_organic = str(settings.get("xrocket_require_organic", "true")).strip().lower() == "true"
    trust_status = str(user.get("trust_status") or "organic").strip().lower()
    if require_organic and trust_status not in ("organic", "whitelisted"):
        return False, f"Account trust status is '{trust_status}' (Organic Auto Guard active)"

    return True, ""


def _parse_balances_payload(payload: Any) -> dict[str, float]:
    """Parse xRocket Pay API v1 /api/v1/balances payload (list, {items: [...]}, {balances: [...]}, etc.)."""
    balances: dict[str, float] = {}
    items: Any = payload
    if isinstance(payload, dict):
        if isinstance(payload.get("items"), list):
            items = payload["items"]
        elif isinstance(payload.get("balances"), list):
            items = payload["balances"]
        elif isinstance(payload.get("data"), (list, dict)):
            data = payload["data"]
            items = data.get("items", data.get("balances", data)) if isinstance(data, dict) else data

    if isinstance(items, list):
        for item in items:
            if not isinstance(item, dict):
                continue
            code = str(
                item.get("asset")
                or item.get("currency")
                or item.get("code")
                or item.get("symbol")
                or ""
            ).strip().upper()
            if not code:
                continue
            raw_val = item.get("available")
            if raw_val is None:
                raw_val = item.get("balance")
            if raw_val is None:
                raw_val = item.get("amount", 0)
            try:
                balances[code] = float(raw_val or 0)
            except (TypeError, ValueError):
                balances[code] = 0.0
    elif isinstance(items, dict):
        for k, v in items.items():
            if isinstance(v, (int, float, str)):
                try:
                    balances[str(k).strip().upper()] = float(v or 0)
                except (TypeError, ValueError):
                    pass

    return balances


async def check_xrocket_connection(db: Database) -> dict[str, Any]:
    """
    Verify xRocket Pay API v1 Bearer token and fetch live app info & asset balances:
      1) GET {base_url}/api/v1/app-info  (unwrapped JSON object)
      2) GET {base_url}/api/v1/balances  (list or {items: [...]})
    """
    cfg = await get_xrocket_settings(db)
    api_key = cfg["api_key"]
    base_url = _normalize_base_url(cfg["api_base_url"])

    if not api_key:
        return {"ok": False, "error": "xRocket API Key is not configured yet."}

    headers = _build_headers(api_key)
    app_info_url = f"{base_url}/api/v1/app-info"
    balances_url = f"{base_url}/api/v1/balances"

    try:
        async with httpx.AsyncClient(timeout=15.0) as client:
            # 1. Verify token & fetch app info
            try:
                app_resp = await client.get(app_info_url, headers=headers)
            except httpx.RequestError as exc:
                return {"ok": False, "error": _sanitize_error(f"Network error: {exc}", api_key)}

            try:
                app_body = app_resp.json()
            except Exception:
                app_body = {}

            if app_resp.status_code != 200:
                err_msg = _extract_error_message(app_body, app_resp.text)
                return {
                    "ok": False,
                    "error": _sanitize_error(f"HTTP {app_resp.status_code}: {err_msg}", api_key),
                }

            app_obj = (
                app_body.get("data")
                if isinstance(app_body, dict) and isinstance(app_body.get("data"), dict)
                else (app_body if isinstance(app_body, dict) else {})
            )
            app_name = str(
                app_obj.get("name")
                or app_obj.get("appName")
                or app_obj.get("title")
                or app_obj.get("id")
                or "xRocket App"
            ).strip()
            app_id = app_obj.get("id") or app_obj.get("appId")

            # 2. Fetch live balances
            balances: dict[str, float] = {}
            bal_body: Any = None
            try:
                bal_resp = await client.get(balances_url, headers=headers)
                try:
                    bal_body = bal_resp.json()
                except Exception:
                    bal_body = {}
                if bal_resp.status_code == 200:
                    balances = _parse_balances_payload(bal_body)
                else:
                    # Fallback if app-info included balances
                    balances = _parse_balances_payload(app_obj)
                    bal_err = _extract_error_message(bal_body, bal_resp.text)
                    logger.warning(
                        "xRocket /api/v1/balances returned HTTP %s: %s",
                        bal_resp.status_code,
                        _sanitize_error(bal_err, api_key),
                    )
            except httpx.RequestError as exc:
                logger.warning("xRocket /api/v1/balances network error: %s", exc)
                balances = _parse_balances_payload(app_obj)

            return {
                "ok": True,
                "app_name": app_name,
                "app_id": app_id,
                "balances": balances,
                "raw": {"app_info": app_body, "balances": bal_body},
            }
    except Exception as exc:
        return {"ok": False, "error": _sanitize_error(str(exc), api_key)}


def verify_xrocket_webhook_signature(
    raw_body: bytes,
    headers: Mapping[str, str],
    api_key: str,
    custom_secret: str = "",
) -> bool:
    """
    Verify xRocket Pay webhook HMAC-SHA256 signature using constant-time comparison.

    Supports:
      1) Current Pay API v1 (`Signature` + `Signature-Timestamp` [ms or s] + `Signature-Version`):
         HMAC-SHA256(webhook_secret, f"{raw_timestamp}.".encode("utf-8") + raw_body)
      2) Legacy Pay API (`Rocket-Pay-Signature` / `X-Rocket-Pay-Signature`):
         HMAC-SHA256(SHA256(api_key), raw_body)
    """
    if not raw_body:
        logger.warning("xRocket webhook verify failed: empty_body")
        return False

    lowered = {str(k).lower(): str(v).strip() for k, v in headers.items()}
    sig_hdr = lowered.get("signature", "").strip()
    ts_hdr = lowered.get("signature-timestamp", "").strip()
    sig_version = lowered.get("signature-version", "").strip() or "unspecified"
    legacy_sig = (
        lowered.get("rocket-pay-signature")
        or lowered.get("x-rocket-pay-signature")
        or ""
    ).strip()

    sig_header_names = sorted(
        k for k in lowered.keys() if "sign" in k or "rocket" in k or "timestamp" in k
    )

    if not sig_hdr and not legacy_sig:
        logger.warning(
            "xRocket webhook verify failed: missing_headers | headers_seen=%s",
            sig_header_names,
        )
        return False

    # Branch 1: Current xRocket Pay API v1 (Signature + Signature-Timestamp)
    if sig_hdr and ts_hdr:
        webhook_secret = (custom_secret or "").strip()
        if not webhook_secret:
            logger.warning(
                "xRocket webhook verify failed: empty_webhook_secret | headers_seen=%s | sig_version=%s",
                sig_header_names,
                sig_version,
            )
            return False

        try:
            ts_raw = int(ts_hdr)
        except ValueError:
            logger.warning(
                "xRocket webhook verify failed: invalid_timestamp | headers_seen=%s | sig_version=%s",
                sig_header_names,
                sig_version,
            )
            return False

        ts_seconds = ts_raw / 1000.0 if ts_raw > 10_000_000_000 else float(ts_raw)
        drift = abs(time.time() - ts_seconds)
        if drift > 600.0:
            logger.warning(
                "xRocket webhook verify failed: timestamp_drift_sec=%.1f | headers_seen=%s | sig_version=%s",
                drift,
                sig_header_names,
                sig_version,
            )
            return False

        provided_v1 = sig_hdr[7:].strip() if sig_hdr.lower().startswith("sha256=") else sig_hdr
        signed_payload = f"{ts_hdr}.".encode("utf-8") + raw_body
        expected_hex = hmac.new(
            webhook_secret.encode("utf-8"), signed_payload, hashlib.sha256
        ).hexdigest()
        if hmac.compare_digest(expected_hex.lower(), provided_v1.lower()):
            return True

        logger.warning(
            "xRocket webhook verify failed: hmac_mismatch | headers_seen=%s | sig_version=%s",
            sig_header_names,
            sig_version,
        )
        return False

    # Branch 2: Legacy Rocket-Pay-Signature fallback (or Signature without timestamp)
    legacy_provided = legacy_sig or sig_hdr
    if legacy_provided.lower().startswith("sha256="):
        legacy_provided = legacy_provided[7:].strip()
    provided_lower = legacy_provided.lower()

    candidate_keys: list[bytes] = []
    if (api_key or "").strip():
        candidate_keys.append(hashlib.sha256(api_key.strip().encode("utf-8")).digest())
    if (custom_secret or "").strip():
        candidate_keys.append(custom_secret.strip().encode("utf-8"))

    if not candidate_keys:
        logger.warning(
            "xRocket webhook verify failed: empty_api_key_and_secret | headers_seen=%s",
            sig_header_names,
        )
        return False

    for key_bytes in candidate_keys:
        expected = hmac.new(key_bytes, raw_body, hashlib.sha256).hexdigest().lower()
        if hmac.compare_digest(expected, provided_lower):
            return True

    logger.warning(
        "xRocket webhook verify failed: hmac_mismatch | headers_seen=%s | sig_version=%s",
        sig_header_names,
        sig_version,
    )
    return False


async def notify_user_xrocket_paid(
    db: Database,
    bot: Bot,
    wd: Mapping[str, Any],
) -> None:
    """Send Telegram HTML receipt, optional payout channel proof, and real-time WS update."""
    user_id = int(wd["user_id"])
    wd_id = int(wd["id"])
    gross = Decimal(wd["amount"])
    fee = Decimal(wd.get("fee_amount") or 0)
    net = Decimal(wd["net_amount"]) if wd.get("net_amount") is not None else (gross - fee)
    ext_id = (wd.get("external_payout_id") or wd.get("tx_hash") or "").strip()

    fee_line = f"{e('spark')} <b>Fee:</b> <code>${fee:.4f} USDT</code>\n" if fee > 0 else ""
    lines = [
        f"{e('success')} <b>Instant Payout Sent via xRocket!</b>\n",
        f"<blockquote>"
        f"{e('rocket')} <b>Method:</b> <b>xRocket Wallet (Instant)</b>\n"
        f"{e('usdt')} <b>Requested:</b> <code>${gross:.4f} USDT</code>\n"
        f"{fee_line}"
        f"{e('money_bag')} <b>Net Paid:</b> <code>${net:.4f} USDT</code>\n"
        f"{e('user')} <b>Recipient:</b> <code>Telegram ID {user_id}</code>",
    ]
    if ext_id:
        lines.append(f"\n{e('tx_hash')} <b>Payout Ref:</b> <code>{escape(ext_id)}</code>")
    lines.append("</blockquote>\n\nCheck your <b>@xRocket</b> wallet on Telegram!")

    try:
        await bot.send_message(
            chat_id=user_id,
            text="".join(lines),
            disable_web_page_preview=True,
        )
    except Exception as exc:
        logger.debug("Could not notify user %s about xRocket payout #%s: %s", user_id, wd_id, exc)

    try:
        await post_payout_proof(
            bot=bot,
            db=db,
            user_id=user_id,
            amount=net,
            wallet=str(user_id),
            tx_hash=ext_id or None,
            payment_method="xrocket",
        )
    except Exception as exc:
        logger.debug("Could not post xRocket payout proof for #%s: %s", wd_id, exc)

    try:
        await publish_user_event(
            user_id,
            "withdrawal_updated",
            {
                "id": wd_id,
                "status": "paid",
                "payment_method": "xrocket",
                "tx_hash": ext_id or None,
            },
        )
    except Exception as exc:
        logger.debug("Could not publish withdrawal_updated for #%s: %s", wd_id, exc)


async def notify_user_xrocket_refunded(
    bot: Bot,
    wd: Mapping[str, Any],
    reason: Optional[str] = None,
) -> None:
    """Notify user that an xRocket payout failed/cancelled and their USDT was refunded."""
    user_id = int(wd["user_id"])
    wd_id = int(wd["id"])
    gross = Decimal(wd["amount"])
    new_balance = Decimal(wd.get("new_balance", 0))

    reason_line = f"\n<b>Reason:</b> {escape(reason)}" if reason else ""
    try:
        await bot.send_message(
            chat_id=user_id,
            text=(
                f"{e('warning')} <b>xRocket Payout #{wd_id} Refunded</b>\n\n"
                f"<blockquote>"
                f"{e('usdt')} <b>Refunded:</b> <code>${gross:.4f} USDT</code>\n"
                f"{e('money_bag')} <b>New Balance:</b> <code>${new_balance:.4f} USDT</code>"
                f"{reason_line}"
                f"</blockquote>\n\n"
                f"Your full balance has been safely restored."
            ),
            disable_web_page_preview=True,
        )
    except Exception as exc:
        logger.debug("Could not notify user %s about xRocket refund #%s: %s", user_id, wd_id, exc)

    try:
        await publish_user_event(
            user_id,
            "withdrawal_updated",
            {
                "id": wd_id,
                "status": "rejected",
                "payment_method": "xrocket",
                "balance": float(new_balance),
            },
        )
        await publish_user_event(
            user_id,
            "balance_updated",
            {
                "balance": float(new_balance),
                "reason": "withdrawal_refunded",
                "amount": float(gross),
            },
        )
    except Exception as exc:
        logger.debug("Could not publish xRocket refund events for #%s: %s", wd_id, exc)


async def _notify_admins_auto_payout_fallback(
    bot: Bot,
    wd: Mapping[str, Any],
    reason: str,
) -> None:
    wd_id = int(wd["id"])
    user_id = int(wd["user_id"])
    gross = Decimal(wd["amount"])
    fee = Decimal(wd.get("fee_amount") or 0)
    net = Decimal(wd["net_amount"]) if wd.get("net_amount") is not None else (gross - fee)
    uname = f"@{wd['username']}" if wd.get("username") else "N/A"
    trust = str(wd.get("trust_status") or "organic")

    text = (
        f"⚠️ <b>xRocket Auto-Payout #{wd_id} queued for manual review</b>\n\n"
        f"<blockquote>"
        f"{e('user')} <b>User:</b> {escape(wd.get('full_name') or 'User')} ({escape(uname)})\n"
        f"<b>User ID:</b> <code>{user_id}</code> | <b>Trust:</b> <code>{escape(trust)}</code>\n"
        f"{e('money_bag')} <b>Net Amount:</b> <code>${net:.4f} USDT</code> (Gross: <code>${gross:.4f}</code>)\n"
        f"{e('warning')} <b>Reason:</b> <code>{escape(reason)}</code>"
        f"</blockquote>\n\n"
        f"User funds are safely held in <b>pending</b> status."
    )
    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                btn(
                    "Pay Now via xRocket ⚡",
                    callback_data=f"wd_xrocket_pay:{wd_id}",
                    style="success",
                    emoji_key="rocket",
                )
            ],
            [
                btn(
                    "Manual Paid",
                    callback_data=f"wd_approve_notx:{wd_id}",
                    style="primary",
                    emoji_key="success",
                ),
                btn(
                    "Reject & Refund",
                    callback_data=f"wd_reject:{wd_id}",
                    style="danger",
                    emoji_key="error",
                ),
            ],
        ]
    )
    for admin_id in config.admin_ids:
        try:
            await bot.send_message(
                chat_id=admin_id,
                text=text,
                reply_markup=kb,
                disable_web_page_preview=True,
            )
        except Exception as exc:
            logger.warning("Could not alert admin %s for xRocket fallback #%s: %s", admin_id, wd_id, exc)


async def execute_xrocket_payout(
    db: Database,
    bot: Bot,
    withdrawal_id: int,
    force_admin: bool = False,
    admin_id: Optional[int] = None,
    admin_name: Optional[str] = None,
) -> dict[str, Any]:
    """
    Execute an idempotent xRocket Pay API payout for a withdrawal row.
    Protected by db.acquire_lock(f"xrocket_wd:{withdrawal_id}", ttl=30) + clientPayoutId.
    """
    lock_key = f"xrocket_wd:{withdrawal_id}"
    acquired = await db.acquire_lock(lock_key, ttl=30)
    if not acquired:
        return {
            "ok": False,
            "status": "locked",
            "error": "Payout is already being processed. Please wait a moment.",
        }

    try:
        wd = await db.get_withdrawal_by_id(withdrawal_id)
        if not wd:
            return {"ok": False, "status": "not_found", "error": f"Withdrawal #{withdrawal_id} not found."}

        current_status = str(wd.get("status") or "").lower()
        if current_status in ("paid", "approved"):
            return {
                "ok": True,
                "already_processed": True,
                "status": current_status,
                "external_payout_id": wd.get("external_payout_id") or wd.get("tx_hash"),
                "client_payout_id": wd.get("client_payout_id"),
            }
        if current_status == "processing":
            return {
                "ok": True,
                "already_processed": True,
                "status": "processing",
                "external_payout_id": wd.get("external_payout_id"),
                "client_payout_id": wd.get("client_payout_id"),
            }
        if current_status == "rejected":
            return {
                "ok": False,
                "status": "rejected",
                "error": "This withdrawal was already rejected and refunded.",
            }

        cfg = await get_xrocket_settings(db)
        api_key = cfg["api_key"]
        base_url = _normalize_base_url(cfg["api_base_url"])
        asset = cfg["asset"]

        if not api_key:
            err = "xRocket API Key is not configured."
            await db.record_withdrawal_provider_error(withdrawal_id, err, provider_status="config_error")
            if not force_admin:
                await _notify_admins_auto_payout_fallback(bot, wd, err)
            return {"ok": False, "status": "pending", "error": err}

        client_payout_id = (wd.get("client_payout_id") or "").strip() or f"tm_wd_{withdrawal_id}"
        gross = Decimal(wd["gross_amount"] if wd.get("gross_amount") is not None else wd["amount"])
        fee = Decimal(wd.get("fee_amount") or 0)
        net = Decimal(wd["net_amount"]) if wd.get("net_amount") is not None else (gross - fee)
        if net <= 0:
            err = "Net payout amount must be greater than $0.00."
            await db.record_withdrawal_provider_error(withdrawal_id, err, provider_status="invalid_amount")
            return {"ok": False, "status": "pending", "error": err}
        amount_str = f"{float(net):.6f}".rstrip("0").rstrip(".") or "0"

        audit_by = admin_id if force_admin else 0
        audit_name = (admin_name or f"Admin #{admin_id}") if force_admin else "Auto-System"
        audit_mode = "admin_xrocket" if force_admin else "auto_xrocket"

        payload = {
            "clientPayoutId": client_payout_id,
            "target": str(wd["user_id"]),
            "targetType": "telegram_user_id",
            "asset": asset,
            "amount": amount_str,
            "description": f"Task Mine Payout #{withdrawal_id}",
        }

        url = f"{base_url}/api/v1/payouts"
        try:
            async with httpx.AsyncClient(timeout=20.0) as client:
                resp = await client.post(
                    url,
                    headers=_build_headers(api_key),
                    json=payload,
                )
        except httpx.RequestError as exc:
            err = _sanitize_error(f"Network error contacting xRocket: {exc}", api_key)
            await db.record_withdrawal_provider_error(withdrawal_id, err, provider_status="network_error")
            if not force_admin:
                await _notify_admins_auto_payout_fallback(bot, wd, err)
            return {"ok": False, "status": "pending", "error": err}

        try:
            body = resp.json()
        except Exception:
            body = {}

        if resp.status_code in (200, 201) and (
            not isinstance(body, dict) or body.get("success", True) is not False
        ):
            data = (
                body.get("data")
                if isinstance(body, dict) and isinstance(body.get("data"), dict)
                else (body if isinstance(body, dict) else {})
            )

            raw_status = str(data.get("status") or "").strip().lower()
            ext_id = str(
                data.get("payoutId")
                or data.get("id")
                or data.get("transferId")
                or data.get("reference")
                or ""
            ).strip() or None

            if raw_status in PROCESSING_STATUSES:
                await db.mark_withdrawal_processing(
                    wd_id=withdrawal_id,
                    provider="xrocket",
                    external_payout_id=ext_id,
                    client_payout_id=client_payout_id,
                    provider_status=raw_status or "processing",
                )
                try:
                    await publish_user_event(
                        int(wd["user_id"]),
                        "withdrawal_updated",
                        {
                            "id": withdrawal_id,
                            "status": "processing",
                            "payment_method": "xrocket",
                            "tx_hash": ext_id,
                        },
                    )
                except Exception:
                    pass
                return {
                    "ok": True,
                    "status": "processing",
                    "external_payout_id": ext_id,
                    "client_payout_id": client_payout_id,
                    "provider_status": raw_status or "processing",
                }

            if raw_status in FAILED_STATUSES:
                err_reason = _sanitize_error(
                    _extract_error_message(data, f"Payout returned status '{raw_status}'"),
                    api_key,
                )
                await db.record_withdrawal_provider_error(
                    withdrawal_id, err_reason, provider_status=raw_status
                )
                if not force_admin:
                    await _notify_admins_auto_payout_fallback(bot, wd, err_reason)
                return {"ok": False, "status": "pending", "error": err_reason}

            # Immediate success (status in SUCCESS_STATUSES or HTTP 200/201 success payload)
            updated = await db.mark_withdrawal_paid_atomic(
                wd_id=withdrawal_id,
                provider="xrocket",
                external_payout_id=ext_id,
                client_payout_id=client_payout_id,
                provider_status=raw_status or "succeeded",
                processed_by=audit_by,
                processed_by_name=audit_name,
                processed_mode=audit_mode,
            )
            if updated:
                await notify_user_xrocket_paid(db, bot, updated)
            return {
                "ok": True,
                "status": "paid",
                "external_payout_id": ext_id,
                "client_payout_id": client_payout_id,
                "provider_status": raw_status or "succeeded",
            }

        # Non-2xx or RFC 9457 error path
        err_detail = _extract_error_message(body, resp.text)
        err = _sanitize_error(f"xRocket HTTP {resp.status_code}: {err_detail}", api_key)

        await db.record_withdrawal_provider_error(
            withdrawal_id,
            err,
            provider_status=f"http_{resp.status_code}",
            keep_status="pending",
        )
        if not force_admin:
            await _notify_admins_auto_payout_fallback(bot, wd, err)
        return {"ok": False, "status": "pending", "error": err}
    finally:
        await db.release_lock(lock_key)


# =============================================================================
# Phase F-2: Client Order xRocket Deposit Invoices (Pay API v1)
# =============================================================================

INVOICE_PAID_STATUSES = {"paid", "succeeded", "completed", "success", "done"}
INVOICE_EXPIRED_STATUSES = {"expired", "cancelled", "canceled", "failed"}


def _format_decimal_str(val: Decimal) -> str:
    s = f"{Decimal(val):.6f}".rstrip("0").rstrip(".")
    return s if s else "0"


def _extract_invoice_pay_url(data: Mapping[str, Any]) -> str:
    links = data.get("links")
    if isinstance(links, dict):
        for k in ("telegramBotLink", "telegramAppLink", "webLink", "botLink", "url"):
            v = str(links.get(k) or "").strip()
            if v:
                return v
    for k in ("telegramBotLink", "botInvoiceUrl", "payUrl", "link", "url"):
        v = str(data.get(k) or "").strip()
        if v:
            return v
    return ""


async def get_order_deposit_config(db: Database) -> dict[str, Any]:
    """Return parsed Phase F-2 client deposit configuration from DB settings."""
    all_settings = await db.get_all_settings()
    xr_cfg = await get_xrocket_settings(db)
    enabled = (
        str(all_settings.get("order_xrocket_deposit_enabled", "true")).strip().lower() == "true"
        and bool(xr_cfg["api_key"])
    )
    try:
        min_usdt = float(Decimal(str(all_settings.get("order_min_deposit_usdt", "2.00")).strip()))
    except Exception:
        min_usdt = 2.0
    try:
        max_usdt = float(Decimal(str(all_settings.get("order_max_deposit_usdt", "500.00")).strip()))
    except Exception:
        max_usdt = 500.0
    try:
        bonus_pct = float(Decimal(str(all_settings.get("order_deposit_bonus_pct", "0")).strip()))
    except Exception:
        bonus_pct = 0.0
    try:
        expiry_minutes = int(str(all_settings.get("order_invoice_expiry_minutes", "60")).strip())
    except Exception:
        expiry_minutes = 60

    raw_presets = str(all_settings.get("order_deposit_presets_csv", "5,10,25,50,100")).strip()
    presets: list[float] = []
    for part in raw_presets.split(","):
        part = part.strip()
        if not part:
            continue
        try:
            v = float(part)
            if v > 0:
                presets.append(v)
        except ValueError:
            pass
    if not presets:
        presets = [5.0, 10.0, 25.0, 50.0, 100.0]

    return {
        "enabled": enabled,
        "min_usdt": max(0.1, min_usdt),
        "max_usdt": max(min_usdt, max_usdt),
        "presets": presets,
        "bonus_pct": max(0.0, min(100.0, bonus_pct)),
        "expiry_minutes": max(5, min(1440, expiry_minutes)),
        "asset": xr_cfg["asset"] or "USDT",
    }


async def create_xrocket_deposit_invoice(
    db: Database,
    client_user_id: int,
    username: Optional[str],
    amount_usdt: Decimal,
    base_url: str = "",
) -> dict[str, Any]:
    """
    Create an xRocket Pay API v1 invoice (POST /api/v1/invoices) for a @TaskMineOrderBot client
    and persist it in order_deposit_invoices.
    """
    all_settings = await db.get_all_settings()
    xr_cfg = await get_xrocket_settings(db)

    if str(all_settings.get("order_xrocket_deposit_enabled", "true")).strip().lower() != "true":
        return {"ok": False, "error": "xRocket deposits are currently paused by admin."}

    api_key = xr_cfg["api_key"]
    if not api_key:
        return {"ok": False, "error": "xRocket API Key is not configured yet."}

    dep_cfg = await get_order_deposit_config(db)
    amount = Decimal(amount_usdt).quantize(Decimal("0.01"))
    min_dep = Decimal(str(dep_cfg["min_usdt"]))
    max_dep = Decimal(str(dep_cfg["max_usdt"]))

    if amount < min_dep:
        return {"ok": False, "error": f"Minimum deposit is ${min_dep:.2f} USDT."}
    if amount > max_dep:
        return {"ok": False, "error": f"Maximum deposit is ${max_dep:.2f} USDT."}

    asset = xr_cfg["asset"] or "USDT"
    api_base_url = _normalize_base_url(xr_cfg["api_base_url"])
    expiry_minutes = max(5, min(int(dep_cfg["expiry_minutes"]), 1440))
    expires_in_ms = max(300_000, min(expiry_minutes * 60 * 1000, 86_400_000))
    expires_at = datetime.now(timezone.utc) + timedelta(minutes=expiry_minutes)

    client_invoice_id = f"tm_dep_{int(client_user_id)}_{secrets.token_hex(5)}"
    price_amount_str = _format_decimal_str(amount)
    desc_clean = f"Task Mine Top-Up {price_amount_str} {asset}"[:120]

    payload: dict[str, Any] = {
        "priceAmount": price_amount_str,
        "priceCurrency": asset,
        "payCurrencies": [asset],
        "clientInvoiceId": client_invoice_id,
        "description": desc_clean,
        "expiresIn": expires_in_ms,
    }
    clean_base = (base_url or "").strip().rstrip("/")
    if clean_base.startswith("https://"):
        payload["callback"] = {
            "callbackUrl": f"{clean_base}/webhook/xrocket",
        }

    endpoint = f"{api_base_url}/api/v1/invoices"
    headers = _build_headers(api_key)

    try:
        async with httpx.AsyncClient(timeout=20.0) as client:
            resp = await client.post(endpoint, headers=headers, json=payload)
    except httpx.RequestError as exc:
        err = _sanitize_error(f"Network error contacting xRocket: {exc}", api_key)
        logger.warning("xRocket create invoice network error for client %s: %s", client_user_id, err)
        return {"ok": False, "error": err}

    try:
        body = resp.json()
    except Exception:
        body = {}

    if resp.status_code not in (200, 201):
        if 400 <= resp.status_code < 500:
            logger.error(
                "xRocket create invoice HTTP %s for client %s | raw_body=%s",
                resp.status_code,
                client_user_id,
                _sanitize_error(resp.text or "", api_key)[:2000],
            )
        err_detail = _extract_error_message(body, resp.text)
        err = _sanitize_error(f"xRocket HTTP {resp.status_code}: {err_detail}", api_key)
        logger.warning("xRocket create invoice failed for client %s: %s", client_user_id, err)
        return {"ok": False, "error": err}

    data = (
        body.get("data")
        if isinstance(body, dict) and isinstance(body.get("data"), dict)
        else (body if isinstance(body, dict) else {})
    )
    ext_id = str(data.get("id") or data.get("invoiceId") or "").strip() or None
    pay_url = _extract_invoice_pay_url(data)
    if not pay_url:
        return {"ok": False, "error": "xRocket did not return a payment link."}

    bonus_pct = Decimal(str(dep_cfg["bonus_pct"]))
    expected_bonus = (amount * bonus_pct / Decimal("100")).quantize(Decimal("0.0001"))

    assert db.pool is not None
    row = await db.pool.fetchrow(
        """
        INSERT INTO order_deposit_invoices
            (client_invoice_id, external_invoice_id, client_user_id, amount_usdt,
             bonus_usdt, currency, payment_link, status, expires_at)
        VALUES ($1, $2, $3, $4, $5, $6, $7, 'active', $8)
        RETURNING *
        """,
        client_invoice_id,
        ext_id,
        int(client_user_id),
        amount,
        expected_bonus,
        asset,
        pay_url,
        expires_at,
    )
    inv = dict(row)
    return {
        "ok": True,
        "invoice": {
            "id": int(inv["id"]),
            "client_invoice_id": inv["client_invoice_id"],
            "external_invoice_id": inv.get("external_invoice_id"),
            "amount_usdt": float(inv["amount_usdt"]),
            "bonus_usdt": float(inv.get("bonus_usdt") or 0),
            "asset": inv.get("currency") or asset,
            "currency": inv.get("currency") or asset,
            "pay_url": inv.get("payment_link") or pay_url,
            "payment_link": inv.get("payment_link") or pay_url,
            "status": inv["status"],
            "expires_at": inv["expires_at"].isoformat() if inv.get("expires_at") else None,
            "created_at": inv["created_at"].isoformat() if inv.get("created_at") else None,
        },
    }


async def mark_deposit_invoice_status(
    db: Database,
    new_status: str,
    client_invoice_id: Optional[str] = None,
    external_invoice_id: Optional[str] = None,
) -> bool:
    """Update an active deposit invoice to 'expired' or 'cancelled'."""
    assert db.pool is not None
    if not client_invoice_id and not external_invoice_id:
        return False
    res = await db.pool.execute(
        """
        UPDATE order_deposit_invoices
        SET status = $1
        WHERE status = 'active'
          AND (
              ($2::TEXT IS NOT NULL AND client_invoice_id = $2)
              OR ($3::TEXT IS NOT NULL AND external_invoice_id = $3)
          )
        """,
        str(new_status).strip().lower(),
        client_invoice_id,
        external_invoice_id,
    )
    return not res.endswith("0")


async def credit_paid_deposit_invoice(
    db: Database,
    order_bot: Optional[Bot],
    main_bot: Optional[Bot],
    client_invoice_id: Optional[str] = None,
    external_invoice_id: Optional[str] = None,
    webhook_event_id: Optional[str] = None,
) -> dict[str, Any]:
    """
    Atomically credit a paid xRocket client deposit invoice to order_clients.deposit_balance.
    Protected by db.acquire_lock + SELECT ... FOR UPDATE so duplicate webhooks or manual checks
    can NEVER double-credit.
    """
    if not client_invoice_id and not external_invoice_id:
        return {"ok": False, "error": "missing_invoice_identifier"}

    lock_key = f"xrocket_dep:{client_invoice_id or external_invoice_id}"
    acquired = await db.acquire_lock(lock_key, ttl=20)
    if not acquired:
        return {"ok": False, "error": "locked", "message": "Deposit is already being processed."}

    try:
        all_settings = await db.get_all_settings()
        try:
            bonus_pct = Decimal(str(all_settings.get("order_deposit_bonus_pct", "0")).strip())
            if bonus_pct < 0:
                bonus_pct = Decimal("0")
        except Exception:
            bonus_pct = Decimal("0")

        assert db.pool is not None
        async with db.pool.acquire() as conn:
            async with conn.transaction():
                inv = await conn.fetchrow(
                    """
                    SELECT * FROM order_deposit_invoices
                    WHERE ($1::TEXT IS NOT NULL AND client_invoice_id = $1)
                       OR ($2::TEXT IS NOT NULL AND external_invoice_id = $2)
                    FOR UPDATE
                    """,
                    client_invoice_id,
                    external_invoice_id,
                )
                if not inv:
                    return {"ok": False, "error": "invoice_not_found"}

                if str(inv["status"] or "").lower() == "paid":
                    bal = await conn.fetchval(
                        "SELECT COALESCE(deposit_balance, 0) FROM order_clients WHERE user_id = $1",
                        int(inv["client_user_id"]),
                    )
                    return {
                        "ok": True,
                        "already_credited": True,
                        "invoice_id": int(inv["id"]),
                        "client_user_id": int(inv["client_user_id"]),
                        "amount_usdt": float(inv["amount_usdt"] or 0),
                        "bonus_usdt": float(inv.get("bonus_usdt") or 0),
                        "new_balance": float(bal or 0),
                    }

                client_user_id = int(inv["client_user_id"])
                amount = Decimal(inv["amount_usdt"] or 0).quantize(Decimal("0.0001"))
                # Use stored bonus_usdt if already locked at creation time, else compute from current setting
                stored_bonus = Decimal(inv.get("bonus_usdt") or 0).quantize(Decimal("0.0001"))
                computed_bonus = (amount * bonus_pct / Decimal("100")).quantize(Decimal("0.0001"))
                bonus = stored_bonus if stored_bonus > 0 else computed_bonus
                total_credit = (amount + bonus).quantize(Decimal("0.0001"))

                await conn.execute(
                    """
                    INSERT INTO order_clients (user_id, deposit_balance, total_deposited)
                    VALUES ($1, 0, 0)
                    ON CONFLICT (user_id) DO NOTHING
                    """,
                    client_user_id,
                )
                client_row = await conn.fetchrow(
                    """
                    SELECT user_id, username, COALESCE(deposit_balance, 0) AS deposit_balance
                    FROM order_clients
                    WHERE user_id = $1
                    FOR UPDATE
                    """,
                    client_user_id,
                )
                prev_bal = Decimal((client_row["deposit_balance"] if client_row else 0) or 0).quantize(
                    Decimal("0.0001")
                )
                bal_after_principal = (prev_bal + amount).quantize(Decimal("0.0001"))
                new_bal = (prev_bal + total_credit).quantize(Decimal("0.0001"))

                await conn.execute(
                    """
                    UPDATE order_clients
                    SET deposit_balance = $2,
                        total_deposited = COALESCE(total_deposited, 0) + $3,
                        updated_at = NOW()
                    WHERE user_id = $1
                    """,
                    client_user_id,
                    new_bal,
                    amount,
                )

                ref_id = str(inv["client_invoice_id"])
                await conn.execute(
                    """
                    INSERT INTO order_balance_transactions
                        (client_user_id, tx_type, amount_usdt, balance_after, reference_id, note)
                    VALUES ($1, 'deposit_xrocket', $2, $3, $4, $5)
                    """,
                    client_user_id,
                    amount,
                    bal_after_principal,
                    ref_id,
                    f"xRocket instant top-up (${amount:.2f} USDT)",
                )
                if bonus > 0:
                    await conn.execute(
                        """
                        INSERT INTO order_balance_transactions
                            (client_user_id, tx_type, amount_usdt, balance_after, reference_id, note)
                        VALUES ($1, 'deposit_bonus', $2, $3, $4, $5)
                        """,
                        client_user_id,
                        bonus,
                        new_bal,
                        ref_id,
                        f"Deposit bonus (+${bonus:.2f} USDT)",
                    )

                await conn.execute(
                    """
                    UPDATE order_deposit_invoices
                    SET status = 'paid',
                        bonus_usdt = $2,
                        webhook_event_id = COALESCE(webhook_event_id, $3),
                        paid_at = NOW()
                    WHERE id = $1
                    """,
                    int(inv["id"]),
                    bonus,
                    str(webhook_event_id) if webhook_event_id else None,
                )

        # Post-commit notifications
        client_username = (client_row["username"] if client_row else None) or None
        bonus_line = (
            f"\n{e('spark')} <b>Deposit Bonus:</b> <code>+${bonus:.2f} USDT</code>"
            if bonus > 0
            else ""
        )
        notify_bot = order_bot or main_bot
        if notify_bot:
            try:
                await notify_bot.send_message(
                    chat_id=client_user_id,
                    text=(
                        f"{e('success')} <b>Deposit Credited Instantly!</b>\n\n"
                        f"<blockquote>"
                        f"{e('rocket')} <b>Method:</b> xRocket Pay\n"
                        f"{e('usdt')} <b>Deposited:</b> <code>${amount:.2f} USDT</code>"
                        f"{bonus_line}\n"
                        f"{e('money_bag')} <b>New Balance:</b> <code>${new_bal:.2f} USDT</code>\n"
                        f"{e('tx_hash')} <b>Ref:</b> <code>{escape(str(inv['client_invoice_id']))}</code>"
                        f"</blockquote>\n\n"
                        f"You can now pay for any campaign order in <b>1 tap</b> with your Deposit Balance!"
                    ),
                    disable_web_page_preview=True,
                )
            except Exception as exc:
                logger.debug("Could not notify client %s about xRocket deposit: %s", client_user_id, exc)

        if main_bot:
            who = f"@{client_username}" if client_username else f"ID <code>{client_user_id}</code>"
            for admin_id in config.admin_ids:
                try:
                    await main_bot.send_message(
                        chat_id=admin_id,
                        text=(
                            f"{e('rocket')} <b>Client Deposit Received (xRocket)</b>\n\n"
                            f"<blockquote>"
                            f"{e('user')} <b>Client:</b> {escape(who)} (<code>{client_user_id}</code>)\n"
                            f"{e('usdt')} <b>Amount:</b> <code>${amount:.2f} USDT</code>"
                            f"{bonus_line}\n"
                            f"{e('money_bag')} <b>New Balance:</b> <code>${new_bal:.2f} USDT</code>\n"
                            f"{e('tx_hash')} <b>Invoice:</b> <code>{escape(str(inv['client_invoice_id']))}</code>"
                            f"</blockquote>"
                        ),
                        disable_web_page_preview=True,
                    )
                except Exception as exc:
                    logger.debug("Could not alert admin %s about client deposit: %s", admin_id, exc)

        return {
            "ok": True,
            "already_credited": False,
            "invoice_id": int(inv["id"]),
            "client_user_id": client_user_id,
            "amount_usdt": float(amount),
            "bonus_usdt": float(bonus),
            "new_balance": float(new_bal),
        }
    finally:
        await db.release_lock(lock_key)


async def verify_deposit_invoice_live(
    db: Database,
    order_bot: Optional[Bot],
    main_bot: Optional[Bot],
    invoice_id: int,
    client_user_id: int,
) -> dict[str, Any]:
    """
    Manual 'I Paid — Check Status' fallback: queries xRocket Pay API v1 for invoice payment status
    and atomically credits the client balance if paid.
    """
    inv = await db.get_order_deposit_invoice(int(invoice_id), int(client_user_id))
    if not inv:
        return {"ok": False, "error": "Invoice not found."}

    if str(inv["status"] or "").lower() == "paid":
        client_row = await db.get_order_client(int(client_user_id))
        return {
            "ok": True,
            "status": "paid",
            "credited": True,
            "already_credited": True,
            "amount_usdt": float(inv["amount_usdt"] or 0),
            "bonus_usdt": float(inv.get("bonus_usdt") or 0),
            "new_balance": float((client_row or {}).get("deposit_balance") or 0),
        }

    xr_cfg = await get_xrocket_settings(db)
    api_key = xr_cfg["api_key"]
    if not api_key:
        return {"ok": False, "error": "xRocket API Key is not configured."}

    api_base_url = _normalize_base_url(xr_cfg["api_base_url"])
    headers = _build_headers(api_key)
    client_invoice_id = str(inv["client_invoice_id"])
    ext_id = inv.get("external_invoice_id")

    is_paid = False
    is_expired = False

    try:
        async with httpx.AsyncClient(timeout=15.0) as client:
            # 1) Query invoice payments by clientInvoiceId
            pay_url = f"{api_base_url}/api/v1/invoice/payments"
            resp = await client.get(
                pay_url,
                headers=headers,
                params={"clientInvoiceId": client_invoice_id},
            )
            if resp.status_code == 200:
                body = resp.json()
                items = (
                    body.get("items")
                    if isinstance(body, dict) and isinstance(body.get("items"), list)
                    else (
                        body.get("data")
                        if isinstance(body, dict) and isinstance(body.get("data"), list)
                        else (body if isinstance(body, list) else [])
                    )
                )
                for item in items:
                    if not isinstance(item, dict):
                        continue
                    st = str(item.get("status") or item.get("state") or "").strip().lower()
                    if st in INVOICE_PAID_STATUSES or item.get("paidAt"):
                        is_paid = True
                        break

            # 2) Fallback: check invoice resource directly by external_invoice_id
            if not is_paid and ext_id:
                inv_resp = await client.get(
                    f"{api_base_url}/api/v1/invoices/{ext_id}",
                    headers=headers,
                )
                if inv_resp.status_code == 200:
                    ibody = inv_resp.json()
                    idata = (
                        ibody.get("data")
                        if isinstance(ibody, dict) and isinstance(ibody.get("data"), dict)
                        else (ibody if isinstance(ibody, dict) else {})
                    )
                    ist = str(idata.get("status") or "").strip().lower()
                    if ist in INVOICE_PAID_STATUSES or int(idata.get("paymentsCount") or 0) > 0:
                        is_paid = True
                    elif ist in INVOICE_EXPIRED_STATUSES:
                        is_expired = True
    except httpx.RequestError as exc:
        return {"ok": False, "error": _sanitize_error(f"Network error: {exc}", api_key)}
    except Exception as exc:
        logger.warning("verify_deposit_invoice_live error for invoice #%s: %s", invoice_id, exc)
        return {"ok": False, "error": "Could not verify invoice status right now."}

    if is_paid:
        res = await credit_paid_deposit_invoice(
            db=db,
            order_bot=order_bot,
            main_bot=main_bot,
            client_invoice_id=client_invoice_id,
            external_invoice_id=ext_id,
        )
        if res.get("ok"):
            return {
                "ok": True,
                "status": "paid",
                "credited": True,
                "already_credited": bool(res.get("already_credited")),
                "amount_usdt": res.get("amount_usdt", float(inv["amount_usdt"] or 0)),
                "bonus_usdt": res.get("bonus_usdt", 0.0),
                "new_balance": res.get("new_balance", 0.0),
            }
        return {"ok": False, "error": res.get("message") or res.get("error") or "Credit failed."}

    if is_expired or (
        inv.get("expires_at") and inv["expires_at"] < datetime.now(timezone.utc)
    ):
        await mark_deposit_invoice_status(
            db, "expired", client_invoice_id=client_invoice_id, external_invoice_id=ext_id
        )
        return {
            "ok": True,
            "status": "expired",
            "credited": False,
            "message": "This invoice has expired. Please create a new top-up invoice.",
        }

    return {
        "ok": True,
        "status": "active",
        "credited": False,
        "message": "Payment not received yet. Complete payment in @xRocket and tap Check Status again.",
    }

