import asyncio
import logging
import re
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from html import escape
from typing import Any, Optional

from aiogram import Bot
from aiogram.enums import ChatMemberStatus
from aiogram.types import InlineKeyboardMarkup

from channels import normalize_channel_input, parse_chat_id, post_new_task_to_channel
from config import config
from db import Database
from emojis import btn, e
from notifications_service import send_filtered_task_alert
from realtime import publish_global_event
from tiktok_service import extract_tiktok_handle
from x_service import extract_tweet_id, extract_x_handle

logger = logging.getLogger(__name__)

ADMIN_STATUSES = {ChatMemberStatus.ADMINISTRATOR, ChatMemberStatus.CREATOR}
Q4 = Decimal("0.0001")
Q6 = Decimal("0.000001")

PRIVATE_INVITE_RE = re.compile(r"(?:t\.me|telegram\.me)/(?:\+|joinchat/)", re.IGNORECASE)
TT_VIDEO_ID_RE = re.compile(r"/video/(\d{8,25})")

STATUS_BADGES: dict[str, str] = {
    "awaiting_payment": "⏳ Awaiting Payment",
    "pending_review": "🔎 Pending Review",
    "live": "🟢 Live",
    "completed": "✅ Completed",
    "rejected": "❌ Rejected",
    "cancelled": "🚫 Cancelled",
}

PLATFORM_LABELS: dict[str, str] = {
    "telegram": "Telegram",
    "x": "X (Twitter)",
    "twitter": "X (Twitter)",
    "tiktok": "TikTok",
}


class OrderServiceError(Exception):
    def __init__(self, message: str, status_code: int = 400) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code


def _dec(val: Any, default: str = "0") -> Decimal:
    try:
        return Decimal(str(val).strip())
    except (InvalidOperation, ValueError, TypeError):
        return Decimal(default)


def format_order_status_badge(status: str) -> str:
    return STATUS_BADGES.get((status or "").strip().lower(), str(status or "unknown").title())


def format_payment_method_label(method: Optional[str]) -> str:
    m = (method or "").strip().lower()
    if m == "bep20":
        return "USDT BEP-20 (BSC)"
    if m == "binance_uid":
        return "Binance Pay UID"
    if m == "deposit_balance":
        return "Deposit Balance (Verified Instantly ✓)"
    return m.upper() if m else "Not submitted"


# ------------------------------------------------------------------
# 1. Dynamic Pricing Engine
# ------------------------------------------------------------------
async def calculate_order_quote(
    db: Database,
    package_id: int,
    quantity: int,
    quality_tier: str = "organic",
    retention_hours: int = 24,
    extra_options: Optional[dict[str, Any]] = None,
) -> dict[str, Any]:
    pkg = await db.get_order_package(int(package_id))
    if not pkg or not bool(pkg.get("is_active", True)):
        raise OrderServiceError("Selected service package is unavailable.", status_code=404)

    min_qty = int(pkg.get("min_qty") or 50)
    max_qty = int(pkg.get("max_qty") or 50000)
    qty = int(quantity)
    if qty < min_qty or qty > max_qty:
        raise OrderServiceError(
            f"Quantity must be between {min_qty:,} and {max_qty:,}.",
            status_code=400,
        )

    tier = (quality_tier or "organic").strip().lower()
    if tier not in ("standard", "organic"):
        tier = "organic"

    opts = dict(extra_options or {})
    platform = str(pkg.get("platform") or "telegram").strip().lower()
    ret_hours = int(retention_hours or 24) if platform == "telegram" else 0
    if platform == "telegram" and ret_hours not in (24, 48, 72, 168):
        ret_hours = 24

    settings = await db.get_all_settings()
    price_per_1k = _dec(pkg.get("price_per_1k"), "15.0000")
    default_worker_reward = _dec(pkg.get("default_worker_reward"), "0.0050")

    base_price = ((price_per_1k / Decimal("1000")) * Decimal(qty)).quantize(Q4, rounding=ROUND_HALF_UP)

    addons: list[dict[str, Any]] = []

    def _add_pct_addon(label: str, setting_key: str, default_pct: str) -> None:
        pct = _dec(settings.get(setting_key, default_pct), default_pct)
        if pct > 0:
            amt = ((base_price * pct) / Decimal("100")).quantize(Q4, rounding=ROUND_HALF_UP)
            if amt > 0:
                addons.append({
                    "key": setting_key,
                    "label": f"{label} (+{pct:g}%)",
                    "percent": float(pct),
                    "amount_usdt": float(amt),
                    "_dec": amt,
                })

    # 1) Organic Only / Anti-Duplicate protection surcharge
    if tier == "organic":
        _add_pct_addon("Organic Only Shield", "order_organic_surcharge_pct", "25")

    # 2) Telegram retention surcharges
    if platform == "telegram":
        if ret_hours == 48:
            _add_pct_addon("48h Hold Retention", "order_tg_ret_48h_pct", "15")
        elif ret_hours == 72:
            _add_pct_addon("72h Hold Retention", "order_tg_ret_72h_pct", "30")
        elif ret_hours >= 168:
            _add_pct_addon("7-Day Hold Retention", "order_tg_ret_168h_pct", "60")

    # 3) X / TikTok quality filters
    if platform in ("x", "twitter", "tiktok"):
        min_age = int(opts.get("min_account_age_days") or 0)
        if platform in ("x", "twitter"):
            if min_age >= 180:
                _add_pct_addon("180+ Days Account Age", "order_x_age_180d_pct", "35")
            elif min_age >= 90:
                _add_pct_addon("90+ Days Account Age", "order_x_age_90d_pct", "20")

        min_followers = int(opts.get("min_followers") or 0)
        if min_followers >= 200:
            _add_pct_addon("200+ Followers Filter", "order_min_followers_200_pct", "40")
        elif min_followers >= 50:
            _add_pct_addon("50+ Followers Filter", "order_min_followers_50_pct", "20")

    # 4) Priority Private Push Notification flat fee
    if bool(opts.get("priority_push", False)):
        push_fee = _dec(settings.get("order_priority_push_fee_usdt", "2.00"), "2.00").quantize(
            Q4, rounding=ROUND_HALF_UP
        )
        if push_fee > 0:
            addons.append({
                "key": "order_priority_push_fee_usdt",
                "label": "Priority Bot Push Alert",
                "flat_usdt": float(push_fee),
                "amount_usdt": float(push_fee),
                "_dec": push_fee,
            })

    addon_total = sum((a["_dec"] for a in addons), Decimal("0")).quantize(Q4, rounding=ROUND_HALF_UP)
    final_price = (base_price + addon_total).quantize(Q4, rounding=ROUND_HALF_UP)
    unit_price = (final_price / Decimal(qty)).quantize(Q6, rounding=ROUND_HALF_UP)

    clean_addons = [
        {k: v for k, v in a.items() if k != "_dec"}
        for a in addons
    ]

    return {
        "package_id": int(pkg["id"]),
        "package_slug": pkg["slug"],
        "package_title": pkg["title"],
        "platform": platform,
        "action_type": pkg["action_type"],
        "quantity": qty,
        "quality_tier": tier,
        "retention_hours": ret_hours,
        "price_per_1k": float(price_per_1k),
        "unit_price": float(unit_price),
        "base_price_usdt": float(base_price),
        "addon_price_usdt": float(addon_total),
        "final_price_usdt": float(final_price),
        "addons": clean_addons,
        "default_worker_reward": float(default_worker_reward),
    }


# ------------------------------------------------------------------
# 2. Live Main-Bot Admin Check (for Telegram Orders)
# ------------------------------------------------------------------
async def verify_main_bot_admin(
    main_bot: Bot, target_url_or_username: str
) -> dict[str, Any]:
    raw = (target_url_or_username or "").strip()
    if not raw:
        return {
            "ok": False,
            "is_admin": False,
            "chat_id": "",
            "title": "",
            "username": "",
            "message": "Please enter a Telegram @username or public t.me link.",
        }

    if PRIVATE_INVITE_RE.search(raw):
        return {
            "ok": False,
            "is_admin": False,
            "chat_id": "",
            "title": "",
            "username": "",
            "message": "Private invite links cannot be auto-checked by username. Use your public @username or numeric -100... chat ID.",
        }

    normalized = normalize_channel_input(raw)
    if not normalized:
        return {
            "ok": False,
            "is_admin": False,
            "chat_id": "",
            "title": "",
            "username": "",
            "message": "Could not parse Telegram channel/group username.",
        }

    try:
        chat_ref = parse_chat_id(normalized)
        chat = await main_bot.get_chat(chat_id=chat_ref)
        me = await main_bot.get_me()
        member = await main_bot.get_chat_member(chat_id=chat.id, user_id=me.id)
        is_admin = member.status in ADMIN_STATUSES
        bot_handle = f"@{me.username}" if me.username else "the main Task Mine bot"
        if is_admin:
            msg = f"Verified! {bot_handle} is an Administrator in {chat.title or normalized}."
        else:
            msg = (
                f"{bot_handle} was found in {chat.title or normalized}, "
                f"but is NOT an Administrator yet. Please promote {bot_handle} to Admin and re-check."
            )
        return {
            "ok": True,
            "is_admin": is_admin,
            "chat_id": str(chat.id),
            "title": chat.title or "",
            "username": chat.username or "",
            "message": msg,
        }
    except Exception as exc:
        logger.info("verify_main_bot_admin(%s) failed: %s", raw, exc)
        return {
            "ok": False,
            "is_admin": False,
            "chat_id": "",
            "title": "",
            "username": "",
            "message": (
                "Could not verify bot admin access. Make sure the channel/group is public "
                "and our main Task Mine bot has been added as an Administrator."
            ),
        }


# ------------------------------------------------------------------
# 3. Publish Approved Order -> Live Task (Locked Client Specs)
# ------------------------------------------------------------------
def _resolve_task_mapping(order: dict[str, Any]) -> dict[str, Any]:
    """Map locked client order specs to existing `tasks` table columns."""
    raw_platform = str(order.get("platform") or "telegram").strip().lower()
    action_type = str(order.get("action_type") or "").strip().lower()
    target_url = str(order.get("target_url") or "").strip()
    target_chat_id = (order.get("target_chat_id") or "").strip()
    target_username = (order.get("target_username") or "").strip().lstrip("@")
    extra = order.get("extra_options") or {}

    min_followers = int(extra.get("min_followers") or 0)
    min_account_age_days = int(extra.get("min_account_age_days") or 0)

    if raw_platform == "telegram":
        chat_id = target_chat_id or normalize_channel_input(target_url) or f"@{target_username}"
        invite_link = target_url
        if not invite_link.startswith(("http://", "https://")) and target_username:
            invite_link = f"https://t.me/{target_username}"
        return {
            "platform": "telegram",
            "task_type": "tg_join",
            "chat_id": chat_id,
            "invite_link": invite_link,
            "target_x_handle": None,
            "target_tweet_id": None,
            "target_tt_handle": None,
            "target_tt_sec_uid": None,
            "target_tt_video_id": None,
            "min_followers": 0,
            "min_account_age_days": 0,
            "min_likes": 0,
            "min_videos": 0,
            "default_push_audience": "all",
        }

    if raw_platform in ("x", "twitter"):
        x_actions = extra.get("x_actions") or []
        if action_type == "x_follow":
            task_type = "x_follow"
        else:
            # Map combo / engagement to supported verifier action
            normalized_actions = [str(a).lower() for a in x_actions]
            if "reply" in normalized_actions or "comment" in normalized_actions:
                task_type = "x_reply"
            elif "quote" in normalized_actions:
                task_type = "x_quote"
            else:
                task_type = "x_retweet"

        handle = extract_x_handle(target_username or target_url)
        tweet_id = extract_tweet_id(target_url)
        chat_id = f"x:{tweet_id}" if tweet_id else f"x:@{handle or target_username or 'target'}"
        return {
            "platform": "twitter",
            "task_type": task_type,
            "chat_id": chat_id,
            "invite_link": target_url,
            "target_x_handle": handle,
            "target_tweet_id": tweet_id,
            "target_tt_handle": None,
            "target_tt_sec_uid": None,
            "target_tt_video_id": None,
            "min_followers": min_followers,
            "min_account_age_days": min_account_age_days,
            "min_likes": 0,
            "min_videos": 0,
            "default_push_audience": "x_verified",
        }

    # TikTok
    if action_type == "tiktok_follow":
        task_type = "tt_follow"
    else:
        task_type = "tt_like"

    tt_handle = extract_tiktok_handle(target_username or target_url)
    tt_video_match = TT_VIDEO_ID_RE.search(target_url)
    tt_video_id = tt_video_match.group(1) if tt_video_match else None
    chat_id = f"tt:{tt_video_id}" if tt_video_id else f"tt:@{tt_handle or target_username or 'target'}"
    return {
        "platform": "tiktok",
        "task_type": task_type,
        "chat_id": chat_id,
        "invite_link": target_url,
        "target_x_handle": None,
        "target_tweet_id": None,
        "target_tt_handle": tt_handle,
        "target_tt_sec_uid": None,
        "target_tt_video_id": tt_video_id,
        "min_followers": min_followers,
        "min_account_age_days": 0,
        "min_likes": 0,
        "min_videos": 0,
        "default_push_audience": "tiktok_verified",
    }


async def publish_approved_order(
    db: Database,
    main_bot: Bot,
    order_bot: Optional[Bot],
    order_id: int,
    admin_id: int,
) -> dict[str, Any]:
    """
    Atomically lock, validate, and publish a paid client order into the live `tasks` table
    preserving locked client specs while applying Admin's margin, audience, retention, and push settings.
    """
    lock_key = f"lock:order:publish:{int(order_id)}"
    acquired = await db.acquire_lock(lock_key, ttl=15)
    if not acquired:
        raise OrderServiceError("This order is currently being processed. Please wait a moment.", status_code=409)

    try:
        order = await db.get_client_order(int(order_id))
        if not order:
            raise OrderServiceError("Order not found.", status_code=404)
        if order.get("status") != "pending_review":
            raise OrderServiceError(
                f"Order {order.get('order_code')} cannot be published (status: {order.get('status')}).",
                status_code=409,
            )
        if order.get("published_task_id") is not None:
            raise OrderServiceError(
                f"Order {order.get('order_code')} is already published as Task #{order['published_task_id']}.",
                status_code=409,
            )

        mapping = _resolve_task_mapping(order)
        worker_reward = _dec(
            order.get("admin_worker_reward") or order.get("package_default_reward") or "0.0050",
            "0.0050",
        )
        if worker_reward <= 0:
            raise OrderServiceError("Worker reward must be greater than $0.", status_code=400)

        allow_duplicates = bool(order.get("admin_allow_duplicates", False))
        stay_hours = (
            int(order["admin_retention_hours"])
            if order.get("admin_retention_hours") is not None
            else (int(order.get("retention_hours") or 24) if mapping["platform"] == "telegram" else 0)
        )
        if mapping["platform"] != "telegram":
            stay_hours = max(0, stay_hours)

        new_task = await db.add_task(
            chat_id=mapping["chat_id"],
            title=str(order["task_title"]),
            invite_link=mapping["invite_link"],
            reward=worker_reward,
            stay_hours=stay_hours,
            max_users=int(order["quantity"]),
            platform=mapping["platform"],
            task_type=mapping["task_type"],
            target_x_handle=mapping["target_x_handle"],
            target_tweet_id=mapping["target_tweet_id"],
            min_followers=mapping["min_followers"],
            min_account_age_days=mapping["min_account_age_days"],
            target_tt_handle=mapping["target_tt_handle"],
            target_tt_sec_uid=mapping["target_tt_sec_uid"],
            target_tt_video_id=mapping["target_tt_video_id"],
            min_likes=mapping["min_likes"],
            min_videos=mapping["min_videos"],
            allow_duplicates=allow_duplicates,
            client_order_id=int(order["id"]),
        )

        updated_order = await db.mark_client_order_live(
            order_id=int(order["id"]),
            published_task_id=int(new_task["id"]),
            admin_id=int(admin_id),
        )
        if not updated_order:
            raise OrderServiceError("Failed to transition order to live status.", status_code=409)

        # Optional: post to Task Channel if configured (non-fatal)
        try:
            await post_new_task_to_channel(main_bot, db, new_task)
        except Exception as exc:
            logger.debug("Task channel post skipped for order #%s: %s", order_id, exc)

        # Broadcast live update to open Task Mine Mini Apps
        try:
            payload = {
                "action": "created",
                "task_id": int(new_task["id"]),
                "title": new_task["title"],
                "platform": new_task["platform"],
                "task_type": new_task["task_type"],
            }
            await publish_global_event("tasks_updated", payload)
            await publish_global_event("task_updated", payload)
        except Exception as exc:
            logger.debug("publish_global_event failed for order #%s: %s", order_id, exc)

        # Trigger Private Task Push Alert if enabled by Admin
        if bool(updated_order.get("admin_send_push", False)):
            audience_filter = mapping["default_push_audience"]
            asyncio.create_task(
                send_filtered_task_alert(
                    bot=main_bot,
                    db=db,
                    task=new_task,
                    audience_filter=audience_filter,
                    admin_chat_id=int(admin_id),
                )
            )

        # Notify client via @TaskMineOrderBot
        await notify_client_order_live(order_bot, updated_order, new_task)

        return {"order": updated_order, "task": new_task}
    finally:
        await db.release_lock(lock_key)


# ------------------------------------------------------------------
# 4. Auto-Complete Notification Hook
# ------------------------------------------------------------------
async def handle_task_slot_filled_for_order(
    db: Database,
    order_bot: Optional[Bot],
    task_result: dict[str, Any],
) -> Optional[dict[str, Any]]:
    """
    Called when a task fills its final slot (`current_users >= max_users`).
    If linked to a client order, marks the order 'completed' and DMs the client via `order_bot`.
    """
    client_order_id = task_result.get("client_order_id")
    task_id = task_result.get("task_id") or task_result.get("id")
    if not client_order_id or not task_id:
        return None
    try:
        completed_order = await db.mark_client_order_completed_by_task(int(task_id))
        if completed_order:
            await notify_client_order_completed(order_bot, completed_order)
        return completed_order
    except Exception as exc:
        logger.warning("Auto-complete order hook failed for task #%s: %s", task_id, exc)
        return None


# ------------------------------------------------------------------
# 5. Telegram Notifications (Main Bot -> Admins, Order Bot -> Clients)
# ------------------------------------------------------------------
async def _safe_send_html(
    bot: Optional[Bot],
    chat_id: int,
    text: str,
    reply_markup: Optional[InlineKeyboardMarkup] = None,
) -> bool:
    if bot is None:
        return False
    try:
        await bot.send_message(
            chat_id=int(chat_id),
            text=text,
            parse_mode="HTML",
            reply_markup=reply_markup,
            disable_web_page_preview=True,
        )
        return True
    except Exception as exc:
        logger.debug("Could not send order notification to %s: %s", chat_id, exc)
        return False


async def notify_admins_new_paid_order(
    main_bot: Bot, db: Database, order: dict[str, Any]
) -> int:
    order_id = int(order["id"])
    order_code = escape(str(order.get("order_code") or f"ORD-{1000 + order_id}"))
    client_uid = int(order["client_user_id"])
    uname = (order.get("client_username") or "").strip().lstrip("@")
    client_label = f"@{escape(uname)}" if uname else escape(str(order.get("client_first_name") or f"User {client_uid}"))

    platform_label = PLATFORM_LABELS.get(str(order.get("platform") or "").lower(), str(order.get("platform") or ""))
    pkg_title = escape(str(order.get("package_title") or order.get("action_type") or "Service"))
    task_title = escape(str(order.get("task_title") or ""))
    qty = int(order.get("quantity") or 0)
    final_price = _dec(order.get("final_price_usdt"), "0")
    worker_reward = _dec(order.get("admin_worker_reward") or order.get("package_default_reward") or "0.0050")
    worker_cost = (worker_reward * Decimal(qty)).quantize(Q4, rounding=ROUND_HALF_UP)
    est_profit = (final_price - worker_cost).quantize(Q4, rounding=ROUND_HALF_UP)

    method_label = format_payment_method_label(order.get("payment_method"))
    ref_raw = str(order.get("payment_reference") or "").strip()
    if ref_raw.lower().startswith("0x") and len(ref_raw) >= 20:
        ref_html = f'<a href="https://bscscan.com/tx/{escape(ref_raw)}"><code>{escape(ref_raw[:22])}...</code></a>'
    else:
        ref_html = f"<code>{escape(ref_raw or 'N/A')}</code>"

    text = (
        f"{e('bell', '🔔')} <b>New Paid Client Order — {order_code}</b>\n\n"
        f"<blockquote>"
        f"👤 <b>Client:</b> {client_label} (<code>{client_uid}</code>)\n"
        f"🌐 <b>Service:</b> {escape(platform_label)} — {pkg_title}\n"
        f"📌 <b>Title:</b> {task_title}\n"
        f"🎯 <b>Quantity:</b> <code>{qty:,}</code> | <b>Tier:</b> <code>{escape(str(order.get('quality_tier', 'organic')).title())}</code>\n"
        f"💳 <b>Method:</b> {escape(method_label)}\n"
        f"🧾 <b>Tx / Ref:</b> {ref_html}\n"
        f"💰 <b>Paid:</b> <code>${final_price:.4f} USDT</code>\n"
        f"📈 <b>Est. Profit (default reward):</b> <code>${est_profit:.4f} USDT</code>"
        f"</blockquote>\n\n"
        f"Tap below to verify payment, tune worker reward/margin, and publish live:"
    )

    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                btn(
                    "Confirm & Edit / Publish",
                    callback_data=f"admin:order:view:{order_id}",
                    style="success",
                    emoji_key="verified",
                )
            ],
            [
                btn(
                    "Reject Order",
                    callback_data=f"admin:order:reject:{order_id}",
                    style="danger",
                    emoji_key="error",
                )
            ],
        ]
    )

    sent = 0
    for admin_id in config.admin_ids:
        if await _safe_send_html(main_bot, int(admin_id), text, reply_markup=kb):
            sent += 1
    return sent


async def notify_client_payment_submitted(
    order_bot: Optional[Bot], order: dict[str, Any]
) -> bool:
    order_code = escape(str(order.get("order_code") or ""))
    final_price = _dec(order.get("final_price_usdt"), "0")
    method_label = format_payment_method_label(order.get("payment_method"))
    text = (
        f"🧾 <b>Payment Submitted — {order_code}</b>\n\n"
        f"<blockquote>"
        f"📌 <b>Campaign:</b> {escape(str(order.get('task_title') or ''))}\n"
        f"💰 <b>Amount:</b> <code>${final_price:.4f} USDT</code>\n"
        f"💳 <b>Method:</b> {escape(method_label)}\n"
        f"🔎 <b>Status:</b> Pending Admin Review"
        f"</blockquote>\n\n"
        f"Our team has been notified and will verify your payment shortly. "
        f"You will receive an instant message here as soon as your campaign goes live!"
    )
    return await _safe_send_html(order_bot, int(order["client_user_id"]), text)


async def notify_client_order_live(
    order_bot: Optional[Bot], order: dict[str, Any], task: dict[str, Any]
) -> bool:
    order_code = escape(str(order.get("order_code") or ""))
    qty = int(order.get("quantity") or 0)
    text = (
        f"🚀 <b>Order {order_code} is now LIVE!</b>\n\n"
        f"<blockquote>"
        f"📌 <b>Campaign:</b> {escape(str(order.get('task_title') or ''))}\n"
        f"🎯 <b>Target Quantity:</b> <code>0 / {qty:,}</code>\n"
        f"🛡 <b>Audience:</b> <code>{'All Users' if order.get('admin_allow_duplicates') else 'Organic Only'}</code>\n"
        f"🟢 <b>Status:</b> Live on Task Mine"
        f"</blockquote>\n\n"
        f"Track live progress anytime with /orders or inside the Order Marketplace Mini App."
    )
    return await _safe_send_html(order_bot, int(order["client_user_id"]), text)


async def notify_client_order_rejected(
    order_bot: Optional[Bot], order: dict[str, Any], reason: str
) -> bool:
    order_code = escape(str(order.get("order_code") or ""))
    refund_block = ""
    footer = "If you believe this was a mistake, please double-check your transaction hash or contact support."
    if order.get("refunded_to_balance"):
        refund_amt = _dec(order.get("refund_amount_usdt") or order.get("final_price_usdt"), "0")
        new_bal = _dec(order.get("new_deposit_balance"), "0")
        refund_block = (
            f"\n💰 <b>Auto-Refunded:</b> <code>+${refund_amt:.2f} USDT</code> to Deposit Balance"
            f"\n💳 <b>New Balance:</b> <code>${new_bal:.2f} USDT</code>"
        )
        footer = (
            "Your full payment has been automatically refunded to your <b>Deposit Balance</b>. "
            "You can reuse it anytime inside the Order Marketplace Mini App."
        )
    text = (
        f"❌ <b>Order {order_code} Rejected</b>\n\n"
        f"<blockquote>"
        f"📌 <b>Campaign:</b> {escape(str(order.get('task_title') or ''))}\n"
        f"📝 <b>Reason:</b> {escape(reason or 'Payment could not be verified.')}"
        f"{refund_block}"
        f"</blockquote>\n\n"
        f"{footer}"
    )
    return await _safe_send_html(order_bot, int(order["client_user_id"]), text)


async def notify_client_order_completed(
    order_bot: Optional[Bot], order: dict[str, Any]
) -> bool:
    order_code = escape(str(order.get("order_code") or ""))
    qty = int(order.get("quantity") or 0)
    text = (
        f"🎉 <b>Order {order_code} Completed!</b>\n\n"
        f"<blockquote>"
        f"📌 <b>Campaign:</b> {escape(str(order.get('task_title') or ''))}\n"
        f"✅ <b>Delivered:</b> <code>{qty:,} / {qty:,}</code> (100%)\n"
        f"🏁 <b>Status:</b> Completed"
        f"</blockquote>\n\n"
        f"Thank you for advertising with Task Mine! Tap /start anytime to launch your next campaign."
    )
    return await _safe_send_html(order_bot, int(order["client_user_id"]), text)
