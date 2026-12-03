import hashlib
import hmac
import logging
import os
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
from realtime import publish_user_event

logger = logging.getLogger(__name__)

DEFAULT_XROCKET_BASE_URL = "https://pay.api.xrocket.exchange"

SUCCESS_STATUSES = {"succeeded", "paid", "completed", "done", "success"}
PROCESSING_STATUSES = {"pending", "processing", "created", "in_progress", "queued"}
FAILED_STATUSES = {"failed", "cancelled", "canceled", "rejected", "error"}


def _build_headers(api_key: str) -> dict[str, str]:
    return {
        "Rocket-Pay-Key": api_key.strip(),
        "Content-Type": "application/json",
        "Accept": "application/json",
    }


def _sanitize_error(raw_error: str, api_key: str = "") -> str:
    msg = str(raw_error or "Unknown xRocket API error").strip()
    if api_key and api_key in msg:
        msg = msg.replace(api_key, "***")
    if len(msg) > 280:
        msg = msg[:277] + "..."
    return msg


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
    base_url = (
        (all_settings.get("xrocket_api_base_url") or "").strip()
        or os.getenv("XROCKET_API_BASE_URL", "").strip()
        or DEFAULT_XROCKET_BASE_URL
    ).rstrip("/")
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


def _extract_app_info(payload: Any) -> tuple[str, dict[str, float]]:
    """Extract (app_name, balances_dict) from xRocket /api/v1/app or /app/info response."""
    data = payload.get("data", payload) if isinstance(payload, dict) else {}
    if not isinstance(data, dict):
        data = {}

    app_name = str(
        data.get("name")
        or data.get("appName")
        or data.get("title")
        or "xRocket App"
    ).strip()

    balances: dict[str, float] = {}
    raw_balances = data.get("balances") or data.get("assets") or []
    if isinstance(raw_balances, list):
        for item in raw_balances:
            if not isinstance(item, dict):
                continue
            code = str(
                item.get("currency")
                or item.get("asset")
                or item.get("code")
                or item.get("symbol")
                or ""
            ).strip().upper()
            if not code:
                continue
            raw_val = item.get("balance", item.get("available", item.get("amount", 0)))
            try:
                balances[code] = float(raw_val or 0)
            except (TypeError, ValueError):
                balances[code] = 0.0
    elif isinstance(raw_balances, dict):
        for k, v in raw_balances.items():
            try:
                balances[str(k).strip().upper()] = float(v or 0)
            except (TypeError, ValueError):
                balances[str(k).strip().upper()] = 0.0

    return app_name, balances


async def check_xrocket_connection(db: Database) -> dict[str, Any]:
    """
    Verify xRocket Pay API credentials and fetch live app name & asset balances.
    Tries GET {base_url}/api/v1/app first, falling back to GET {base_url}/app/info.
    """
    cfg = await get_xrocket_settings(db)
    api_key = cfg["api_key"]
    base_url = cfg["api_base_url"]

    if not api_key:
        return {"ok": False, "error": "xRocket API Key is not configured yet."}

    endpoints = [f"{base_url}/api/v1/app", f"{base_url}/app/info"]
    last_error = "Could not connect to xRocket Pay API."

    try:
        async with httpx.AsyncClient(timeout=15.0) as client:
            for url in endpoints:
                try:
                    resp = await client.get(url, headers=_build_headers(api_key))
                except httpx.RequestError as exc:
                    last_error = _sanitize_error(f"Network error: {exc}", api_key)
                    continue

                if resp.status_code == 404:
                    last_error = f"Endpoint not found ({resp.status_code})"
                    continue

                try:
                    body = resp.json()
                except Exception:
                    body = {"raw_text": resp.text[:300]}

                if resp.status_code == 200 and (
                    not isinstance(body, dict) or body.get("success", True) is not False
                ):
                    app_name, balances = _extract_app_info(body)
                    return {
                        "ok": True,
                        "app_name": app_name,
                        "balances": balances,
                        "raw": body,
                    }

                err_msg = ""
                if isinstance(body, dict):
                    err_msg = str(
                        body.get("message")
                        or body.get("error")
                        or (body.get("errors") or "")
                    ).strip()
                last_error = _sanitize_error(
                    f"HTTP {resp.status_code}: {err_msg or resp.text[:180]}",
                    api_key,
                )
                if resp.status_code in (401, 403):
                    break
    except Exception as exc:
        last_error = _sanitize_error(str(exc), api_key)

    return {"ok": False, "error": last_error}


def verify_xrocket_webhook_signature(
    raw_body: bytes,
    headers: Mapping[str, str],
    api_key: str,
    custom_secret: str = "",
) -> bool:
    """
    Verify xRocket Pay webhook HMAC-SHA256 signature using constant-time comparison.
    Checks both `Rocket-Pay-Signature` and `Signature` headers (case-insensitive) against:
      1) custom_secret.encode() (if configured), AND
      2) hashlib.sha256(api_key.encode()).digest() (xRocket Pay standard signing key).
    """
    if not raw_body:
        return False

    lowered = {str(k).lower(): str(v).strip() for k, v in headers.items()}
    provided = (
        lowered.get("rocket-pay-signature")
        or lowered.get("signature")
        or ""
    ).strip()
    if not provided:
        return False

    if provided.lower().startswith("sha256="):
        provided = provided[7:].strip()
    provided_lower = provided.lower()

    candidate_keys: list[bytes] = []
    if (custom_secret or "").strip():
        candidate_keys.append(custom_secret.strip().encode("utf-8"))
    if (api_key or "").strip():
        candidate_keys.append(hashlib.sha256(api_key.strip().encode("utf-8")).digest())

    if not candidate_keys:
        return False

    for key_bytes in candidate_keys:
        expected = hmac.new(key_bytes, raw_body, hashlib.sha256).hexdigest().lower()
        if hmac.compare_digest(expected, provided_lower):
            return True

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

    lines = [
        f"{e('success')} <b>Instant Payout Sent via xRocket!</b>\n",
        f"<blockquote>"
        f"{e('rocket')} <b>Method:</b> <b>xRocket Wallet (Instant)</b>\n"
        f"{e('usdt')} <b>Requested:</b> <code>${gross:.4f} USDT</code>\n"
        f"{e('spark')} <b>Fee:</b> <code>${fee:.4f} USDT</code>\n"
        f"{e('money_bag')} <b>Net Received:</b> <code>${net:.4f} USDT</code>\n"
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
        base_url = cfg["api_base_url"]
        asset = cfg["asset"]

        if not api_key:
            err = "xRocket API Key is not configured."
            await db.record_withdrawal_provider_error(withdrawal_id, err, provider_status="config_error")
            if not force_admin:
                await _notify_admins_auto_payout_fallback(bot, wd, err)
            return {"ok": False, "status": "pending", "error": err}

        client_payout_id = (wd.get("client_payout_id") or "").strip() or f"tm_wd_{withdrawal_id}"
        gross = Decimal(wd["amount"])
        fee = Decimal(wd.get("fee_amount") or 0)
        net = Decimal(wd["net_amount"]) if wd.get("net_amount") is not None else (gross - fee)
        amount_float = round(float(net), 6)

        payload = {
            "clientPayoutId": client_payout_id,
            "target": str(wd["user_id"]),
            "targetType": "telegram_user_id",
            "asset": asset,
            "amount": amount_float,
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
            data = body.get("data", body) if isinstance(body, dict) else {}
            if not isinstance(data, dict):
                data = {}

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
                    str(data.get("error") or data.get("message") or f"Payout returned status '{raw_status}'"),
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

        # Non-2xx or success=false error path
        err_detail = ""
        if isinstance(body, dict):
            err_detail = str(
                body.get("message")
                or body.get("error")
                or body.get("errors")
                or ""
            ).strip()
        if not err_detail:
            err_detail = resp.text[:200]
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
