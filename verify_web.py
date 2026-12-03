import hashlib
import hmac
import json
import logging
import time
from typing import Any
from urllib.parse import parse_qsl

from aiogram import Bot
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse

from config import config
from db import Database
from emojis import e
from handlers_user import (
    build_dashboard_view_with_channels,
    build_force_join_view,
    build_task_card_view,
    get_unjoined_channels,
)
from rewards_service import evaluate_adv_referral_qualification

logger = logging.getLogger(__name__)

INIT_DATA_MAX_AGE_SECONDS = 300

VERIFY_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0, maximum-scale=1.0, user-scalable=no" />
  <title>Account Verification</title>
  <script src="https://telegram.org/js/telegram-web-app.js"></script>
  <style>
    :root {
      --bg: var(--tg-theme-bg-color, #0f172a);
      --card: var(--tg-theme-secondary-bg-color, #1e293b);
      --text: var(--tg-theme-text-color, #f8fafc);
      --hint: var(--tg-theme-hint-color, #94a3b8);
      --accent: var(--tg-theme-button-color, #3b82f6);
      --accent-text: var(--tg-theme-button-text-color, #ffffff);
      --success: #22c55e;
      --danger: #ef4444;
    }
    * { box-sizing: border-box; margin: 0; padding: 0; }
    body {
      background: var(--bg);
      color: var(--text);
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
      min-height: 100vh;
      display: flex;
      align-items: center;
      justify-content: center;
      padding: 20px;
    }
    .card {
      width: 100%;
      max-width: 380px;
      background: var(--card);
      border-radius: 20px;
      padding: 32px 24px;
      text-align: center;
      box-shadow: 0 12px 32px rgba(0, 0, 0, 0.28);
    }
    .icon-wrap {
      width: 72px;
      height: 72px;
      margin: 0 auto 20px;
      border-radius: 50%;
      display: flex;
      align-items: center;
      justify-content: center;
      background: rgba(59, 130, 246, 0.14);
    }
    .spinner {
      width: 36px;
      height: 36px;
      border: 4px solid rgba(148, 163, 184, 0.25);
      border-top-color: var(--accent);
      border-radius: 50%;
      animation: spin 0.8s linear infinite;
    }
    @keyframes spin { to { transform: rotate(360deg); } }
    .checkmark {
      display: none;
      width: 40px;
      height: 40px;
      color: var(--success);
    }
    .err-icon {
      display: none;
      width: 40px;
      height: 40px;
      color: var(--danger);
    }
    h1 { font-size: 20px; font-weight: 700; margin-bottom: 10px; }
    p { font-size: 14px; line-height: 1.5; color: var(--hint); }
    .btn {
      display: none;
      margin-top: 22px;
      width: 100%;
      padding: 13px 18px;
      border: none;
      border-radius: 12px;
      background: var(--accent);
      color: var(--accent-text);
      font-size: 15px;
      font-weight: 600;
      cursor: pointer;
    }
    .btn:active { opacity: 0.88; }
  </style>
</head>
<body>
  <div class="card">
    <div class="icon-wrap" id="iconWrap">
      <div class="spinner" id="spinner"></div>
      <svg class="checkmark" id="checkIcon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.8" stroke-linecap="round" stroke-linejoin="round">
        <path d="M20 6L9 17l-5-5" />
      </svg>
      <svg class="err-icon" id="errIcon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round">
        <circle cx="12" cy="12" r="10" />
        <line x1="12" y1="8" x2="12" y2="12" />
        <line x1="12" y1="16" x2="12.01" y2="16" />
      </svg>
    </div>
    <h1 id="title">Verifying Account...</h1>
    <p id="subtitle">Please wait a moment while we complete your 1-tap security check.</p>
    <button class="btn" id="retryBtn" onclick="verify()">Retry Verification</button>
  </div>

  <script>
    const tg = window.Telegram && window.Telegram.WebApp;
    if (tg) {
      tg.ready();
      tg.expand();
    }

    const spinner = document.getElementById("spinner");
    const checkIcon = document.getElementById("checkIcon");
    const errIcon = document.getElementById("errIcon");
    const iconWrap = document.getElementById("iconWrap");
    const titleEl = document.getElementById("title");
    const subtitleEl = document.getElementById("subtitle");
    const retryBtn = document.getElementById("retryBtn");

    function setState(state, title, subtitle) {
      spinner.style.display = state === "loading" ? "block" : "none";
      checkIcon.style.display = state === "success" ? "block" : "none";
      errIcon.style.display = state === "error" ? "block" : "none";
      retryBtn.style.display = state === "error" ? "block" : "none";
      iconWrap.style.background =
        state === "success" ? "rgba(34, 197, 94, 0.16)" :
        state === "error" ? "rgba(239, 68, 68, 0.16)" :
        "rgba(59, 130, 246, 0.14)";
      titleEl.textContent = title;
      subtitleEl.textContent = subtitle;
    }

    async function verify() {
      setState("loading", "Verifying Account...", "Checking your connection securely...");
      const initData = tg ? tg.initData : "";
      if (!initData) {
        setState("error", "Open Inside Telegram", "Please launch this verification page from the Telegram bot button.");
        return;
      }

      try {
        const res = await fetch("/api/verify-ip", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ initData }),
        });
        const data = await res.json().catch(() => ({}));

        if (!res.ok || !data.ok) {
          const msg = data.detail || "Verification failed. Please try again.";
          setState("error", "Verification Failed", msg);
          return;
        }

        setState("success", "Verified!", "Returning to bot...");
        setTimeout(() => {
          if (tg) tg.close();
        }, 800);
      } catch (err) {
        setState("error", "Network Error", "Could not reach the server. Please check your connection and retry.");
      }
    }

    window.addEventListener("load", verify);
  </script>
</body>
</html>
"""


def validate_telegram_init_data(init_data: str, bot_token: str) -> dict[str, Any]:
    """
    Strictly validate Telegram WebApp initData HMAC-SHA256 signature and auth_date freshness.
    Raises HTTPException(403) if invalid or expired.
    """
    if not init_data or not bot_token:
        raise HTTPException(status_code=403, detail="Missing initData")

    pairs = dict(parse_qsl(init_data, keep_blank_values=True))
    received_hash = pairs.pop("hash", None)
    if not received_hash:
        raise HTTPException(status_code=403, detail="Missing signature hash")

    data_check_string = "\n".join(f"{k}={v}" for k, v in sorted(pairs.items()))
    secret_key = hmac.new(b"WebAppData", bot_token.encode("utf-8"), hashlib.sha256).digest()
    computed_hash = hmac.new(
        secret_key, data_check_string.encode("utf-8"), hashlib.sha256
    ).hexdigest()

    if not hmac.compare_digest(computed_hash, received_hash):
        raise HTTPException(status_code=403, detail="Invalid initData signature")

    raw_auth_date = pairs.get("auth_date", "")
    if not raw_auth_date.isdigit():
        raise HTTPException(status_code=403, detail="Invalid auth_date")

    age = time.time() - int(raw_auth_date)
    if age > INIT_DATA_MAX_AGE_SECONDS or age < -60:
        raise HTTPException(status_code=403, detail="Verification session expired. Reopen from bot.")

    raw_user = pairs.get("user")
    if not raw_user:
        raise HTTPException(status_code=403, detail="Missing user payload")

    try:
        user_obj = json.loads(raw_user)
        user_id = int(user_obj["id"])
    except (ValueError, KeyError, TypeError):
        raise HTTPException(status_code=403, detail="Malformed user payload")

    return {"user_id": user_id, "user": user_obj}


def extract_client_ip(request: Request) -> str:
    """Extract real client IP cleanly behind Render / Cloudflare proxies."""
    xff = request.headers.get("x-forwarded-for", "").strip()
    if xff:
        first_ip = xff.split(",")[0].strip()
        if first_ip:
            return first_ip

    cf_ip = request.headers.get("cf-connecting-ip", "").strip()
    if cf_ip:
        return cf_ip

    return request.client.host if request.client else "unknown"


def create_verify_router(bot: Bot, db: Database) -> APIRouter:
    router = APIRouter()

    @router.post("/api/verify-ip")
    async def api_verify_ip(request: Request) -> JSONResponse:
        try:
            body = await request.json()
        except Exception:
            raise HTTPException(status_code=400, detail="Invalid JSON body")

        init_data = str(body.get("initData", "")).strip()
        validated = validate_telegram_init_data(init_data, config.bot_token)
        user_id: int = validated["user_id"]

        allowed = await db.check_ip_rate_limit(user_id, ttl=10)
        if not allowed:
            raise HTTPException(status_code=429, detail="Too many requests. Please wait a few seconds.")

        user = await db.get_user(user_id)
        if not user:
            tg_u = validated["user"]
            full_name = " ".join(
                p for p in [tg_u.get("first_name", ""), tg_u.get("last_name", "")] if p
            ) or "User"
            user, _ = await db.register_or_update_user(
                user_id=user_id,
                username=tg_u.get("username"),
                full_name=full_name,
            )

        if user["is_banned"]:
            raise HTTPException(status_code=403, detail="Account is suspended.")

        from antifraud_service import (
            DEVICE_COOKIE_MAX_AGE,
            DEVICE_COOKIE_NAME,
            evaluate_user_session,
            resolve_or_issue_device_id,
        )

        client_ip = extract_client_ip(request)
        cookie_did = request.cookies.get(DEVICE_COOKIE_NAME)
        header_did = request.headers.get("x-device-id") or body.get("device_id")
        hardware_hash = request.headers.get("x-hardware-hash") or body.get("hardware_hash")
        user_agent = request.headers.get("user-agent")

        device_id, _ = await resolve_or_issue_device_id(db, cookie_did, header_did)
        eval_res = await evaluate_user_session(
            db=db,
            user_id=user_id,
            device_id=device_id,
            hardware_hash=hardware_hash,
            ip_address=client_ip,
            user_agent=user_agent,
        )
        is_duplicate = str(eval_res.get("trust_status") or "organic").lower() == "duplicate"
        await db.mark_ip_verified(user_id, client_ip, is_duplicate)

        if is_duplicate:
            logger.info("User %s flagged as Duplicate Device Detected (IP %s).", user_id, client_ip)
        else:
            logger.info("User %s verified as Verified Organic Device (IP %s).", user_id, client_ip)

        # Proactively send the next bot screen to the user
        try:
            if is_duplicate:
                await bot.send_message(
                    chat_id=user_id,
                    text=(
                        f"{e('shield', '🛡️')} <b>Duplicate Device Detected</b>\n\n"
                        "This device is already linked to another Task Mine account, "
                        "so referral bonuses and organic-only tasks are disabled — you can still complete standard tasks!"
                    ),
                )

            channels = await db.get_active_force_channels()
            unjoined = await get_unjoined_channels(bot, user_id, channels)

            if unjoined:
                text, markup = build_force_join_view(unjoined)
                await bot.send_message(
                    chat_id=user_id,
                    text=text,
                    reply_markup=markup,
                    disable_web_page_preview=True,
                )
            else:
                await db.set_force_join_passed(user_id, True)
                await db.try_credit_referral(user_id, bot)
                await evaluate_adv_referral_qualification(db, user_id, bot)

                pending_task_id = await db.pop_pending_task_target(user_id)
                if pending_task_id:
                    tasks = await db.get_available_tasks_for_user(user_id)
                    match_idx = next(
                        (i for i, t in enumerate(tasks) if t["id"] == pending_task_id), None
                    )
                    if match_idx is not None:
                        text, markup = build_task_card_view(tasks, match_idx)
                        await bot.send_message(
                            chat_id=user_id,
                            text=text,
                            reply_markup=markup,
                            disable_web_page_preview=True,
                        )
                        return JSONResponse({"ok": True, "duplicate": is_duplicate})

                refreshed = await db.get_user(user_id) or user
                ref_stats = await db.get_referral_stats(user_id)
                max_warnings = int(await db.get_setting("max_warnings_ban", "3"))
                text, markup = await build_dashboard_view_with_channels(
                    user=refreshed,
                    ref_stats=ref_stats,
                    max_warnings=max_warnings,
                    is_admin=user_id in config.admin_ids,
                    db=db,
                    bot=bot,
                )
                await bot.send_message(
                    chat_id=user_id,
                    text=text,
                    reply_markup=markup,
                    disable_web_page_preview=True,
                )
        except Exception as exc:
            logger.warning("Could not send post-verification message to user %s: %s", user_id, exc)

        return JSONResponse({"ok": True, "duplicate": is_duplicate})

    return router
