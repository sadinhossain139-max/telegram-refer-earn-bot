import asyncio
import json
import logging
import os
import secrets
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from html import escape
from typing import Any, Optional
from zoneinfo import ZoneInfo

from aiogram import Bot, F, Router
from aiogram.enums import ChatMemberStatus
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError, TelegramRetryAfter
from aiogram.filters import BaseFilter, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, InlineKeyboardMarkup, Message

from ads_service import get_ads_config
from broadcast_service import (
    AUDIENCE_LABELS,
    build_broadcast_keyboard,
    build_campaign_monitor_view,
    extract_rich_message_payload,
    launch_broadcast_campaign,
    parse_broadcast_buttons,
    parse_schedule_input,
    send_broadcast_message_to_chat,
)
from channels import (
    close_task_channel_post,
    mask_display_name,
    normalize_channel_input,
    parse_chat_id,
    post_new_task_to_channel,
    post_payout_proof,
    send_test_payout_post,
    send_test_task_post,
    verify_channel_post_permission,
)
from config import config
from db import Database
from emojis import btn, e
from payments_service import (
    format_fee_summary,
    format_method_title,
    get_payment_methods_config,
    normalize_payment_method,
)
from realtime import publish_global_event, publish_user_event
from rewards_service import (
    create_referral_tier,
    create_reward_quest,
    delete_referral_tier,
    delete_reward_quest,
    get_qualified_referral_count,
    get_referral_tier,
    get_reward_quest,
    get_user_active_commission_percent,
    invalidate_rewards_caches,
    list_referral_tiers,
    list_reward_quests,
    update_referral_tier,
    update_reward_quest,
)
from x_service import (
    X_TASK_TYPE_LABELS,
    XServiceError,
    extract_tweet_id,
    extract_x_handle,
)
from xrocket_service import (
    DEFAULT_XROCKET_BASE_URL,
    check_xrocket_connection,
    execute_xrocket_payout,
    get_xrocket_settings,
    mask_secret_tail,
)
from tiktok_provider import TikTokProviderError, get_tiktok_provider
from tiktok_service import (
    TT_TASK_TYPE_LABELS,
    TikTokServiceError,
    extract_tiktok_handle,
)

logger = logging.getLogger(__name__)
admin_router = Router(name="admin")

ADMIN_STATUSES = {ChatMemberStatus.ADMINISTRATOR, ChatMemberStatus.CREATOR}

SETTING_META: dict[str, tuple[str, str]] = {
    "ref_reward": ("Referral Reward (USDT)", "Enter a positive decimal, e.g. <code>0.05</code>"),
    "min_withdraw": ("Minimum Withdrawal (USDT)", "Enter a positive decimal, e.g. <code>1.00</code>"),
    "max_warnings_ban": ("Max Warnings Before Ban", "Enter a positive integer, e.g. <code>3</code>"),
}


class IsAdmin(BaseFilter):
    async def __call__(self, event: Message | CallbackQuery) -> bool:
        return bool(event.from_user and event.from_user.id in config.admin_ids)


admin_router.message.filter(IsAdmin())
admin_router.callback_query.filter(IsAdmin())


class AdminStates(StatesGroup):
    wd_tx_hash = State()
    fc_chat_id = State()
    fc_invite_link = State()
    fc_title = State()
    task_chat_id = State()
    task_invite_link = State()
    task_title = State()
    task_reward = State()
    task_stay_hours = State()
    task_max_users = State()
    x_task_target = State()
    x_task_title = State()
    x_task_reward = State()
    x_task_min_followers = State()
    x_task_min_age = State()
    x_task_stay_hours = State()
    x_task_max_users = State()
    tt_task_target = State()
    tt_task_title = State()
    tt_task_reward = State()
    tt_task_min_followers = State()
    tt_task_min_likes = State()
    tt_task_min_videos = State()
    tt_task_stay_hours = State()
    tt_task_max_users = State()
    edit_setting = State()
    edit_channel = State()
    user_lookup = State()
    user_balance_delta = State()
    broadcast_content = State()
    # Phase R-2: Referral, Commission, Tiers & Quests FSM states
    rr_simple_reward = State()
    rr_adv_min_tasks = State()
    rr_comm_base_pct = State()
    tier_add_title = State()
    tier_add_refs = State()
    tier_add_reward = State()
    tier_add_comm = State()
    tier_edit_value = State()
    quest_add_title = State()
    quest_add_platform = State()
    quest_add_target = State()
    quest_add_reward = State()
    quest_edit_value = State()
    # Phase P-1: Payment Methods FSM state
    pm_edit_value = State()
    # Phase A-2: AdsGram Monetization FSM state
    ads_edit_value = State()
    # Phase N-1: Daily Streak & TM FSM states
    streak_edit_rewards = State()
    streak_edit_req_count = State()
    streak_edit_time_tz = State()
    # Phase AF-1: Per-Task Audience Confirmation step
    task_audience_confirm = State()
    # Phase O-1: Client Order Marketplace FSM states
    order_worker_reward = State()
    order_hold_hours = State()
    order_reject_reason = State()
    order_pkg_edit_value = State()
    order_setting_edit = State()
    # Phase XR-1: xRocket Pay API Auto-Payout Hub FSM states
    xr_api_key = State()
    xr_min_withdraw = State()
    xr_max_auto_amount = State()
    xr_webhook_secret = State()
    xr_api_base_url = State()
    # Phase BC-1: Premium Emoji & Multi-Button Broadcast Studio FSM states
    broadcast_buttons = State()
    broadcast_schedule = State()
    broadcast_template_title = State()
    # Phase F-1: TM Shop & Promo Codes Hub FSM states
    tm_shop_edit_setting = State()
    promo_code_input = State()
    promo_amount_input = State()
    promo_max_claims_input = State()
    # Phase F-2: Client Deposits & Wallets FSM states
    order_dep_edit_setting = State()
    order_dep_adjust_balance = State()
    # Phase F-3: Anti-Leave & Weekly Sprint Hub FSM states
    antileave_max_warnings_input = State()
    sprint_edit_prizes = State()
    sprint_edit_min_scores = State()
    # Community & Social Links Admin Hub
    community_link_input = State()
    # Phase PC-1: Admin Payout Command Center FSM states
    pq_jump_page = State()
    pq_search_query = State()
    wd_reject_reason = State()
    xr_fee_pct = State()
    xr_fee_fixed = State()
    payout_stats_tz = State()
    # Phase G-1: Instagram (HikerAPI) & Rate Limits FSM states
    ig_api_key = State()
    ig_min_followers = State()
    ig_min_posts = State()
    rl_custom_value = State()
    ig_task_target = State()
    ig_task_title = State()
    ig_task_reward = State()
    ig_task_keyword = State()
    ig_task_max_users = State()
    # Phase TT-2: ScrapeCreators TikTok Hub FSM states
    tt_api_key = State()
    tt_min_followers = State()


# ------------------------------------------------------------------
# Helpers
# ------------------------------------------------------------------
async def _safe_edit(
    message: Message, text: str, reply_markup: InlineKeyboardMarkup
) -> None:
    try:
        await message.edit_text(
            text=text, reply_markup=reply_markup, disable_web_page_preview=True
        )
    except TelegramBadRequest as exc:
        if "message is not modified" in str(exc).lower():
            return
        await message.answer(
            text=text, reply_markup=reply_markup, disable_web_page_preview=True
        )


def _extract_channel_from_message(message: Message) -> tuple[str, str]:
    """
    Extract (normalized_chat_id, auto_title) from a forwarded channel message
    (supports both Telegram Bot API 7.0+ `forward_origin` and legacy `forward_from_chat`),
    or from text input (`@username`, `https://t.me/...`, or numeric `-100...` ID).
    """
    try:
        origin = getattr(message, "forward_origin", None)
        if origin is not None:
            origin_chat = getattr(origin, "chat", None)
            if origin_chat is not None and getattr(origin_chat, "id", None) is not None:
                return str(origin_chat.id), (getattr(origin_chat, "title", None) or "")
    except Exception as exc:
        logger.debug("Could not parse forward_origin: %s", exc)

    try:
        fwd_chat = getattr(message, "forward_from_chat", None)
        if fwd_chat is not None and getattr(fwd_chat, "id", None) is not None:
            return str(fwd_chat.id), (getattr(fwd_chat, "title", None) or "")
    except Exception as exc:
        logger.debug("Could not parse forward_from_chat: %s", exc)

    raw_text = (message.text or message.caption or "").strip()
    if not raw_text:
        return "", ""
    return normalize_channel_input(raw_text), ""


async def _verify_bot_is_admin(
    bot: Bot, raw_chat_id: str | int
) -> tuple[bool, Optional[str], Optional[str]]:
    """
    Verify the bot is an admin in the target channel so get_chat_member & chat_member work.
    Returns (is_admin, chat_title, error_reason). Never raises.
    """
    try:
        chat_id = parse_chat_id(str(raw_chat_id))
        chat = await bot.get_chat(chat_id=chat_id)
        me = await bot.get_me()
        member = await bot.get_chat_member(chat_id=chat.id, user_id=me.id)
        if member.status not in ADMIN_STATUSES:
            return False, chat.title, "The bot is in this channel, but is not an Administrator."
        return True, chat.title, None
    except Exception as exc:
        logger.warning("Bot admin verification failed for %s: %s", raw_chat_id, exc)
        return False, None, str(exc)


def _cancel_kb(back_cb: str = "admin_cancel") -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[[btn("Cancel", callback_data="admin_cancel", style="danger", emoji_key="back")]]
    )


async def _build_admin_dashboard(db: Database) -> tuple[str, InlineKeyboardMarkup]:
    stats = await db.get_admin_stats()
    pending_count = stats.get("pending_wd_count", 0)
    try:
        order_stats = await db.get_order_marketplace_stats()
        pending_orders = int(order_stats.get("pending_review", 0))
    except Exception:
        pending_orders = 0

    text = (
        f"{e('admin')} <b>Admin Control Center</b>\n\n"
        f"<blockquote>"
        f"{e('users')} <b>Total Users:</b> <b>{stats.get('total_users', 0)}</b>\n"
        f"{e('shield')} <b>Verified Users:</b> <b>{stats.get('verified_users', 0)}</b>\n"
        f"{e('banned')} <b>Dup-IP Refs Blocked:</b> <b>{stats.get('duplicate_ip_referrals_blocked', 0)}</b>\n"
        f"{e('clock')} <b>Active Monitored Tasks:</b> <b>{stats.get('active_monitored_tasks', 0)}</b>\n"
        f"{e('withdraw')} <b>Pending Withdrawals:</b> <b>{pending_count}</b> "
        f"(<code>${Decimal(stats.get('pending_wd_usdt', 0)):.4f} USDT</code>)\n"
        f"{e('rocket')} <b>Pending Client Orders:</b> <b>{pending_orders}</b>\n"
        f"{e('usdt')} <b>Total Paid USDT:</b> <code>${Decimal(stats.get('total_paid_usdt', 0)):.4f}</code>\n"
        f"{e('warning')} <b>Penalized Leaves:</b> <b>{stats.get('penalized_leaves', 0)}</b>"
        f"</blockquote>\n\n"
        f"Select a module below:"
    )
    markup = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                btn(
                    f"Payout Command Center ({pending_count})",
                    callback_data="admin:payouts",
                    style="success",
                    emoji_key="withdraw",
                ),
                btn(
                    "xRocket Auto-Payout",
                    callback_data="admin:xrocket",
                    style="primary",
                    emoji_key="rocket",
                ),
            ],
            [
                btn(
                    f"Client Orders Hub ({pending_orders})",
                    callback_data="admin:orders",
                    style="success" if pending_orders > 0 else "primary",
                    emoji_key="rocket",
                ),
            ],
            [
                btn("Force-Join Channels", callback_data="admin:fc", style="primary", emoji_key="channel"),
                btn("Task Manager", callback_data="admin:tasks", style="primary", emoji_key="tasks"),
            ],
            [
                btn("Referral & Rewards", callback_data="admin:rr", style="success", emoji_key="gift"),
                btn("AdsGram Ads", callback_data="admin:ads", style="primary", emoji_key="fire"),
            ],
            [
                btn("Daily Streak & TM", callback_data="admin:streak", style="success", emoji_key="sparkles"),
                btn("Anti-Fraud & Device Lock", callback_data="admin:af", style="danger", emoji_key="shield"),
            ],
            [
                btn("TM Shop & Swap", callback_data="admin:tmshop", style="success", emoji_key="coin"),
                btn("Promo Codes", callback_data="admin:promos", style="primary", emoji_key="gift"),
            ],
            [
                btn("Weekly Sprint Hub", callback_data="admin:sprint", style="success", emoji_key="trophy"),
                btn("Anti-Leave & Health", callback_data="admin:antileave", style="danger", emoji_key="shield"),
            ],
            [
                btn("Community & Social Links", callback_data="admin:links", style="primary", emoji_key="channel"),
            ],
            [
                btn("Instagram (HikerAPI) 📸", callback_data="admin:ig", style="primary", emoji_key="sparkles"),
                btn("Rate Limits & Timers ⏱", callback_data="admin:ratelimits", style="primary", emoji_key="clock"),
            ],
            [
                btn("Settings & Channels", callback_data="admin:settings", style="primary", emoji_key="settings"),
                btn("User Manager", callback_data="admin:users", style="primary", emoji_key="users"),
            ],
            [
                btn("Broadcast", callback_data="admin:broadcast", style="primary", emoji_key="megaphone"),
                btn("Refresh Stats", callback_data="menu:admin", style="primary", emoji_key="refresh"),
            ],
            [
                btn("Back to User Menu", callback_data="menu:dashboard", style="danger", emoji_key="back"),
            ],
        ]
    )
    return text, markup


# ------------------------------------------------------------------
# Admin Dashboard & Global FSM Cancel
# ------------------------------------------------------------------
@admin_router.callback_query(StateFilter("*"), F.data == "admin_cancel")
async def cb_admin_cancel(
    callback: CallbackQuery, db: Database, state: FSMContext
) -> None:
    await state.clear()
    if callback.message:
        text, markup = await _build_admin_dashboard(db)
        await _safe_edit(callback.message, text, markup)
    await callback.answer("Cancelled.")


@admin_router.callback_query(StateFilter("*"), F.data == "menu:admin")
async def cb_admin_dashboard(
    callback: CallbackQuery, db: Database, state: FSMContext
) -> None:
    await state.clear()
    if not callback.message:
        return
    text, markup = await _build_admin_dashboard(db)
    await _safe_edit(callback.message, text, markup)
    await callback.answer()


# ------------------------------------------------------------------
# Admin Payout Command Center (Phase PC-1)
# ------------------------------------------------------------------
_REJECT_PRESETS: dict[str, str] = {
    "dup": "Duplicate / Multi-Account",
    "left": "Left Task Channel Early",
    "wallet": "Invalid Wallet / UID",
    "bot": "Suspicious / Bot Activity",
}

_PQ_STATUS_CYCLE = ["pending", "paid", "processing", "rejected", "all"]
_PQ_METHOD_CYCLE = ["all", "xrocket", "binance_uid", "bep20"]
_PQ_TRUST_CYCLE = ["all", "organic", "duplicate"]
_PQ_DAYS_CYCLE = [0, 1, 7, 30]

_PQ_DEFAULT_FILTER: dict[str, Any] = {
    "status": "pending",
    "method": "all",
    "trust": "all",
    "days": 0,
    "search": "",
    "page": 1,
}


def _admin_label(user_obj: Any) -> str:
    if not user_obj:
        return "Admin"
    uname = getattr(user_obj, "username", None)
    if uname:
        return f"@{uname}"
    fname = getattr(user_obj, "first_name", None) or getattr(user_obj, "full_name", None)
    if fname:
        return str(fname)[:64]
    uid = getattr(user_obj, "id", None)
    return f"Admin #{uid}" if uid else "Admin"


def _fmt_ts(dt: Any, tz_name: str = "UTC") -> str:
    if not dt:
        return "N/A"
    if isinstance(dt, datetime):
        try:
            d = dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
            return d.astimezone(ZoneInfo(tz_name)).strftime("%Y-%m-%d %H:%M")
        except Exception:
            return dt.strftime("%Y-%m-%d %H:%M")
    return str(dt)[:16]


async def _get_pq_filter(state: FSMContext) -> dict[str, Any]:
    data = await state.get_data()
    raw = data.get("pq_filter")
    if not isinstance(raw, dict):
        return dict(_PQ_DEFAULT_FILTER)
    merged = dict(_PQ_DEFAULT_FILTER)
    merged.update(raw)
    return merged


async def _save_pq_filter(state: FSMContext, pq: dict[str, Any]) -> None:
    await state.update_data(pq_filter=pq)


async def _get_payout_tz(db: Database) -> str:
    raw = (await db.get_setting("payout_stats_timezone", "UTC") or "UTC").strip()
    try:
        ZoneInfo(raw)
        return raw
    except Exception:
        return "UTC"


async def _build_payout_hub(
    db: Database, extra_banner: Optional[str] = None
) -> tuple[str, InlineKeyboardMarkup]:
    settings = await db.get_all_settings()
    tz_name = db._safe_tz_name(settings.get("payout_stats_timezone", "UTC"))
    summary = await db.get_payout_financial_summary(tz_name=tz_name)

    try:
        fee_pct = Decimal(str(settings.get("xrocket_fee_pct", "0")).strip() or "0")
    except Exception:
        fee_pct = Decimal("0")
    try:
        fee_fixed = Decimal(str(settings.get("xrocket_fee_fixed", "0")).strip() or "0")
    except Exception:
        fee_fixed = Decimal("0")

    today = summary["today"]
    all_t = summary["all_time"]
    banner_block = f"{extra_banner}\n\n" if extra_banner else ""

    text = (
        f"{e('withdraw')} <b>Admin Payout Command Center</b>\n\n"
        f"{banner_block}"
        f"<blockquote>"
        f"⏳ <b>Pending Queue:</b> <b>{summary['pending_count']}</b> requests "
        f"(<code>${summary['pending_gross_total']:.4f} USDT</code>)\n"
        f"💸 <b>Paid Today ({escape(summary['today_date'])}):</b> <b>{today['paid_count']}</b> payouts | "
        f"<code>${today['net_paid_total']:.4f}</code> Net "
        f"(<code>${today['fee_total']:.4f}</code> fees)\n"
        f"📊 <b>Paid All-Time:</b> <b>{all_t['paid_count']}</b> payouts | "
        f"<code>${all_t['net_paid_total']:.4f}</code> Net\n"
        f"⚡ <b>xRocket Fee:</b> <code>{fee_pct:g}% + ${fee_fixed:.4f}</code> | "
        f"<b>TZ:</b> <code>{escape(tz_name)}</code>"
        f"</blockquote>"
    )

    markup = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                btn(
                    f"Review Pending ({summary['pending_count']})",
                    callback_data="admin:pq:open:pending",
                    style="success",
                    emoji_key="template",
                ),
                btn(
                    "All Payouts (1-by-1)",
                    callback_data="admin:pq:open:all",
                    style="primary",
                    emoji_key="withdraw",
                ),
            ],
            [
                btn(
                    "Search Payout",
                    callback_data="admin:pq:search",
                    style="primary",
                    emoji_key="copy",
                ),
                btn(
                    "Daily Spend & Totals",
                    callback_data="admin:payouts:stats",
                    style="primary",
                    emoji_key="chart",
                ),
            ],
            [
                btn(
                    "Admin Audit Report",
                    callback_data="admin:payouts:audit:0",
                    style="primary",
                    emoji_key="shield",
                ),
                btn(
                    "xRocket Fee & Settings",
                    callback_data="admin:payouts:settings",
                    style="primary",
                    emoji_key="settings",
                ),
            ],
            [
                btn("Back to Admin", callback_data="menu:admin", style="danger", emoji_key="back"),
            ],
        ]
    )
    return text, markup


async def _render_pq_card(
    db: Database,
    pq: dict[str, Any],
    extra_banner: Optional[str] = None,
) -> tuple[str, InlineKeyboardMarkup, dict[str, Any]]:
    tz_name = await _get_payout_tz(db)
    res = await db.query_withdrawals_paginated(
        status=str(pq.get("status", "pending")),
        method=str(pq.get("method", "all")),
        trust=str(pq.get("trust", "all")),
        days=int(pq.get("days", 0) or 0),
        search_query=str(pq.get("search", "") or "") or None,
        page=int(pq.get("page", 1) or 1),
        per_page=1,
        tz_name=tz_name,
    )
    items = res["items"]
    total = int(res["total"])
    page = int(res["page"])
    total_pages = int(res["total_pages"])
    pq_updated = {**pq, "page": page}

    st_labels = {
        "pending": "Pending",
        "paid": "Paid",
        "processing": "Processing",
        "rejected": "Rejected",
        "all": "All",
    }
    m_labels = {
        "all": "All",
        "xrocket": "xRocket",
        "binance_uid": "Binance",
        "bep20": "BEP-20",
    }
    tr_labels = {
        "all": "All",
        "organic": "Organic",
        "duplicate": "Flagged",
    }
    d_labels = {0: "All", 1: "Today", 7: "7d", 30: "30d"}

    cur_st = st_labels.get(str(pq_updated.get("status", "pending")), "Pending")
    cur_m = m_labels.get(str(pq_updated.get("method", "all")), "All")
    cur_tr = tr_labels.get(str(pq_updated.get("trust", "all")), "All")
    cur_d = d_labels.get(int(pq_updated.get("days", 0) or 0), "All")
    search_q = str(pq_updated.get("search", "") or "").strip()

    banner_block = f"{extra_banner}\n\n" if extra_banner else ""
    search_line = f"🔍 <b>Search:</b> <code>{escape(search_q)}</code>\n" if search_q else ""

    rows: list[list[Any]] = []

    if not items:
        text = (
            f"{e('withdraw')} <b>Payout Queue • 0 Results</b>\n\n"
            f"{banner_block}"
            f"<blockquote>"
            f"{search_line}"
            f"<b>Filters:</b> Status: <code>{cur_st}</code> | Method: <code>{cur_m}</code> | "
            f"Trust: <code>{cur_tr}</code> | Time: <code>{cur_d}</code>\n\n"
            f"{e('verified')} No withdrawals match the active filters."
            f"</blockquote>"
        )
    else:
        wd = items[0]
        wd_id = int(wd["id"])
        wd_status = str(wd.get("status") or "pending").lower()
        status_badge_map = {
            "pending": "⏳ PENDING",
            "paid": "✅ PAID",
            "approved": "✅ PAID",
            "processing": "⚙️ PROCESSING",
            "rejected": "❌ REJECTED",
        }
        status_badge = status_badge_map.get(wd_status, wd_status.upper())

        uname = f"@{wd['username']}" if wd.get("username") else "N/A"
        fname = str(wd.get("full_name") or "User")
        trust_raw = str(wd.get("trust_status") or "organic").lower()
        trust_badge = (
            "🟢 Organic"
            if trust_raw in ("organic", "whitelisted")
            else f"🟡 {escape(trust_raw.title())}"
        )
        warnings_n = int(wd.get("warning_count") or 0)
        prior_cnt = int(wd.get("user_paid_count") or 0)
        prior_sum = float(wd.get("user_paid_sum") or 0)

        method = normalize_payment_method(wd.get("payment_method") or "bep20")
        is_xrocket = method == "xrocket"
        is_uid = method == "binance_uid"
        gross = Decimal(wd["gross_amount"] if wd.get("gross_amount") is not None else wd["amount"])
        fee = Decimal(wd.get("fee_amount") or 0)
        net = Decimal(wd["net_amount"]) if wd.get("net_amount") is not None else (gross - fee)
        method_label = (
            "xRocket Wallet ⚡"
            if is_xrocket
            else ("Binance Pay (UID)" if is_uid else "USDT (BEP-20)")
        )
        dest_label = "Telegram ID" if is_xrocket else ("Binance UID" if is_uid else "BEP-20 Address")
        copy_label = "Copy TG ID" if is_xrocket else ("Copy Binance UID" if is_uid else "Copy BEP-20")
        req_ts = _fmt_ts(wd.get("created_at"), tz_name)

        processed_block = ""
        if wd_status != "pending":
            p_by = str(wd.get("processed_by_name") or "").strip() or (
                "Auto-System" if not wd.get("processed_by") else f"Admin #{wd.get('processed_by')}"
            )
            p_mode = str(wd.get("processed_mode") or "manual")
            p_at = _fmt_ts(wd.get("processed_at") or wd.get("paid_at"), tz_name)
            extra_lines = [
                f"\n<b>Processed by:</b> <b>{escape(p_by)}</b> (<code>{escape(p_mode)}</code>)",
                f"<b>Processed at:</b> <code>{escape(p_at)}</code>",
            ]
            if wd_status == "rejected" and wd.get("reject_reason"):
                extra_lines.append(
                    f"<b>Reject Reason:</b> <code>{escape(str(wd['reject_reason'])[:240])}</code>"
                )
            ext_ref = wd.get("external_payout_id") or wd.get("tx_hash")
            if ext_ref:
                extra_lines.append(f"<b>Ref / Tx:</b> <code>{escape(str(ext_ref)[:120])}</code>")
            processed_block = "\n".join(extra_lines)
        elif wd.get("provider_error"):
            processed_block = (
                f"\n{e('warning')} <b>Last Note:</b> "
                f"<code>{escape(str(wd['provider_error'])[:180])}</code>"
            )

        text = (
            f"💸 <b>Payout Request #{wd_id} • Page {page} / {total_pages}</b>\n"
            f"<b>Status:</b> {status_badge}"
            + (f"  |  🔍 <code>{escape(search_q)}</code>" if search_q else "")
            + f"\n\n{banner_block}"
            f"<blockquote>"
            f"{e('user')} <b>User:</b> {escape(fname)} ({escape(uname)}) • <code>{wd['user_id']}</code>\n"
            f"{e('shield')} <b>Trust:</b> {trust_badge} | <b>Health:</b> <code>{warnings_n}/5 Warnings</code>\n"
            f"<b>History:</b> Prior Paid: <b>{prior_cnt}</b> payouts / <code>${prior_sum:.4f}</code> | "
            f"Bal: <code>${Decimal(wd['balance']):.4f}</code>\n"
            f"────────────────────\n"
            f"{e('usdt')} <b>Gross:</b> <code>${gross:.4f}</code> | <b>Fee:</b> <code>${fee:.4f}</code>\n"
            f"{e('money_bag')} <b>Net to Send:</b> <code>${net:.4f} USDT</code>\n"
            f"────────────────────\n"
            f"{e('bsc')} <b>Method:</b> <b>{escape(method_label)}</b>\n"
            f"<b>{dest_label}:</b> <code>{escape(str(wd['wallet_bep20']))}</code>\n"
            f"{e('clock')} <b>Requested:</b> <code>{escape(req_ts)}</code>"
            f"{processed_block}"
            f"</blockquote>"
        )

        rows.append([btn(copy_label, copy_text=str(wd["wallet_bep20"]), style="primary", emoji_key="copy")])

        if wd_status == "pending":
            if is_xrocket:
                rows.append(
                    [
                        btn(
                            "Pay via xRocket ⚡",
                            callback_data=f"wd_xrocket_pay:{wd_id}",
                            style="success",
                            emoji_key="bolt",
                        ),
                        btn(
                            "Mark Manual Paid ✅",
                            callback_data=f"wd_approve_notx:{wd_id}",
                            style="primary",
                            emoji_key="check",
                        ),
                    ]
                )
            elif is_uid:
                rows.append(
                    [
                        btn(
                            "Mark Paid ✅",
                            callback_data=f"wd_approve_notx:{wd_id}",
                            style="success",
                            emoji_key="check",
                        ),
                        btn(
                            "Paid + Order ID",
                            callback_data=f"wd_approve:{wd_id}",
                            style="primary",
                            emoji_key="tx_hash",
                        ),
                    ]
                )
            else:
                rows.append(
                    [
                        btn(
                            "Mark Paid ✅",
                            callback_data=f"wd_approve_notx:{wd_id}",
                            style="success",
                            emoji_key="check",
                        ),
                        btn(
                            "Paid + TxHash",
                            callback_data=f"wd_approve:{wd_id}",
                            style="primary",
                            emoji_key="tx_hash",
                        ),
                    ]
                )
            rows.append(
                [
                    btn(
                        "Reject & Refund ❌",
                        callback_data=f"wd_reject:{wd_id}",
                        style="danger",
                        emoji_key="error",
                    )
                ]
            )

    # Filter Controls (2 compact rows of 1-tap cyclers)
    rows.append(
        [
            btn(f"Status: {cur_st}", callback_data="admin:pq:cycle:status", style="primary"),
            btn(f"Method: {cur_m}", callback_data="admin:pq:cycle:method", style="primary"),
        ]
    )
    rows.append(
        [
            btn(f"Trust: {cur_tr}", callback_data="admin:pq:cycle:trust", style="primary"),
            btn(f"Time: {cur_d}", callback_data="admin:pq:cycle:days", style="primary"),
        ]
    )

    # 1-by-1 Pager Row
    if total > 0:
        prev_p = total_pages if page <= 1 else page - 1
        next_p = 1 if page >= total_pages else page + 1
        rows.append(
            [
                btn("◀ Prev", callback_data=f"admin:pq:page:{prev_p}", style="primary"),
                btn(f"📄 {page} / {total_pages}", callback_data="admin:pq:jump", style="primary"),
                btn("Next ▶", callback_data=f"admin:pq:page:{next_p}", style="primary"),
            ]
        )

    # Bottom Row
    bottom_row = []
    if search_q:
        bottom_row.append(btn("Clear Search ✖", callback_data="admin:pq:clear_search", style="danger"))
    else:
        bottom_row.append(btn("Search 🔍", callback_data="admin:pq:search", style="primary"))
    bottom_row.append(btn("Refresh 🔄", callback_data="admin:pq:refresh", style="primary"))
    bottom_row.append(btn("Payout Hub", callback_data="admin:payouts", style="danger", emoji_key="back"))
    rows.append(bottom_row)

    return text, InlineKeyboardMarkup(inline_keyboard=rows), pq_updated


async def _finalize_withdrawal_approval(
    bot: Bot,
    db: Database,
    wd_id: int,
    tx_hash: Optional[str],
    admin_id: Optional[int] = None,
    admin_name: Optional[str] = None,
) -> Optional[dict[str, Any]]:
    wd = await db.approve_withdrawal_atomic(
        wd_id=wd_id,
        tx_hash=tx_hash,
        processed_by=admin_id,
        processed_by_name=admin_name,
        processed_mode="admin_manual",
    )
    if not wd:
        return None

    gross_amount = Decimal(wd["gross_amount"] if wd.get("gross_amount") is not None else wd["amount"])
    fee_amount = Decimal(wd.get("fee_amount") or 0)
    net_amount = Decimal(wd["net_amount"]) if wd.get("net_amount") is not None else (gross_amount - fee_amount)
    method = normalize_payment_method(wd.get("payment_method") or "bep20")
    is_uid = method == "binance_uid"
    is_xr = method == "xrocket"
    method_title = format_method_title(method, fee_amount)
    dest_label = "Telegram ID" if is_xr else ("Binance UID" if is_uid else "BEP-20 Address")
    wallet = escape(str(wd["wallet_bep20"]))
    tx_clean = tx_hash.strip() if tx_hash else None
    tx_url = f"https://bscscan.com/tx/{tx_clean}" if (tx_clean and not is_uid and not is_xr) else None
    ref_label = "Transfer / Order ID" if is_uid else "TxHash"

    # Notify user
    user_lines = [
        f"{e('success')} <b>Withdrawal Approved!</b>\n",
        f"<blockquote>"
        f"{e('bsc')} <b>Method:</b> <b>{escape(method_title)}</b>\n"
        f"{e('usdt')} <b>Gross:</b> <code>${gross_amount:.4f}</code> | "
        f"<b>Fee:</b> <code>${fee_amount:.4f}</code>\n"
        f"{e('money_bag')} <b>Net Paid:</b> <code>${net_amount:.4f} USDT</code>\n"
        f"{e('withdraw')} <b>{dest_label}:</b> <code>{wallet}</code>"
        + (f"\n{e('tx_hash')} <b>{ref_label}:</b> <code>{escape(tx_clean)}</code>" if tx_clean else "")
        + "</blockquote>",
    ]
    user_kb_rows = []
    if tx_url:
        user_kb_rows.append([btn("View on BscScan", url=tx_url, style="primary", emoji_key="bsc")])
    user_kb_rows.append([btn("Back to Menu", callback_data="menu:dashboard", style="primary", emoji_key="home")])

    try:
        await bot.send_message(
            chat_id=wd["user_id"],
            text="\n".join(user_lines),
            reply_markup=InlineKeyboardMarkup(inline_keyboard=user_kb_rows),
            disable_web_page_preview=True,
        )
    except Exception as exc:
        logger.debug("Could not notify user %s about approved withdrawal: %s", wd["user_id"], exc)

    # Post rich Live Payout Proof to Payout Channel
    user_row = await db.get_user(wd["user_id"])
    await post_payout_proof(
        bot=bot,
        db=db,
        user_id=wd["user_id"],
        amount=net_amount,
        wallet=wd["wallet_bep20"],
        tx_hash=tx_clean,
        user_row=user_row,
        payment_method=method,
    )

    # Publish real-time updates for Mini App clients (best-effort)
    try:
        current_bal = float(Decimal(user_row["balance"])) if user_row else None
        await publish_user_event(
            wd["user_id"],
            "withdrawal_updated",
            {
                "id": wd["id"],
                "status": "paid",
                "payment_method": method,
                "net_amount": float(net_amount),
                "tx_hash": tx_clean,
                "balance": current_bal,
            },
        )
        masked_user = mask_display_name(
            user_row.get("full_name") if user_row else None,
            user_row.get("username") if user_row else None,
        )
        created_dt = wd.get("processed_at") or wd.get("created_at") or datetime.now(timezone.utc)
        if isinstance(created_dt, datetime):
            if created_dt.tzinfo is None:
                created_dt = created_dt.replace(tzinfo=timezone.utc)
            created_iso = created_dt.astimezone(timezone.utc).isoformat()
        else:
            created_iso = str(created_dt)
        await publish_global_event(
            "new_payout",
            {
                "masked_user": masked_user,
                "amount": float(net_amount),
                "payment_method": method,
                "tx_hash": tx_clean if (not is_uid and not is_xr) else None,
                "created_at": created_iso,
            },
        )
    except Exception as exc:
        logger.debug("Could not publish approved withdrawal realtime events: %s", exc)

    return wd


async def _execute_withdrawal_rejection(
    bot: Bot,
    db: Database,
    wd_id: int,
    reason: str,
    admin_id: int,
    admin_name: str,
) -> Optional[dict[str, Any]]:
    reason_clean = (reason or "Rejected by Admin").strip()[:500]
    wd = await db.reject_withdrawal_and_refund_atomic(
        wd_id=wd_id,
        reject_reason=reason_clean,
        processed_by=admin_id,
        processed_by_name=admin_name,
        processed_mode="admin_reject",
    )
    if not wd:
        return None

    gross_amount = Decimal(
        wd["refunded_amount"]
        if wd.get("refunded_amount") is not None
        else (wd["gross_amount"] if wd.get("gross_amount") is not None else wd["amount"])
    )
    new_balance = Decimal(wd["new_balance"])
    method = normalize_payment_method(wd.get("payment_method") or "bep20")
    method_label = (
        "xRocket Wallet"
        if method == "xrocket"
        else ("Binance Pay (UID)" if method == "binance_uid" else "USDT (BEP-20)")
    )

    try:
        await bot.send_message(
            chat_id=wd["user_id"],
            text=(
                f"<b>❌ Withdrawal Request #{wd_id} Rejected</b>\n"
                f"<blockquote>\n"
                f"💰 <b>Refunded to Vault:</b> <code>+${gross_amount:.4f} USDT</code>\n"
                f"🌐 <b>Method:</b> {escape(method_label)}\n"
                f"📝 <b>Reason:</b> {escape(reason_clean)}\n"
                f"</blockquote>\n"
                f"<i>Your full balance has been safely returned to your Task Mine vault.</i>"
            ),
            disable_web_page_preview=True,
        )
    except Exception as exc:
        logger.debug("Could not notify user %s about rejected withdrawal #%s: %s", wd["user_id"], wd_id, exc)

    try:
        await publish_user_event(
            int(wd["user_id"]),
            "withdrawal_updated",
            {
                "id": int(wd["id"]),
                "status": "rejected",
                "reject_reason": reason_clean,
                "tx_hash": None,
                "balance": float(new_balance),
            },
        )
        await publish_user_event(
            int(wd["user_id"]),
            "balance_updated",
            {
                "balance": float(new_balance),
                "reason": "withdrawal_rejected",
                "amount": float(gross_amount),
            },
        )
    except Exception as exc:
        logger.debug("Could not publish rejected withdrawal realtime event: %s", exc)

    return wd


# --- A. Payout Command Center Home ---
@admin_router.callback_query(StateFilter("*"), F.data == "admin:payouts")
async def cb_admin_payout_hub(
    callback: CallbackQuery, db: Database, state: FSMContext
) -> None:
    await state.set_state(None)
    if callback.message:
        text, kb = await _build_payout_hub(db)
        await _safe_edit(callback.message, text, kb)
    await callback.answer()


# --- B. 1-by-1 Paginated Queue + Filters ---
@admin_router.callback_query(StateFilter("*"), F.data.startswith("admin:wd:page:"))
async def cb_admin_wd_queue_alias(
    callback: CallbackQuery, db: Database, state: FSMContext
) -> None:
    await state.set_state(None)
    if not callback.message:
        return
    raw_p = callback.data.split(":")[-1]
    page_num = (int(raw_p) + 1) if raw_p.isdigit() else 1
    pq = {**_PQ_DEFAULT_FILTER, "status": "pending", "page": max(1, page_num)}
    text, kb, pq_saved = await _render_pq_card(db, pq)
    await _save_pq_filter(state, pq_saved)
    await _safe_edit(callback.message, text, kb)
    await callback.answer()


@admin_router.callback_query(StateFilter("*"), F.data.startswith("admin:pq:open:"))
async def cb_admin_pq_open(
    callback: CallbackQuery, db: Database, state: FSMContext
) -> None:
    await state.set_state(None)
    if not callback.message:
        return
    mode = callback.data.split(":")[-1]
    pq = dict(_PQ_DEFAULT_FILTER)
    pq["status"] = "pending" if mode == "pending" else "all"
    text, kb, pq_saved = await _render_pq_card(db, pq)
    await _save_pq_filter(state, pq_saved)
    await _safe_edit(callback.message, text, kb)
    await callback.answer()


@admin_router.callback_query(StateFilter("*"), F.data.startswith("admin:pq:page:"))
async def cb_admin_pq_page(
    callback: CallbackQuery, db: Database, state: FSMContext
) -> None:
    await state.set_state(None)
    if not callback.message:
        return
    raw_p = callback.data.split(":")[-1]
    pq = await _get_pq_filter(state)
    pq["page"] = int(raw_p) if raw_p.isdigit() and int(raw_p) > 0 else 1
    text, kb, pq_saved = await _render_pq_card(db, pq)
    await _save_pq_filter(state, pq_saved)
    await _safe_edit(callback.message, text, kb)
    await callback.answer()


@admin_router.callback_query(StateFilter("*"), F.data.startswith("admin:pq:cycle:"))
async def cb_admin_pq_cycle(
    callback: CallbackQuery, db: Database, state: FSMContext
) -> None:
    await state.set_state(None)
    if not callback.message:
        return
    field = callback.data.split(":")[-1]
    pq = await _get_pq_filter(state)
    if field == "status":
        cur = str(pq.get("status", "pending"))
        idx = _PQ_STATUS_CYCLE.index(cur) if cur in _PQ_STATUS_CYCLE else 0
        pq["status"] = _PQ_STATUS_CYCLE[(idx + 1) % len(_PQ_STATUS_CYCLE)]
    elif field == "method":
        cur = str(pq.get("method", "all"))
        idx = _PQ_METHOD_CYCLE.index(cur) if cur in _PQ_METHOD_CYCLE else 0
        pq["method"] = _PQ_METHOD_CYCLE[(idx + 1) % len(_PQ_METHOD_CYCLE)]
    elif field == "trust":
        cur = str(pq.get("trust", "all"))
        idx = _PQ_TRUST_CYCLE.index(cur) if cur in _PQ_TRUST_CYCLE else 0
        pq["trust"] = _PQ_TRUST_CYCLE[(idx + 1) % len(_PQ_TRUST_CYCLE)]
    elif field == "days":
        cur = int(pq.get("days", 0) or 0)
        idx = _PQ_DAYS_CYCLE.index(cur) if cur in _PQ_DAYS_CYCLE else 0
        pq["days"] = _PQ_DAYS_CYCLE[(idx + 1) % len(_PQ_DAYS_CYCLE)]
    pq["page"] = 1
    text, kb, pq_saved = await _render_pq_card(db, pq)
    await _save_pq_filter(state, pq_saved)
    await _safe_edit(callback.message, text, kb)
    await callback.answer()


@admin_router.callback_query(StateFilter("*"), F.data == "admin:pq:refresh")
async def cb_admin_pq_refresh(
    callback: CallbackQuery, db: Database, state: FSMContext
) -> None:
    await state.set_state(None)
    if not callback.message:
        return
    pq = await _get_pq_filter(state)
    text, kb, pq_saved = await _render_pq_card(db, pq)
    await _save_pq_filter(state, pq_saved)
    await _safe_edit(callback.message, text, kb)
    await callback.answer("Refreshed.")


@admin_router.callback_query(StateFilter("*"), F.data == "admin:pq:clear_search")
async def cb_admin_pq_clear_search(
    callback: CallbackQuery, db: Database, state: FSMContext
) -> None:
    await state.set_state(None)
    if not callback.message:
        return
    pq = await _get_pq_filter(state)
    pq["search"] = ""
    pq["page"] = 1
    text, kb, pq_saved = await _render_pq_card(db, pq)
    await _save_pq_filter(state, pq_saved)
    await _safe_edit(callback.message, text, kb)
    await callback.answer("Search cleared.")


@admin_router.callback_query(StateFilter("*"), F.data == "admin:pq:jump")
async def cb_admin_pq_jump(callback: CallbackQuery, state: FSMContext) -> None:
    await state.set_state(AdminStates.pq_jump_page)
    if callback.message:
        await _safe_edit(
            callback.message,
            (
                f"📄 <b>Jump to Page #</b>\n\n"
                f"<blockquote>Send the page number you want to jump to (e.g. <code>5</code>):</blockquote>"
            ),
            InlineKeyboardMarkup(
                inline_keyboard=[
                    [btn("Cancel", callback_data="admin:pq:refresh", style="danger", emoji_key="back")]
                ]
            ),
        )
    await callback.answer()


@admin_router.message(AdminStates.pq_jump_page)
async def msg_admin_pq_jump(message: Message, db: Database, state: FSMContext) -> None:
    raw = (message.text or "").strip()
    if not raw.isdigit() or int(raw) < 1:
        await message.answer(
            f"{e('warning')} Please send a valid positive page number (e.g. <code>3</code>).",
            reply_markup=InlineKeyboardMarkup(
                inline_keyboard=[
                    [btn("Cancel", callback_data="admin:pq:refresh", style="danger", emoji_key="back")]
                ]
            ),
        )
        return
    pq = await _get_pq_filter(state)
    pq["page"] = int(raw)
    await state.set_state(None)
    text, kb, pq_saved = await _render_pq_card(db, pq)
    await _save_pq_filter(state, pq_saved)
    await message.answer(text, reply_markup=kb, disable_web_page_preview=True)


# --- E. Search Payout ---
@admin_router.callback_query(StateFilter("*"), F.data == "admin:pq:search")
async def cb_admin_pq_search(callback: CallbackQuery, state: FSMContext) -> None:
    await state.set_state(AdminStates.pq_search_query)
    if callback.message:
        await _safe_edit(
            callback.message,
            (
                f"🔍 <b>Search Payouts</b>\n\n"
                f"<blockquote>Send Withdrawal <code>#ID</code>, <code>User ID</code>, "
                f"<code>@username</code>, <code>Wallet address</code>, or <code>xRocket Payout ID</code> to search:</blockquote>"
            ),
            InlineKeyboardMarkup(
                inline_keyboard=[
                    [btn("Cancel", callback_data="admin:payouts", style="danger", emoji_key="back")]
                ]
            ),
        )
    await callback.answer()


@admin_router.message(AdminStates.pq_search_query)
async def msg_admin_pq_search(message: Message, db: Database, state: FSMContext) -> None:
    q = (message.text or "").strip()
    if not q:
        await message.answer(
            f"{e('warning')} Please enter a search query.",
            reply_markup=InlineKeyboardMarkup(
                inline_keyboard=[
                    [btn("Cancel", callback_data="admin:payouts", style="danger", emoji_key="back")]
                ]
            ),
        )
        return
    pq = await _get_pq_filter(state)
    pq["status"] = "all"
    pq["method"] = "all"
    pq["trust"] = "all"
    pq["days"] = 0
    pq["search"] = q[:120]
    pq["page"] = 1
    await state.set_state(None)
    text, kb, pq_saved = await _render_pq_card(db, pq)
    await _save_pq_filter(state, pq_saved)
    await message.answer(text, reply_markup=kb, disable_web_page_preview=True)


# --- D. Manual Approve Recording ---
@admin_router.callback_query(StateFilter("*"), F.data.startswith("wd_approve:"))
async def cb_wd_approve_start(
    callback: CallbackQuery, db: Database, state: FSMContext
) -> None:
    if not callback.message:
        return
    raw_id = callback.data.split(":")[-1]
    if not raw_id.isdigit():
        await callback.answer("Invalid withdrawal ID.", show_alert=True)
        return

    wd_id = int(raw_id)
    wd = await db.get_withdrawal_by_id(wd_id)
    if not wd or wd["status"] != "pending":
        await callback.answer("This withdrawal has already been processed.", show_alert=True)
        return

    method = normalize_payment_method(wd.get("payment_method") or "bep20")
    is_uid = method == "binance_uid"
    gross_amount = Decimal(wd["gross_amount"] if wd.get("gross_amount") is not None else wd["amount"])
    fee_amount = Decimal(wd.get("fee_amount") or 0)
    net_amount = Decimal(wd["net_amount"]) if wd.get("net_amount") is not None else (gross_amount - fee_amount)
    method_title = format_method_title(method, fee_amount)
    dest_label = "Binance UID" if is_uid else "BEP-20 Address"

    await state.set_state(AdminStates.wd_tx_hash)
    await state.update_data(wd_id=wd_id, wd_method=method)
    prompt_line = (
        "Paste an optional <b>Binance Transfer / Order ID</b> below, or tap <b>1-Tap Instant Approve</b>:"
        if is_uid
        else "Paste the <b>BscScan TxHash</b> below, or approve without a TxHash:"
    )
    instant_btn_label = "1-Tap Instant Approve" if is_uid else "Approve Without TxHash"
    text = (
        f"{e('tx_hash')} <b>Approve Withdrawal #{wd_id}</b>\n\n"
        f"<blockquote>"
        f"{e('bsc')} <b>Method:</b> <b>{escape(method_title)}</b>\n"
        f"{e('usdt')} <b>Gross:</b> <code>${gross_amount:.4f}</code> | "
        f"<b>Fee:</b> <code>${fee_amount:.4f}</code>\n"
        f"{e('money_bag')} <b>Net to Send:</b> <code>${net_amount:.4f} USDT</code>\n"
        f"{e('withdraw')} <b>{dest_label}:</b> <code>{escape(str(wd['wallet_bep20']))}</code>"
        f"</blockquote>\n\n"
        f"{prompt_line}"
    )
    markup = InlineKeyboardMarkup(
        inline_keyboard=[
            [btn(instant_btn_label, callback_data=f"wd_approve_notx:{wd_id}", style="success", emoji_key="success")],
            [btn("Cancel", callback_data="admin:pq:refresh", style="danger", emoji_key="back")],
        ]
    )
    await _safe_edit(callback.message, text, markup)
    await callback.answer()


@admin_router.callback_query(StateFilter("*"), F.data.startswith("wd_approve_notx:"))
async def cb_wd_approve_notx(
    callback: CallbackQuery, db: Database, bot: Bot, state: FSMContext
) -> None:
    await state.set_state(None)
    if not callback.message:
        return
    raw_id = callback.data.split(":")[-1]
    if not raw_id.isdigit():
        await callback.answer("Invalid withdrawal ID.", show_alert=True)
        return
    wd_id = int(raw_id)
    admin_id = callback.from_user.id if callback.from_user else None
    admin_name = _admin_label(callback.from_user)

    wd = await _finalize_withdrawal_approval(
        bot, db, wd_id, tx_hash=None, admin_id=admin_id, admin_name=admin_name
    )
    if not wd:
        await callback.answer("Withdrawal already processed.", show_alert=True)
        return

    gross = Decimal(wd["gross_amount"] if wd.get("gross_amount") is not None else wd["amount"])
    fee = Decimal(wd.get("fee_amount") or 0)
    net = Decimal(wd["net_amount"]) if wd.get("net_amount") is not None else (gross - fee)
    banner = (
        f"{e('success')} <b>Withdrawal #{wd_id} Marked Paid!</b> "
        f"(<code>${net:.4f} USDT</code> by <b>{escape(admin_name)}</b>)"
    )
    pq = await _get_pq_filter(state)
    text, kb, pq_saved = await _render_pq_card(db, pq, extra_banner=banner)
    await _save_pq_filter(state, pq_saved)
    await _safe_edit(callback.message, text, kb)
    await callback.answer("Withdrawal approved!")


@admin_router.message(AdminStates.wd_tx_hash)
async def msg_wd_tx_hash(
    message: Message, db: Database, bot: Bot, state: FSMContext
) -> None:
    data = await state.get_data()
    wd_id = data.get("wd_id")
    tx_hash = (message.text or "").strip()
    if not tx_hash or not wd_id:
        await message.answer(
            "Please paste a valid reference / TxHash.",
            reply_markup=_cancel_kb("admin:pq:refresh"),
        )
        return

    await state.set_state(None)
    admin_id = message.from_user.id if message.from_user else None
    admin_name = _admin_label(message.from_user)
    wd = await _finalize_withdrawal_approval(
        bot, db, int(wd_id), tx_hash=tx_hash, admin_id=admin_id, admin_name=admin_name
    )
    if not wd:
        await message.answer("Withdrawal was already processed.", reply_markup=_cancel_kb("admin:pq:refresh"))
        return

    gross = Decimal(wd["gross_amount"] if wd.get("gross_amount") is not None else wd["amount"])
    fee = Decimal(wd.get("fee_amount") or 0)
    net = Decimal(wd["net_amount"]) if wd.get("net_amount") is not None else (gross - fee)
    banner = (
        f"{e('success')} <b>Withdrawal #{wd_id} Approved!</b> "
        f"(<code>${net:.4f} USDT</code> | Ref: <code>{escape(tx_hash[:24])}</code>)"
    )
    pq = await _get_pq_filter(state)
    text, kb, pq_saved = await _render_pq_card(db, pq, extra_banner=banner)
    await _save_pq_filter(state, pq_saved)
    await message.answer(text, reply_markup=kb, disable_web_page_preview=True)


# --- C. Reject & Refund Flow with Preset or Custom Reason ---
@admin_router.callback_query(StateFilter("*"), F.data.startswith("wd_reject:"))
async def cb_wd_reject_prompt(
    callback: CallbackQuery, db: Database, state: FSMContext
) -> None:
    await state.set_state(None)
    if not callback.message:
        return
    raw_id = callback.data.split(":")[-1]
    if not raw_id.isdigit():
        await callback.answer("Invalid withdrawal ID.", show_alert=True)
        return

    wd_id = int(raw_id)
    wd = await db.get_withdrawal_by_id(wd_id)
    if not wd or str(wd.get("status") or "").lower() not in ("pending", "processing"):
        await callback.answer("This withdrawal has already been processed.", show_alert=True)
        return

    gross = Decimal(wd["gross_amount"] if wd.get("gross_amount") is not None else wd["amount"])
    uname = f"@{wd['username']}" if wd.get("username") else f"ID {wd['user_id']}"
    text = (
        f"❌ <b>Reject &amp; Refund Withdrawal #{wd_id}</b>\n\n"
        f"<blockquote>"
        f"{e('user')} <b>User:</b> {escape(uname)} (<code>{wd['user_id']}</code>)\n"
        f"💰 <b>Full Refund Amount:</b> <code>+${gross:.4f} USDT</code>\n"
        f"</blockquote>\n\n"
        f"Select a <b>1-tap Preset Reason</b> or write a custom message to send to the user:"
    )
    markup = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                btn("Duplicate / Multi-Account", callback_data=f"wd_reject_preset:{wd_id}:dup", style="danger"),
                btn("Left Task Channel Early", callback_data=f"wd_reject_preset:{wd_id}:left", style="danger"),
            ],
            [
                btn("Invalid Wallet / UID", callback_data=f"wd_reject_preset:{wd_id}:wallet", style="danger"),
                btn("Suspicious / Bot Activity", callback_data=f"wd_reject_preset:{wd_id}:bot", style="danger"),
            ],
            [
                btn("✍️ Write Custom Reason", callback_data=f"wd_reject_custom:{wd_id}", style="primary"),
            ],
            [
                btn("Cancel", callback_data="admin:pq:refresh", style="danger", emoji_key="back"),
            ],
        ]
    )
    await _safe_edit(callback.message, text, markup)
    await callback.answer()


@admin_router.callback_query(StateFilter("*"), F.data.startswith("wd_reject_preset:"))
async def cb_wd_reject_preset(
    callback: CallbackQuery, db: Database, bot: Bot, state: FSMContext
) -> None:
    await state.set_state(None)
    if not callback.message:
        return
    parts = callback.data.split(":")
    if len(parts) < 3 or not parts[1].isdigit():
        await callback.answer("Invalid request.", show_alert=True)
        return
    wd_id = int(parts[1])
    code = parts[2]
    reason = _REJECT_PRESETS.get(code, "Rejected by Admin")
    admin_id = callback.from_user.id if callback.from_user else 0
    admin_name = _admin_label(callback.from_user)

    wd = await _execute_withdrawal_rejection(bot, db, wd_id, reason, admin_id, admin_name)
    if not wd:
        await callback.answer("Already processed or locked.", show_alert=True)
        return

    refunded = Decimal(wd.get("refunded_amount") or wd["amount"])
    banner = (
        f"❌ <b>Withdrawal #{wd_id} Rejected &amp; Refunded</b> "
        f"(<code>+${refunded:.4f} USDT</code> • <i>{escape(reason)}</i>)"
    )
    pq = await _get_pq_filter(state)
    text, kb, pq_saved = await _render_pq_card(db, pq, extra_banner=banner)
    await _save_pq_filter(state, pq_saved)
    await _safe_edit(callback.message, text, kb)
    await callback.answer("Rejected and refunded!")


@admin_router.callback_query(StateFilter("*"), F.data.startswith("wd_reject_custom:"))
async def cb_wd_reject_custom(
    callback: CallbackQuery, db: Database, state: FSMContext
) -> None:
    if not callback.message:
        return
    raw_id = callback.data.split(":")[-1]
    if not raw_id.isdigit():
        await callback.answer("Invalid withdrawal ID.", show_alert=True)
        return
    wd_id = int(raw_id)
    wd = await db.get_withdrawal_by_id(wd_id)
    if not wd or str(wd.get("status") or "").lower() not in ("pending", "processing"):
        await callback.answer("This withdrawal has already been processed.", show_alert=True)
        return

    await state.set_state(AdminStates.wd_reject_reason)
    await state.update_data(reject_wd_id=wd_id)
    await _safe_edit(
        callback.message,
        (
            f"✍️ <b>Custom Rejection Reason for #{wd_id}</b>\n\n"
            f"<blockquote>Type the exact reason message to send to user <code>{wd['user_id']}</code>.\n"
            f"Their full gross amount will be atomically refunded.</blockquote>"
        ),
        InlineKeyboardMarkup(
            inline_keyboard=[
                [btn("Cancel", callback_data="admin:pq:refresh", style="danger", emoji_key="back")]
            ]
        ),
    )
    await callback.answer()


@admin_router.message(AdminStates.wd_reject_reason)
async def msg_wd_reject_reason(
    message: Message, db: Database, bot: Bot, state: FSMContext
) -> None:
    data = await state.get_data()
    wd_id = data.get("reject_wd_id")
    reason = (message.text or "").strip()
    if not reason or not wd_id:
        await message.answer(
            f"{e('warning')} Please enter a non-empty rejection reason.",
            reply_markup=_cancel_kb("admin:pq:refresh"),
        )
        return

    await state.set_state(None)
    admin_id = message.from_user.id if message.from_user else 0
    admin_name = _admin_label(message.from_user)
    wd = await _execute_withdrawal_rejection(bot, db, int(wd_id), reason, admin_id, admin_name)
    if not wd:
        await message.answer("This withdrawal was already processed.", reply_markup=_cancel_kb("admin:pq:refresh"))
        return

    refunded = Decimal(wd.get("refunded_amount") or wd["amount"])
    banner = (
        f"❌ <b>Withdrawal #{wd_id} Rejected &amp; Refunded</b> "
        f"(<code>+${refunded:.4f} USDT</code> • <i>{escape(reason[:80])}</i>)"
    )
    pq = await _get_pq_filter(state)
    text, kb, pq_saved = await _render_pq_card(db, pq, extra_banner=banner)
    await _save_pq_filter(state, pq_saved)
    await message.answer(text, reply_markup=kb, disable_web_page_preview=True)


# --- F. Daily Spend & Financial Analytics Dashboard ---
async def _build_payout_stats_view(
    db: Database, extra_banner: Optional[str] = None
) -> tuple[str, InlineKeyboardMarkup]:
    tz_name = await _get_payout_tz(db)
    s = await db.get_payout_financial_summary(tz_name=tz_name)
    td = s["today"]
    yd = s["yesterday"]
    d7 = s["last_7d"]
    d30 = s["last_30d"]
    at = s["all_time"]
    banner_block = f"{extra_banner}\n\n" if extra_banner else ""

    text = (
        f"📊 <b>Daily Spend &amp; Financial Analytics</b>\n"
        f"<i>Timezone:</i> <code>{escape(tz_name)}</code>\n\n"
        f"{banner_block}"
        f"<blockquote>"
        f"📅 <b>Today ({escape(s['today_date'])}):</b> <b>{td['paid_count']}</b> paid\n"
        f"• Gross: <code>${td['gross_total']:.4f}</code> | Fees: <code>${td['fee_total']:.4f}</code> | "
        f"<b>Net Paid:</b> <code>${td['net_paid_total']:.4f}</code>\n"
        f"• ⚡ xRocket Auto: <code>${td['xrocket_auto']:.4f}</code> | "
        f"xRocket Admin: <code>${td['xrocket_admin']:.4f}</code>\n"
        f"• 🟡 Binance: <code>${td['binance']:.4f}</code> | "
        f"🌐 BEP-20: <code>${td['bep20']:.4f}</code>\n"
        f"────────────────────\n"
        f"📆 <b>Yesterday:</b> <b>{yd['paid_count']}</b> | <code>${yd['net_paid_total']:.4f}</code> Net "
        f"(<code>${yd['fee_total']:.4f}</code> fees)\n"
        f"🗓 <b>Last 7 Days:</b> <b>{d7['paid_count']}</b> | <code>${d7['net_paid_total']:.4f}</code> Net "
        f"(<code>${d7['fee_total']:.4f}</code> fees)\n"
        f"🗓 <b>Last 30 Days:</b> <b>{d30['paid_count']}</b> | <code>${d30['net_paid_total']:.4f}</code> Net "
        f"(<code>${d30['fee_total']:.4f}</code> fees)\n"
        f"🏆 <b>All-Time:</b> <b>{at['paid_count']}</b> | <code>${at['net_paid_total']:.4f}</code> Net "
        f"(<code>${at['fee_total']:.4f}</code> fees saved)\n"
        f"────────────────────\n"
        f"⏳ <b>Pending Liability:</b> <b>{s['pending_count']}</b> reqs • "
        f"<code>${s['pending_gross_total']:.4f}</code> Gross (<code>${s['pending_net_total']:.4f}</code> Net)\n"
        f"❌ <b>Rejected Refunded:</b> <b>{s['rejected_count']}</b> reqs • "
        f"<code>${s['rejected_refunded_total']:.4f}</code>"
        f"</blockquote>"
    )
    markup = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                btn(
                    "Check Live xRocket Wallet Balance 💰",
                    callback_data="admin:payouts:xr_bal",
                    style="success",
                    emoji_key="money_bag",
                ),
            ],
            [
                btn(
                    "Day-by-Day Spend History 📅",
                    callback_data="admin:payouts:daily:1",
                    style="primary",
                    emoji_key="chart",
                ),
            ],
            [
                btn("Refresh 🔄", callback_data="admin:payouts:stats", style="primary"),
                btn("Back to Payout Hub", callback_data="admin:payouts", style="danger", emoji_key="back"),
            ],
        ]
    )
    return text, markup


@admin_router.callback_query(StateFilter("*"), F.data == "admin:payouts:stats")
async def cb_admin_payout_stats(
    callback: CallbackQuery, db: Database, state: FSMContext
) -> None:
    await state.set_state(None)
    if callback.message:
        text, kb = await _build_payout_stats_view(db)
        await _safe_edit(callback.message, text, kb)
    await callback.answer()


@admin_router.callback_query(StateFilter("*"), F.data == "admin:payouts:xr_bal")
async def cb_admin_payout_xr_bal(callback: CallbackQuery, db: Database) -> None:
    await callback.answer("Checking live xRocket wallet balance...")
    res = await check_xrocket_connection(db)
    if res.get("ok"):
        balances = res.get("balances") or {}
        usdt_bal = balances.get("USDT", 0.0)
        banner = (
            f"{e('success')} <b>Live xRocket Wallet:</b> "
            f"<code>${usdt_bal:.4f} USDT</code> ({escape(str(res.get('app_name') or 'xRocket'))})"
        )
    else:
        banner = f"{e('error')} <b>xRocket Balance Check Failed:</b> <code>{escape(str(res.get('error') or 'Unknown'))}</code>"
    if callback.message:
        text, kb = await _build_payout_stats_view(db, extra_banner=banner)
        await _safe_edit(callback.message, text, kb)


@admin_router.callback_query(StateFilter("*"), F.data.startswith("admin:payouts:daily:"))
async def cb_admin_payout_daily(
    callback: CallbackQuery, db: Database, state: FSMContext
) -> None:
    await state.set_state(None)
    if not callback.message:
        return
    raw_p = callback.data.split(":")[-1]
    req_p = int(raw_p) if raw_p.isdigit() and int(raw_p) > 0 else 1
    tz_name = await _get_payout_tz(db)
    data = await db.get_daily_payout_spend_paginated(tz_name=tz_name, page=req_p, per_page=7)
    items = data["items"]
    page = data["page"]
    total_pages = data["total_pages"]

    if not items:
        body = "No paid withdrawal history recorded yet."
    else:
        lines = []
        for d in items:
            lines.append(
                f"📅 <b>{escape(d['day'])}</b> — <b>{d['count']}</b> paid\n"
                f"   Gross <code>${d['gross_usdt']:.4f}</code> | Fee <code>${d['fee_usdt']:.4f}</code> | "
                f"<b>Net</b> <code>${d['net_usdt']:.4f}</code>\n"
                f"   <i>xRocket: ${d['xrocket_net']:.4f} • Manual: ${d['manual_net']:.4f}</i>"
            )
        body = "\n".join(lines)

    text = (
        f"📅 <b>Day-by-Day Spend History</b> "
        f"(Page {page} / {max(1, total_pages)})\n"
        f"<i>Timezone:</i> <code>{escape(tz_name)}</code> • <i>Total Active Days:</i> <b>{data['total_days']}</b>\n\n"
        f"<blockquote>{body}</blockquote>"
    )
    kb_rows = []
    if total_pages > 1:
        prev_p = total_pages if page <= 1 else page - 1
        next_p = 1 if page >= total_pages else page + 1
        kb_rows.append(
            [
                btn("◀ Prev Week", callback_data=f"admin:payouts:daily:{prev_p}", style="primary"),
                btn(f"Page {page} / {total_pages}", callback_data="noop", style="primary"),
                btn("Next Week ▶", callback_data=f"admin:payouts:daily:{next_p}", style="primary"),
            ]
        )
    kb_rows.append(
        [
            btn("Spend Summary 📊", callback_data="admin:payouts:stats", style="primary"),
            btn("Payout Hub", callback_data="admin:payouts", style="danger", emoji_key="back"),
        ]
    )
    await _safe_edit(callback.message, text, InlineKeyboardMarkup(inline_keyboard=kb_rows))
    await callback.answer()


# --- G. Admin Approval Audit Report ---
@admin_router.callback_query(StateFilter("*"), F.data.startswith("admin:payouts:audit:"))
async def cb_admin_payout_audit(
    callback: CallbackQuery, db: Database, state: FSMContext
) -> None:
    await state.set_state(None)
    if not callback.message:
        return
    raw_d = callback.data.split(":")[-1]
    days = int(raw_d) if raw_d.isdigit() else 0
    tz_name = await _get_payout_tz(db)
    stats = await db.get_admin_payout_audit_stats(days=days, tz_name=tz_name)
    period_label = {1: "Today", 7: "Last 7 Days", 30: "Last 30 Days", 0: "All-Time"}.get(days, "All-Time")

    if not stats:
        body = "No processed payouts recorded for this period."
    else:
        lines = []
        for row in stats[:20]:
            is_auto = row["admin_id"] == 0
            who = f"⚡ <b>{escape(row['admin_name'])}</b>" if is_auto else (
                f"👮 <b>{escape(row['admin_name'])}</b> (<code>{row['admin_id']}</code>)"
            )
            last_ts = _fmt_ts(row["last_action_at"], tz_name)
            lines.append(
                f"{who}\n"
                f"   ✅ Approved: <b>{row['approved_count']}</b> (<code>${row['approved_net_usdt']:.4f}</code> Net)\n"
                f"   ❌ Rejected: <b>{row['rejected_count']}</b> (<code>${row['rejected_usdt']:.4f}</code> Refunded)\n"
                f"   🕒 Last Action: <code>{escape(last_ts)}</code>"
            )
        body = "\n\n".join(lines)

    text = (
        f"👮 <b>Admin Approval Audit Report — {period_label}</b>\n"
        f"<i>Timezone:</i> <code>{escape(tz_name)}</code>\n\n"
        f"<blockquote>{body}</blockquote>"
    )
    markup = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                btn("Today", callback_data="admin:payouts:audit:1", style="success" if days == 1 else "primary"),
                btn("7 Days", callback_data="admin:payouts:audit:7", style="success" if days == 7 else "primary"),
                btn("30 Days", callback_data="admin:payouts:audit:30", style="success" if days == 30 else "primary"),
                btn("All-Time", callback_data="admin:payouts:audit:0", style="success" if days == 0 else "primary"),
            ],
            [
                btn("Back to Payout Hub", callback_data="admin:payouts", style="danger", emoji_key="back"),
            ],
        ]
    )
    await _safe_edit(callback.message, text, markup)
    await callback.answer()


# --- H. xRocket Fee & Stats Timezone Controls ---
async def _build_payout_settings_view(
    db: Database, extra_banner: Optional[str] = None
) -> tuple[str, InlineKeyboardMarkup]:
    settings = await db.get_all_settings()
    tz_name = db._safe_tz_name(settings.get("payout_stats_timezone", "UTC"))
    try:
        fee_pct = Decimal(str(settings.get("xrocket_fee_pct", "0")).strip() or "0")
    except Exception:
        fee_pct = Decimal("0")
    try:
        fee_fixed = Decimal(str(settings.get("xrocket_fee_fixed", "0")).strip() or "0")
    except Exception:
        fee_fixed = Decimal("0")

    sample_gross = Decimal("1.00")
    sample_fee = ((sample_gross * fee_pct / Decimal("100")) + fee_fixed).quantize(Decimal("0.0001"))
    sample_net = max(Decimal("0"), sample_gross - sample_fee)
    banner_block = f"{extra_banner}\n\n" if extra_banner else ""

    text = (
        f"⚙️ <b>xRocket Payout Fees &amp; Analytics Settings</b>\n\n"
        f"{banner_block}"
        f"<blockquote>"
        f"⚡ <b>xRocket Percentage Fee:</b> <code>{fee_pct:g}%</code>\n"
        f"💵 <b>xRocket Flat Fixed Fee:</b> <code>${fee_fixed:.4f} USDT</code>\n"
        f"🧮 <b>Example ($1.00 withdrawal):</b> Fee <code>${sample_fee:.4f}</code> → User gets <code>${sample_net:.4f} USDT</code>\n"
        f"🌍 <b>Stats Timezone:</b> <code>{escape(tz_name)}</code>"
        f"</blockquote>"
    )
    markup = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                btn("Set xRocket Fee %", callback_data="admin:xr:set_fee_pct", style="primary", emoji_key="settings"),
                btn("Set xRocket Flat Fee ($)", callback_data="admin:xr:set_fee_fixed", style="primary", emoji_key="usdt"),
            ],
            [
                btn("Set Stats Timezone 🌍", callback_data="admin:payouts:tz", style="primary", emoji_key="clock"),
                btn("xRocket Auto-Payout Hub", callback_data="admin:xrocket", style="success", emoji_key="rocket"),
            ],
            [
                btn("Back to Payout Hub", callback_data="admin:payouts", style="danger", emoji_key="back"),
            ],
        ]
    )
    return text, markup


@admin_router.callback_query(StateFilter("*"), F.data == "admin:payouts:settings")
async def cb_admin_payout_settings(
    callback: CallbackQuery, db: Database, state: FSMContext
) -> None:
    await state.set_state(None)
    if callback.message:
        text, kb = await _build_payout_settings_view(db)
        await _safe_edit(callback.message, text, kb)
    await callback.answer()


@admin_router.callback_query(StateFilter("*"), F.data == "admin:xr:set_fee_pct")
async def cb_admin_xr_set_fee_pct(callback: CallbackQuery, state: FSMContext) -> None:
    await state.set_state(AdminStates.xr_fee_pct)
    if callback.message:
        await _safe_edit(
            callback.message,
            (
                f"⚡ <b>Set xRocket Percentage Fee (%)</b>\n\n"
                f"<blockquote>Enter percentage fee (0 to 50), e.g. <code>0</code>, <code>1.5</code>, <code>2</code>, or <code>5</code>:</blockquote>"
            ),
            InlineKeyboardMarkup(
                inline_keyboard=[
                    [btn("Cancel", callback_data="admin:payouts:settings", style="danger", emoji_key="back")]
                ]
            ),
        )
    await callback.answer()


@admin_router.message(AdminStates.xr_fee_pct)
async def msg_admin_xr_fee_pct(message: Message, db: Database, state: FSMContext) -> None:
    raw = (message.text or "").replace("%", "").strip()
    try:
        val = Decimal(raw)
        if not val.is_finite() or val < Decimal("0") or val > Decimal("50"):
            raise ValueError()
    except (InvalidOperation, ValueError):
        await message.answer(
            f"{e('warning')} Enter a valid percentage between <code>0</code> and <code>50</code>.",
            reply_markup=_cancel_kb("admin:payouts:settings"),
        )
        return

    val_str = f"{val.normalize():f}"
    await db.set_setting("xrocket_fee_pct", val_str)
    await db.invalidate_settings_cache()
    await publish_global_event("settings_updated", {"section": "payments"})
    await state.set_state(None)
    text, kb = await _build_payout_settings_view(
        db, extra_banner=f"{e('success')} xRocket Percentage Fee updated to <code>{val:g}%</code>."
    )
    await message.answer(text, reply_markup=kb, disable_web_page_preview=True)


@admin_router.callback_query(StateFilter("*"), F.data == "admin:xr:set_fee_fixed")
async def cb_admin_xr_set_fee_fixed(callback: CallbackQuery, state: FSMContext) -> None:
    await state.set_state(AdminStates.xr_fee_fixed)
    if callback.message:
        await _safe_edit(
            callback.message,
            (
                f"💵 <b>Set xRocket Flat Fixed Fee (USDT)</b>\n\n"
                f"<blockquote>Enter fixed USDT fee per xRocket payout, e.g. <code>0</code>, <code>0.005</code>, or <code>0.01</code>:</blockquote>"
            ),
            InlineKeyboardMarkup(
                inline_keyboard=[
                    [btn("Cancel", callback_data="admin:payouts:settings", style="danger", emoji_key="back")]
                ]
            ),
        )
    await callback.answer()


@admin_router.message(AdminStates.xr_fee_fixed)
async def msg_admin_xr_fee_fixed(message: Message, db: Database, state: FSMContext) -> None:
    raw = (message.text or "").replace("$", "").strip()
    try:
        val = Decimal(raw)
        if not val.is_finite() or val < Decimal("0") or val > Decimal("100"):
            raise ValueError()
    except (InvalidOperation, ValueError):
        await message.answer(
            f"{e('warning')} Enter a valid non-negative USDT amount (e.g. <code>0.005</code>).",
            reply_markup=_cancel_kb("admin:payouts:settings"),
        )
        return

    val_str = f"{val:.4f}".rstrip("0").rstrip(".") or "0"
    await db.set_setting("xrocket_fee_fixed", val_str)
    await db.invalidate_settings_cache()
    await publish_global_event("settings_updated", {"section": "payments"})
    await state.set_state(None)
    text, kb = await _build_payout_settings_view(
        db, extra_banner=f"{e('success')} xRocket Flat Fee updated to <code>${val:.4f} USDT</code>."
    )
    await message.answer(text, reply_markup=kb, disable_web_page_preview=True)


@admin_router.callback_query(StateFilter("*"), F.data == "admin:payouts:tz")
async def cb_admin_payout_tz_menu(
    callback: CallbackQuery, db: Database, state: FSMContext
) -> None:
    await state.set_state(None)
    cur_tz = await _get_payout_tz(db)
    if callback.message:
        await _safe_edit(
            callback.message,
            (
                f"🌍 <b>Payout Analytics Timezone</b>\n\n"
                f"<blockquote>Current Timezone: <code>{escape(cur_tz)}</code>\n"
                f"Used for <b>Today's Spend</b> and <b>Day-by-Day</b> grouping.</blockquote>"
            ),
            InlineKeyboardMarkup(
                inline_keyboard=[
                    [
                        btn("UTC", callback_data="admin:payouts:tz_set:UTC", style="success" if cur_tz == "UTC" else "primary"),
                        btn("Asia/Dhaka (+06)", callback_data="admin:payouts:tz_set:Asia/Dhaka", style="success" if cur_tz == "Asia/Dhaka" else "primary"),
                    ],
                    [
                        btn("✍️ Custom IANA Timezone", callback_data="admin:payouts:tz_custom", style="primary"),
                    ],
                    [
                        btn("Back", callback_data="admin:payouts:settings", style="danger", emoji_key="back"),
                    ],
                ]
            ),
        )
    await callback.answer()


@admin_router.callback_query(StateFilter("*"), F.data.startswith("admin:payouts:tz_set:"))
async def cb_admin_payout_tz_quick(callback: CallbackQuery, db: Database) -> None:
    tz_val = callback.data.split(":", 3)[-1].strip()
    try:
        ZoneInfo(tz_val)
    except Exception:
        await callback.answer("Invalid timezone.", show_alert=True)
        return
    await db.set_setting("payout_stats_timezone", tz_val)
    await db.invalidate_settings_cache()
    if callback.message:
        text, kb = await _build_payout_settings_view(
            db, extra_banner=f"{e('success')} Stats Timezone set to <code>{escape(tz_val)}</code>."
        )
        await _safe_edit(callback.message, text, kb)
    await callback.answer(f"Timezone set to {tz_val}")


@admin_router.callback_query(StateFilter("*"), F.data == "admin:payouts:tz_custom")
async def cb_admin_payout_tz_custom(callback: CallbackQuery, state: FSMContext) -> None:
    await state.set_state(AdminStates.payout_stats_tz)
    if callback.message:
        await _safe_edit(
            callback.message,
            (
                f"🌍 <b>Enter Custom IANA Timezone</b>\n\n"
                f"<blockquote>Examples: <code>UTC</code>, <code>Asia/Dhaka</code>, <code>Asia/Kolkata</code>, <code>America/New_York</code>, <code>Europe/London</code></blockquote>"
            ),
            InlineKeyboardMarkup(
                inline_keyboard=[
                    [btn("Cancel", callback_data="admin:payouts:tz", style="danger", emoji_key="back")]
                ]
            ),
        )
    await callback.answer()


@admin_router.message(AdminStates.payout_stats_tz)
async def msg_admin_payout_tz_custom(message: Message, db: Database, state: FSMContext) -> None:
    tz_val = (message.text or "").strip()
    try:
        ZoneInfo(tz_val)
    except Exception:
        await message.answer(
            f"{e('warning')} Invalid IANA timezone <code>{escape(tz_val)}</code>. Try e.g. <code>UTC</code> or <code>Asia/Dhaka</code>.",
            reply_markup=_cancel_kb("admin:payouts:tz"),
        )
        return
    await db.set_setting("payout_stats_timezone", tz_val)
    await db.invalidate_settings_cache()
    await state.set_state(None)
    text, kb = await _build_payout_settings_view(
        db, extra_banner=f"{e('success')} Stats Timezone updated to <code>{escape(tz_val)}</code>."
    )
    await message.answer(text, reply_markup=kb, disable_web_page_preview=True)


# ------------------------------------------------------------------
# Force-Join Channels Manager
# ------------------------------------------------------------------
async def _render_fc_list(message: Message, db: Database) -> None:
    channels = await db.get_all_force_channels()
    fj_enabled = (await db.get_setting("miniapp_force_join_enabled", "true")).lower() == "true"
    rows = []
    if not channels:
        body = "No force-join channels configured yet."
    else:
        body_lines = []
        for ch in channels:
            badge = e("live") if ch["is_active"] else e("error")
            body_lines.append(f"{badge} <b>{escape(ch['title'])}</b> (<code>{escape(ch['chat_id'])}</code>)")
            rows.append(
                [
                    btn(
                        f"{ch['title'][:28]}",
                        callback_data=f"admin:fc:view:{ch['id']}",
                        style="primary",
                        emoji_key="live" if ch["is_active"] else "error",
                    )
                ]
            )
        body = "\n".join(body_lines)

    text = (
        f"{e('channel')} <b>Force-Join Channels ({len(channels)})</b>\n\n"
        f"<blockquote>"
        f"{e('shield')} <b>Mini App Force-Join:</b> <b>{'ON' if fj_enabled else 'OFF'}</b>\n"
        f"<i>Turn OFF during AdsGram moderation review so reviewers can access directly.</i>"
        f"</blockquote>\n\n"
        f"<blockquote>{body}</blockquote>"
    )
    rows.append(
        [
            btn(
                f"Mini App Force-Join: {'ON' if fj_enabled else 'OFF'}",
                callback_data="admin:fc:toggle_miniapp",
                style="success" if fj_enabled else "danger",
                emoji_key="shield",
            )
        ]
    )
    rows.append([btn("Add Force-Join Channel", callback_data="admin:fc:add", style="success", emoji_key="rocket")])
    rows.append([btn("Back to Admin", callback_data="menu:admin", style="danger", emoji_key="back")])
    await _safe_edit(message, text, InlineKeyboardMarkup(inline_keyboard=rows))


@admin_router.callback_query(F.data == "admin:fc:toggle_miniapp")
async def cb_admin_fc_toggle_miniapp(callback: CallbackQuery, db: Database) -> None:
    cur = (await db.get_setting("miniapp_force_join_enabled", "true")).lower() == "true"
    nxt = "false" if cur else "true"
    await db.set_setting("miniapp_force_join_enabled", nxt)
    await db.invalidate_settings_cache()
    await publish_global_event("settings_updated", {"section": "gates"})
    if callback.message:
        await _render_fc_list(callback.message, db)
    await callback.answer(f"Mini App Force-Join turned {'ON' if nxt == 'true' else 'OFF'}.")


@admin_router.callback_query(F.data == "admin:fc")
async def cb_admin_fc(callback: CallbackQuery, db: Database, state: FSMContext) -> None:
    await state.clear()
    if callback.message:
        await _render_fc_list(callback.message, db)
    await callback.answer()


@admin_router.callback_query(F.data.startswith("admin:fc:view:"))
async def cb_admin_fc_view(callback: CallbackQuery, db: Database) -> None:
    if not callback.message:
        return
    ch_id = int(callback.data.split(":")[-1])
    channels = await db.get_all_force_channels()
    ch = next((c for c in channels if c["id"] == ch_id), None)
    if not ch:
        await callback.answer("Channel not found.", show_alert=True)
        await _render_fc_list(callback.message, db)
        return

    text = (
        f"{e('channel')} <b>Manage Force-Join Channel</b>\n\n"
        f"<blockquote>"
        f"<b>Title:</b> {escape(ch['title'])}\n"
        f"<b>Chat ID:</b> <code>{escape(ch['chat_id'])}</code>\n"
        f"<b>Invite Link:</b> {escape(ch['invite_link'])}\n"
        f"<b>Status:</b> <b>{'Active' if ch['is_active'] else 'Inactive'}</b>"
        f"</blockquote>"
    )
    markup = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                btn(
                    "Disable" if ch["is_active"] else "Enable",
                    callback_data=f"admin:fc:toggle:{ch_id}",
                    style="primary" if ch["is_active"] else "success",
                    emoji_key="settings",
                ),
                btn("Delete", callback_data=f"admin:fc:del:{ch_id}", style="danger", emoji_key="error"),
            ],
            [btn("Back to Channels", callback_data="admin:fc", style="danger", emoji_key="back")],
        ]
    )
    await _safe_edit(callback.message, text, markup)
    await callback.answer()


@admin_router.callback_query(F.data.startswith("admin:fc:toggle:"))
async def cb_admin_fc_toggle(callback: CallbackQuery, db: Database) -> None:
    ch_id = int(callback.data.split(":")[-1])
    new_state = await db.toggle_force_channel(ch_id)
    await callback.answer("Enabled!" if new_state else "Disabled!")
    if callback.message:
        await _render_fc_list(callback.message, db)


@admin_router.callback_query(F.data.startswith("admin:fc:del:"))
async def cb_admin_fc_del(callback: CallbackQuery, db: Database) -> None:
    ch_id = int(callback.data.split(":")[-1])
    await db.delete_force_channel(ch_id)
    await callback.answer("Channel deleted.")
    if callback.message:
        await _render_fc_list(callback.message, db)


@admin_router.callback_query(F.data == "admin:fc:add")
async def cb_admin_fc_add(callback: CallbackQuery, state: FSMContext) -> None:
    await state.set_state(AdminStates.fc_chat_id)
    if callback.message:
        await _safe_edit(
            callback.message,
            f"{e('rocket')} <b>Add Force-Join Channel (1/3)</b>\n\n"
            "<blockquote>Forward any message from the target channel here, OR send its "
            "<b>Chat ID</b> (e.g. <code>-1001234567890</code>) or <b>@username</b>.\n"
            "The bot must already be an Administrator in that channel.</blockquote>",
            _cancel_kb("admin:fc"),
        )
    await callback.answer()


@admin_router.message(AdminStates.fc_chat_id)
async def msg_fc_chat_id(message: Message, bot: Bot, state: FSMContext) -> None:
    try:
        raw_chat_id, auto_title = _extract_channel_from_message(message)
        if not raw_chat_id:
            await message.answer(
                f"{e('error')} <b>Invalid Channel Input</b>\n\n"
                "Please forward a message from the channel, or send its <b>@username</b> "
                "or numeric <b>-100...</b> ID (or tap Cancel below).",
                reply_markup=_cancel_kb(),
            )
            return

        is_admin, chat_title, err_reason = await _verify_bot_is_admin(bot, raw_chat_id)
        if not is_admin:
            detail = f"\n<i>Details: {escape(err_reason)}</i>" if err_reason else ""
            await message.answer(
                f"{e('error')} <b>Cannot Verify Admin Access for <code>{escape(raw_chat_id)}</code></b>\n\n"
                "<blockquote>Make sure the channel ID/username is valid and the bot is added as an "
                f"<b>Administrator</b> in that channel, then send it again or tap Cancel.{detail}</blockquote>",
                reply_markup=_cancel_kb(),
            )
            return

        await state.update_data(fc_chat_id=raw_chat_id, fc_default_title=chat_title or auto_title)
        await state.set_state(AdminStates.fc_invite_link)
        await message.answer(
            f"{e('success')} Bot admin verified in <b>{escape(chat_title or raw_chat_id)}</b>!\n\n"
            "<b>Step 2/3:</b> Send the channel <b>Invite Link</b> (<code>https://t.me/...</code>):",
            reply_markup=_cancel_kb(),
            disable_web_page_preview=True,
        )
    except Exception as exc:
        logger.exception("Unexpected error in msg_fc_chat_id: %s", exc)
        await message.answer(
            f"{e('error')} <b>Could not process channel input.</b>\n"
            "Please try again with a valid <code>@username</code>, <code>-100...</code> ID, "
            "or forwarded channel message, or tap Cancel.",
            reply_markup=_cancel_kb(),
        )


@admin_router.message(AdminStates.fc_invite_link)
async def msg_fc_invite_link(message: Message, state: FSMContext) -> None:
    link = (message.text or "").strip()
    if not (link.startswith("https://t.me/") or link.startswith("http://t.me/")):
        await message.answer("Please send a valid Telegram link starting with <code>https://t.me/</code>.", reply_markup=_cancel_kb("admin:fc"))
        return

    data = await state.get_data()
    default_title = data.get("fc_default_title", "")
    await state.update_data(fc_invite_link=link)
    await state.set_state(AdminStates.fc_title)
    hint = f" (or send <code>.</code> to use <b>{escape(default_title)}</b>)" if default_title else ""
    await message.answer(
        f"<b>Step 3/3:</b> Send the display <b>Title</b> for this channel{hint}:",
        reply_markup=_cancel_kb("admin:fc"),
    )


@admin_router.message(AdminStates.fc_title)
async def msg_fc_title(message: Message, db: Database, state: FSMContext) -> None:
    data = await state.get_data()
    raw_title = (message.text or "").strip()
    title = data.get("fc_default_title", "") if raw_title == "." else raw_title
    if not title:
        await message.answer("Please enter a non-empty channel title.", reply_markup=_cancel_kb("admin:fc"))
        return

    await db.add_force_channel(
        chat_id=data["fc_chat_id"],
        title=title,
        invite_link=data["fc_invite_link"],
    )
    await state.clear()
    await message.answer(
        f"{e('success')} Force-Join channel <b>{escape(title)}</b> saved!",
        reply_markup=InlineKeyboardMarkup(
            inline_keyboard=[
                [
                    btn("Manage Channels", callback_data="admin:fc", style="primary", emoji_key="channel"),
                    btn("Admin Panel", callback_data="menu:admin", style="danger", emoji_key="back"),
                ]
            ]
        ),
    )


# ------------------------------------------------------------------
# Task Manager (Auto-Post to Task Channel + Auto-Close on Delete/Disable)
# ------------------------------------------------------------------
async def _render_tasks_admin(message: Message, db: Database) -> None:
    tasks = await db.get_all_tasks()
    rows = []
    if not tasks:
        body = "No tasks created yet."
    else:
        body_lines = []
        for t in tasks[:15]:
            badge = e("live") if t["is_active"] else e("error")
            cap = "∞" if t["max_users"] == 0 else str(t["max_users"])
            body_lines.append(
                f"{badge} <b>#{t['id']} {escape(t['title'])}</b> — "
                f"<code>${Decimal(t['reward']):.4f}</code> | {t['stay_hours']}h | {t['current_users']}/{cap}"
            )
            rows.append(
                [
                    btn(
                        f"#{t['id']} {t['title'][:24]}",
                        callback_data=f"admin:task:view:{t['id']}",
                        style="primary",
                        emoji_key="live" if t["is_active"] else "error",
                    )
                ]
            )
        body = "\n".join(body_lines)

    text = f"{e('tasks')} <b>Task Manager ({len(tasks)})</b>\n\n<blockquote>{body}</blockquote>"
    rows.append([btn("Add New Task", callback_data="admin:task:add", style="success", emoji_key="rocket")])
    rows.append([btn("Back to Admin", callback_data="menu:admin", style="danger", emoji_key="back")])
    await _safe_edit(message, text, InlineKeyboardMarkup(inline_keyboard=rows))


@admin_router.callback_query(F.data == "admin:tasks")
async def cb_admin_tasks(callback: CallbackQuery, db: Database, state: FSMContext) -> None:
    await state.clear()
    if callback.message:
        await _render_tasks_admin(callback.message, db)
    await callback.answer()


async def _render_task_detail_view(
    message: Message, db: Database, task_id: int
) -> bool:
    t = await db.get_task_by_id(task_id)
    if not t:
        return False

    cap = "Unlimited" if t["max_users"] == 0 else str(t["max_users"])
    allow_dup = bool(t.get("allow_duplicates", False))
    aud_badge = "All Users 🌐" if allow_dup else "Organic Only 🛡️"
    aud_btn_label = "Audience: All Users" if allow_dup else "Audience: Organic Only"

    text = (
        f"{e('tasks')} <b>Task #{t['id']}</b>\n\n"
        f"<blockquote>"
        f"<b>Title:</b> {escape(t['title'])}\n"
        f"<b>Chat ID:</b> <code>{escape(t['chat_id'])}</code>\n"
        f"<b>Invite Link:</b> {escape(t['invite_link'])}\n"
        f"{e('usdt')} <b>Reward:</b> <code>${Decimal(t['reward']):.4f} USDT</code>\n"
        f"{e('clock')} <b>Stay Duration:</b> <b>{t['stay_hours']} Hours</b>\n"
        f"{e('users')} <b>Participants:</b> <b>{t['current_users']} / {cap}</b>\n"
        f"{e('shield')} <b>Audience:</b> <b>{aud_badge}</b>\n"
        f"<b>Status:</b> <b>{'Active' if t['is_active'] else 'Inactive'}</b>"
        f"</blockquote>"
    )
    kb_rows = []
    if t["is_active"]:
        kb_rows.append(
            [
                btn(
                    "Send Task Alert",
                    callback_data=f"admin:task:alert:{task_id}",
                    style="primary",
                    emoji_key="megaphone",
                )
            ]
        )
    kb_rows.append(
        [
            btn(
                aud_btn_label,
                callback_data=f"admin:task:aud:{task_id}",
                style="primary" if allow_dup else "success",
                emoji_key="shield",
            )
        ]
    )
    kb_rows.append(
        [
            btn(
                "Disable" if t["is_active"] else "Enable",
                callback_data=f"admin:task:toggle:{task_id}",
                style="primary" if t["is_active"] else "success",
                emoji_key="settings",
            ),
            btn("Delete", callback_data=f"admin:task:del:{task_id}", style="danger", emoji_key="error"),
        ]
    )
    kb_rows.append([btn("Back to Tasks", callback_data="admin:tasks", style="danger", emoji_key="back")])
    markup = InlineKeyboardMarkup(inline_keyboard=kb_rows)
    await _safe_edit(message, text, markup)
    return True


@admin_router.callback_query(F.data.startswith("admin:task:view:"))
async def cb_admin_task_view(callback: CallbackQuery, db: Database) -> None:
    if not callback.message:
        return
    task_id = int(callback.data.split(":")[-1])
    found = await _render_task_detail_view(callback.message, db, task_id)
    if not found:
        await callback.answer("Task not found.", show_alert=True)
        await _render_tasks_admin(callback.message, db)
        return
    await callback.answer()


@admin_router.callback_query(F.data.startswith("admin:task:aud:"))
async def cb_admin_task_toggle_audience(callback: CallbackQuery, db: Database) -> None:
    if not callback.message:
        return
    task_id = int(callback.data.split(":")[-1])
    new_allow_dup = await db.toggle_task_allow_duplicates(task_id)
    if new_allow_dup is None:
        await callback.answer("Task not found.", show_alert=True)
        await _render_tasks_admin(callback.message, db)
        return

    try:
        await publish_global_event("tasks_updated", {"task_id": task_id, "allow_duplicates": bool(new_allow_dup)})
        await publish_global_event(
            "task_updated",
            {"action": "updated", "task_id": task_id, "allow_duplicates": bool(new_allow_dup)},
        )
    except Exception as exc:
        logger.debug("Could not publish tasks_updated audience toggle event: %s", exc)

    await _render_task_detail_view(callback.message, db, task_id)
    await callback.answer(
        "Audience set to All Users 🌐" if new_allow_dup else "Audience set to Organic Only 🛡️"
    )


@admin_router.callback_query(F.data.startswith("admin:task:toggle:"))
async def cb_admin_task_toggle(callback: CallbackQuery, db: Database, bot: Bot) -> None:
    task_id = int(callback.data.split(":")[-1])
    task = await db.get_task_by_id(task_id)
    new_state = await db.toggle_task(task_id)
    if task and new_state is False:
        await close_task_channel_post(bot, db, task)
    if new_state is not None:
        try:
            await publish_global_event(
                "task_updated",
                {
                    "action": "updated" if new_state else "closed",
                    "task_id": task_id,
                    "title": task["title"] if task else "",
                    "is_active": bool(new_state),
                },
            )
        except Exception as exc:
            logger.debug("Could not publish task_updated toggle event: %s", exc)
    await callback.answer("Task enabled!" if new_state else "Task disabled & channel post closed!")
    if callback.message:
        await _render_tasks_admin(callback.message, db)


@admin_router.callback_query(F.data.startswith("admin:task:del:"))
async def cb_admin_task_del(callback: CallbackQuery, db: Database, bot: Bot) -> None:
    task_id = int(callback.data.split(":")[-1])
    task = await db.get_task_by_id(task_id)
    if task:
        await close_task_channel_post(bot, db, task)
    await db.delete_task(task_id)
    try:
        await publish_global_event(
            "task_updated",
            {
                "action": "closed",
                "task_id": task_id,
                "title": task["title"] if task else "",
                "is_active": False,
            },
        )
    except Exception as exc:
        logger.debug("Could not publish task_updated delete event: %s", exc)
    await callback.answer("Task deleted.")
    if callback.message:
        await _render_tasks_admin(callback.message, db)


@admin_router.callback_query(F.data == "admin:task:add")
async def cb_admin_task_add(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    if callback.message:
        await _safe_edit(
            callback.message,
            f"{e('rocket')} <b>Add New Task — Select Platform</b>\n\n"
            "<blockquote>Choose whether to create a <b>Telegram Channel Task</b>, "
            "an <b>X (Twitter) Task</b>, or a <b>TikTok Task</b>:</blockquote>",
            InlineKeyboardMarkup(
                inline_keyboard=[
                    [
                        btn(
                            "Telegram Channel Task",
                            callback_data="admin:task:add:tg",
                            style="primary",
                            emoji_key="channel",
                        )
                    ],
                    [
                        btn(
                            "X (Twitter) Task",
                            callback_data="admin:task:add:x",
                            style="success",
                            emoji_key="link",
                        )
                    ],
                    [
                        btn(
                            "TikTok Task",
                            callback_data="admin:task:add:tt",
                            style="primary",
                            emoji_key="fire",
                        )
                    ],
                    [btn("Cancel", callback_data="admin_cancel", style="danger", emoji_key="back")],
                ]
            ),
        )
    await callback.answer()


@admin_router.callback_query(F.data == "admin:task:add:tg")
async def cb_admin_task_add_tg(callback: CallbackQuery, state: FSMContext) -> None:
    await state.set_state(AdminStates.task_chat_id)
    if callback.message:
        await _safe_edit(
            callback.message,
            f"{e('rocket')} <b>Add Telegram Task (Step 1/6)</b>\n\n"
            "<blockquote>Forward a message from the target channel OR send its "
            "<b>Channel ID / @username</b>.\n"
            "The bot must be an Administrator so real-time leave monitoring works.</blockquote>",
            _cancel_kb(),
        )
    await callback.answer()


# ------------------------------------------------------------------
# X (Twitter) Task Creation FSM (Phase X-2)
# ------------------------------------------------------------------
def _x_followers_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                btn("0 (Any)", callback_data="admin:xtask:followers:0", style="primary"),
                btn("10+", callback_data="admin:xtask:followers:10", style="primary"),
                btn("50+", callback_data="admin:xtask:followers:50", style="primary"),
                btn("100+", callback_data="admin:xtask:followers:100", style="primary"),
            ],
            [btn("Cancel", callback_data="admin_cancel", style="danger", emoji_key="back")],
        ]
    )


def _x_age_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                btn("0d (Any)", callback_data="admin:xtask:age:0", style="primary"),
                btn("7d+", callback_data="admin:xtask:age:7", style="primary"),
                btn("30d+", callback_data="admin:xtask:age:30", style="primary"),
                btn("90d+", callback_data="admin:xtask:age:90", style="primary"),
            ],
            [btn("Cancel", callback_data="admin_cancel", style="danger", emoji_key="back")],
        ]
    )


def _x_stay_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                btn("0h (Instant)", callback_data="admin:xtask:stay:0", style="success"),
                btn("24h", callback_data="admin:xtask:stay:24", style="primary"),
                btn("72h", callback_data="admin:xtask:stay:72", style="primary"),
                btn("168h (7d)", callback_data="admin:xtask:stay:168", style="primary"),
            ],
            [btn("Cancel", callback_data="admin_cancel", style="danger", emoji_key="back")],
        ]
    )


@admin_router.callback_query(F.data == "admin:task:add:x")
async def cb_admin_task_add_x(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    if callback.message:
        await _safe_edit(
            callback.message,
            f"{e('link')} <b>Add X (Twitter) Task (Step 1/8)</b>\n\n"
            "<blockquote>Select the required <b>X Action Type</b>:</blockquote>",
            InlineKeyboardMarkup(
                inline_keyboard=[
                    [
                        btn("Follow Account", callback_data="admin:xtask:type:x_follow", style="success", emoji_key="user"),
                        btn("Retweet Post", callback_data="admin:xtask:type:x_retweet", style="primary", emoji_key="share"),
                    ],
                    [
                        btn("Reply to Post", callback_data="admin:xtask:type:x_reply", style="primary", emoji_key="megaphone"),
                        btn("Quote Post", callback_data="admin:xtask:type:x_quote", style="primary", emoji_key="sparkles"),
                    ],
                    [btn("Cancel", callback_data="admin_cancel", style="danger", emoji_key="back")],
                ]
            ),
        )
    await callback.answer()


@admin_router.callback_query(F.data.startswith("admin:xtask:type:"))
async def cb_admin_xtask_type(callback: CallbackQuery, state: FSMContext) -> None:
    task_type = callback.data.split(":")[-1]
    if task_type not in X_TASK_TYPE_LABELS:
        await callback.answer("Invalid X action type.", show_alert=True)
        return

    await state.update_data(x_task_type=task_type)
    await state.set_state(AdminStates.x_task_target)

    if task_type == "x_follow":
        prompt = (
            f"{e('link')} <b>Add X Task — {X_TASK_TYPE_LABELS[task_type]} (Step 2/8)</b>\n\n"
            "<blockquote>Send the target X <b>@username</b> or profile URL "
            "(e.g. <code>@ProjectX</code> or <code>https://x.com/ProjectX</code>):</blockquote>"
        )
    else:
        prompt = (
            f"{e('link')} <b>Add X Task — {X_TASK_TYPE_LABELS[task_type]} (Step 2/8)</b>\n\n"
            "<blockquote>Send the full <b>X / Twitter Post URL</b> "
            "(e.g. <code>https://x.com/user/status/1234567890123456789</code>):</blockquote>"
        )

    if callback.message:
        await _safe_edit(callback.message, prompt, _cancel_kb())
    await callback.answer()


@admin_router.message(AdminStates.x_task_target)
async def msg_x_task_target(message: Message, state: FSMContext) -> None:
    data = await state.get_data()
    task_type = data.get("x_task_type", "x_follow")
    raw = (message.text or "").strip()

    if task_type == "x_follow":
        try:
            handle = extract_x_handle(raw)
        except XServiceError:
            await message.answer(
                f"{e('error')} <b>Invalid X Handle</b>\n"
                "Send a valid <code>@username</code> or <code>https://x.com/handle</code>.",
                reply_markup=_cancel_kb(),
            )
            return
        invite_link = f"https://x.com/{handle}"
        default_title = f"Follow @{handle}"
        await state.update_data(
            x_target_handle=handle,
            x_target_tweet_id=None,
            x_invite_link=invite_link,
            x_default_title=default_title,
        )
    else:
        tweet_id = extract_tweet_id(raw)
        if not tweet_id:
            await message.answer(
                f"{e('error')} <b>Invalid X Post URL</b>\n"
                "Please send a valid post URL matching <code>https://x.com/user/status/123456...</code>",
                reply_markup=_cancel_kb(),
            )
            return
        default_title = f"{X_TASK_TYPE_LABELS.get(task_type, 'X Task')} #{tweet_id[-4:]}"
        await state.update_data(
            x_target_handle=None,
            x_target_tweet_id=tweet_id,
            x_invite_link=raw,
            x_default_title=default_title,
        )

    await state.set_state(AdminStates.x_task_title)
    await message.answer(
        f"{e('success')} Target saved!\n\n"
        f"<b>Step 3/8:</b> Enter the <b>Task Title</b> "
        f"(or send <code>.</code> to use <b>{escape(default_title)}</b>):",
        reply_markup=_cancel_kb(),
    )


@admin_router.message(AdminStates.x_task_title)
async def msg_x_task_title(message: Message, state: FSMContext) -> None:
    data = await state.get_data()
    raw = (message.text or "").strip()
    title = data.get("x_default_title", "") if raw == "." else raw
    if not title:
        await message.answer("Title cannot be empty.", reply_markup=_cancel_kb())
        return
    await state.update_data(x_title=title)
    await state.set_state(AdminStates.x_task_reward)
    await message.answer(
        "<b>Step 4/8:</b> Enter the <b>Reward in USDT</b> (e.g. <code>0.05</code>):",
        reply_markup=_cancel_kb(),
    )


@admin_router.message(AdminStates.x_task_reward)
async def msg_x_task_reward(message: Message, state: FSMContext) -> None:
    try:
        reward = Decimal((message.text or "").strip())
        if reward <= 0:
            raise InvalidOperation
    except InvalidOperation:
        await message.answer(
            "Please enter a positive decimal number (e.g. <code>0.05</code>).",
            reply_markup=_cancel_kb(),
        )
        return

    await state.update_data(x_reward=str(reward))
    await state.set_state(AdminStates.x_task_min_followers)
    await message.answer(
        "<b>Step 5/8:</b> Select or type <b>Minimum X Followers Required</b> (<code>0</code> for any):",
        reply_markup=_x_followers_kb(),
    )


@admin_router.callback_query(
    AdminStates.x_task_min_followers, F.data.startswith("admin:xtask:followers:")
)
async def cb_x_task_min_followers(callback: CallbackQuery, state: FSMContext) -> None:
    val = int(callback.data.split(":")[-1])
    await state.update_data(x_min_followers=val)
    await state.set_state(AdminStates.x_task_min_age)
    if callback.message:
        await _safe_edit(
            callback.message,
            f"{e('success')} Min Followers: <b>{val}</b>\n\n"
            "<b>Step 6/8:</b> Select or type <b>Minimum X Account Age (Days)</b> (<code>0</code> for any):",
            _x_age_kb(),
        )
    await callback.answer()


@admin_router.message(AdminStates.x_task_min_followers)
async def msg_x_task_min_followers(message: Message, state: FSMContext) -> None:
    raw = (message.text or "").strip()
    if not raw.isdigit():
        await message.answer(
            "Please enter a non-negative integer (e.g. <code>0</code>, <code>25</code>, <code>100</code>).",
            reply_markup=_x_followers_kb(),
        )
        return
    val = int(raw)
    await state.update_data(x_min_followers=val)
    await state.set_state(AdminStates.x_task_min_age)
    await message.answer(
        f"{e('success')} Min Followers: <b>{val}</b>\n\n"
        "<b>Step 6/8:</b> Select or type <b>Minimum X Account Age (Days)</b> (<code>0</code> for any):",
        reply_markup=_x_age_kb(),
    )


@admin_router.callback_query(
    AdminStates.x_task_min_age, F.data.startswith("admin:xtask:age:")
)
async def cb_x_task_min_age(callback: CallbackQuery, state: FSMContext) -> None:
    val = int(callback.data.split(":")[-1])
    await state.update_data(x_min_age=val)
    await state.set_state(AdminStates.x_task_stay_hours)
    if callback.message:
        await _safe_edit(
            callback.message,
            f"{e('success')} Min Account Age: <b>{val} days</b>\n\n"
            "<b>Step 7/8:</b> Select or type <b>Stay / Hold Hours</b> "
            "(<code>0</code> = Instant Safe, or <code>24</code>–<code>180</code> for hold check):",
            _x_stay_kb(),
        )
    await callback.answer()


@admin_router.message(AdminStates.x_task_min_age)
async def msg_x_task_min_age(message: Message, state: FSMContext) -> None:
    raw = (message.text or "").strip()
    if not raw.isdigit():
        await message.answer(
            "Please enter a non-negative integer in days (e.g. <code>0</code>, <code>7</code>, <code>30</code>).",
            reply_markup=_x_age_kb(),
        )
        return
    val = int(raw)
    await state.update_data(x_min_age=val)
    await state.set_state(AdminStates.x_task_stay_hours)
    await message.answer(
        f"{e('success')} Min Account Age: <b>{val} days</b>\n\n"
        "<b>Step 7/8:</b> Select or type <b>Stay / Hold Hours</b> "
        "(<code>0</code> = Instant Safe, or <code>24</code>–<code>180</code> for hold check):",
        reply_markup=_x_stay_kb(),
    )


@admin_router.callback_query(
    AdminStates.x_task_stay_hours, F.data.startswith("admin:xtask:stay:")
)
async def cb_x_task_stay_hours(callback: CallbackQuery, state: FSMContext) -> None:
    val = int(callback.data.split(":")[-1])
    await state.update_data(x_stay_hours=val)
    await state.set_state(AdminStates.x_task_max_users)
    if callback.message:
        await _safe_edit(
            callback.message,
            f"{e('success')} Hold Duration: <b>{'Instant Safe' if val == 0 else f'{val}h'}</b>\n\n"
            "<b>Step 8/8:</b> Enter <b>Max Users</b> (enter <code>0</code> for unlimited):",
            _cancel_kb(),
        )
    await callback.answer()


@admin_router.message(AdminStates.x_task_stay_hours)
async def msg_x_task_stay_hours(message: Message, state: FSMContext) -> None:
    raw = (message.text or "").strip()
    if not raw.isdigit() or int(raw) > 720:
        await message.answer(
            "Please enter an integer between <code>0</code> (instant safe) and <code>720</code>.",
            reply_markup=_x_stay_kb(),
        )
        return
    val = int(raw)
    await state.update_data(x_stay_hours=val)
    await state.set_state(AdminStates.x_task_max_users)
    await message.answer(
        f"{e('success')} Hold Duration: <b>{'Instant Safe' if val == 0 else f'{val}h'}</b>\n\n"
        "<b>Step 8/8:</b> Enter <b>Max Users</b> (enter <code>0</code> for unlimited):",
        reply_markup=_cancel_kb(),
    )


@admin_router.message(AdminStates.x_task_max_users)
async def msg_x_task_max_users(
    message: Message, db: Database, bot: Bot, state: FSMContext
) -> None:
    raw = (message.text or "").strip()
    if not raw.isdigit():
        await message.answer(
            "Please enter a non-negative integer (<code>0</code> for unlimited).",
            reply_markup=_cancel_kb(),
        )
        return

    await state.update_data(pending_task_platform="twitter", pending_max_users=int(raw))
    await _prompt_task_audience_step(message, db, state)


# ------------------------------------------------------------------
# TikTok Task Creation FSM (Phase TT-2)
# ------------------------------------------------------------------
def _tt_followers_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                btn("0 (Any)", callback_data="admin:tttask:followers:0", style="primary"),
                btn("10+", callback_data="admin:tttask:followers:10", style="primary"),
                btn("50+", callback_data="admin:tttask:followers:50", style="primary"),
                btn("100+", callback_data="admin:tttask:followers:100", style="primary"),
            ],
            [btn("Cancel", callback_data="admin_cancel", style="danger", emoji_key="back")],
        ]
    )


def _tt_likes_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                btn("0 (Any)", callback_data="admin:tttask:likes:0", style="primary"),
                btn("50+", callback_data="admin:tttask:likes:50", style="primary"),
                btn("200+", callback_data="admin:tttask:likes:200", style="primary"),
                btn("1000+", callback_data="admin:tttask:likes:1000", style="primary"),
            ],
            [btn("Cancel", callback_data="admin_cancel", style="danger", emoji_key="back")],
        ]
    )


def _tt_videos_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                btn("0 (Any)", callback_data="admin:tttask:videos:0", style="primary"),
                btn("1+", callback_data="admin:tttask:videos:1", style="primary"),
                btn("3+", callback_data="admin:tttask:videos:3", style="primary"),
                btn("5+", callback_data="admin:tttask:videos:5", style="primary"),
            ],
            [btn("Cancel", callback_data="admin_cancel", style="danger", emoji_key="back")],
        ]
    )


def _tt_stay_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                btn("0h (Instant)", callback_data="admin:tttask:stay:0", style="success"),
                btn("24h", callback_data="admin:tttask:stay:24", style="primary"),
                btn("72h", callback_data="admin:tttask:stay:72", style="primary"),
                btn("168h (7d)", callback_data="admin:tttask:stay:168", style="primary"),
            ],
            [btn("Cancel", callback_data="admin_cancel", style="danger", emoji_key="back")],
        ]
    )


@admin_router.callback_query(F.data == "admin:task:add:tt")
async def cb_admin_task_add_tt(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    if callback.message:
        await _safe_edit(
            callback.message,
            f"{e('fire')} <b>Add TikTok Task (Step 1/9)</b>\n\n"
            "<blockquote>Select the required <b>TikTok Action Type</b>:</blockquote>",
            InlineKeyboardMarkup(
                inline_keyboard=[
                    [
                        btn("Follow Account", callback_data="admin:tttask:type:tt_follow", style="success", emoji_key="user"),
                    ],
                    [
                        btn("Comment on Video", callback_data="admin:tttask:type:tt_comment", style="primary", emoji_key="megaphone"),
                        btn("Like Video", callback_data="admin:tttask:type:tt_like", style="primary", emoji_key="fire"),
                    ],
                    [btn("Cancel", callback_data="admin_cancel", style="danger", emoji_key="back")],
                ]
            ),
        )
    await callback.answer()


@admin_router.callback_query(F.data.startswith("admin:tttask:type:"))
async def cb_admin_tttask_type(callback: CallbackQuery, state: FSMContext) -> None:
    task_type = callback.data.split(":")[-1]
    if task_type not in TT_TASK_TYPE_LABELS:
        await callback.answer("Invalid TikTok action type.", show_alert=True)
        return

    await state.update_data(tt_task_type=task_type)
    await state.set_state(AdminStates.tt_task_target)

    if task_type == "tt_follow":
        prompt = (
            f"{e('fire')} <b>Add TikTok Task — {TT_TASK_TYPE_LABELS[task_type]} (Step 2/9)</b>\n\n"
            "<blockquote>Send the target TikTok <b>@username</b> or profile URL "
            "(e.g. <code>@brandname</code> or <code>https://www.tiktok.com/@brandname</code>):</blockquote>"
        )
    else:
        prompt = (
            f"{e('fire')} <b>Add TikTok Task — {TT_TASK_TYPE_LABELS[task_type]} (Step 2/9)</b>\n\n"
            "<blockquote>Send any full or short <b>TikTok Video URL</b> "
            "(e.g. <code>https://www.tiktok.com/@user/video/1234567890</code>, "
            "<code>https://vm.tiktok.com/...</code>, or <code>https://vt.tiktok.com/...</code>):</blockquote>"
        )

    if callback.message:
        await _safe_edit(callback.message, prompt, _cancel_kb())
    await callback.answer()


@admin_router.message(AdminStates.tt_task_target)
async def msg_tt_task_target(message: Message, state: FSMContext) -> None:
    data = await state.get_data()
    task_type = data.get("tt_task_type", "tt_follow")
    raw = (message.text or "").strip()
    provider = get_tiktok_provider()

    if task_type == "tt_follow":
        try:
            handle = extract_tiktok_handle(raw)
        except TikTokServiceError as exc:
            await message.answer(
                f"{e('error')} {escape(exc.message)}\n"
                "Send a valid TikTok <code>@username</code> or profile URL:",
                reply_markup=_cancel_kb(),
            )
            return

        sec_uid: Optional[str] = None
        try:
            profile = await provider.get_user_profile(handle)
            sec_uid = (profile.sec_uid or "").strip() or None
            if profile.username:
                handle = profile.username.lower()
        except Exception as exc:
            logger.info("Could not pre-cache TikTok secUid for @%s (%s); continuing.", handle, exc)

        invite_link = f"https://www.tiktok.com/@{handle}"
        await state.update_data(
            tt_target_handle=handle,
            tt_target_sec_uid=sec_uid,
            tt_target_video_id=None,
            tt_invite_link=invite_link,
        )
        default_hint = f"Follow @{handle} on TikTok"
    else:
        if not raw.startswith(("http://", "https://")) and "tiktok.com" not in raw.lower():
            await message.answer(
                f"{e('error')} Please send a valid TikTok video URL "
                "(e.g. <code>https://www.tiktok.com/@user/video/...</code> or <code>https://vm.tiktok.com/...</code>):",
                reply_markup=_cancel_kb(),
            )
            return
        try:
            video_id = await provider.resolve_video_id(raw)
        except TikTokProviderError as exc:
            await message.answer(
                f"{e('error')} {escape(str(exc))}\n"
                "Please double-check the TikTok video URL and send it again:",
                reply_markup=_cancel_kb(),
            )
            return

        invite_link = raw if raw.startswith(("http://", "https://")) else f"https://{raw}"
        await state.update_data(
            tt_target_handle=None,
            tt_target_sec_uid=None,
            tt_target_video_id=video_id,
            tt_invite_link=invite_link,
        )
        default_hint = f"{TT_TASK_TYPE_LABELS[task_type]} (#{video_id[-6:]})"

    await state.set_state(AdminStates.tt_task_title)
    await message.answer(
        f"{e('fire')} <b>Add TikTok Task (Step 3/9)</b>\n\n"
        f"<blockquote>Target saved!\n"
        f"Enter the <b>Task Title</b> (e.g. <code>{escape(default_hint)}</code>):</blockquote>",
        reply_markup=_cancel_kb(),
    )


@admin_router.message(AdminStates.tt_task_title)
async def msg_tt_task_title(message: Message, state: FSMContext) -> None:
    title = (message.text or "").strip()
    if not title or len(title) > 120:
        await message.answer(
            "Title must be 1–120 characters. Please try again:",
            reply_markup=_cancel_kb(),
        )
        return
    await state.update_data(tt_title=title)
    await state.set_state(AdminStates.tt_task_reward)
    await message.answer(
        f"{e('usdt')} <b>Add TikTok Task (Step 4/9)</b>\n\n"
        "<blockquote>Enter the <b>Reward in USDT</b> (e.g. <code>0.05</code>):</blockquote>",
        reply_markup=_cancel_kb(),
    )


@admin_router.message(AdminStates.tt_task_reward)
async def msg_tt_task_reward(message: Message, state: FSMContext) -> None:
    raw = (message.text or "").strip().replace("$", "")
    try:
        val = Decimal(raw)
        if not val.is_finite() or val <= 0:
            raise InvalidOperation()
    except InvalidOperation:
        await message.answer(
            "Please enter a valid positive USDT amount (e.g. <code>0.05</code>):",
            reply_markup=_cancel_kb(),
        )
        return

    await state.update_data(tt_reward=str(val))
    await state.set_state(AdminStates.tt_task_min_followers)
    await message.answer(
        f"{e('shield')} <b>Add TikTok Task (Step 5/9)</b>\n\n"
        "<blockquote>Select or type <b>Minimum Followers Required</b> "
        "(<code>0</code> for any TikTok account):</blockquote>",
        reply_markup=_tt_followers_kb(),
    )


@admin_router.callback_query(
    AdminStates.tt_task_min_followers, F.data.startswith("admin:tttask:followers:")
)
async def cb_tt_task_min_followers(callback: CallbackQuery, state: FSMContext) -> None:
    val = int(callback.data.split(":")[-1])
    await state.update_data(tt_min_followers=val)
    await state.set_state(AdminStates.tt_task_min_likes)
    if callback.message:
        await _safe_edit(
            callback.message,
            f"{e('fire')} <b>Add TikTok Task (Step 6/9)</b>\n\n"
            f"<blockquote>Min Followers: <b>{val}</b>\n"
            "Select or type <b>Minimum Total Likes Required</b> "
            "(<code>0</code> for any):</blockquote>",
            _tt_likes_kb(),
        )
    await callback.answer()


@admin_router.message(AdminStates.tt_task_min_followers)
async def msg_tt_task_min_followers(message: Message, state: FSMContext) -> None:
    raw = (message.text or "").strip()
    if not raw.isdigit():
        await message.answer(
            "Enter a non-negative integer for minimum followers (e.g. <code>0</code> or <code>50</code>):",
            reply_markup=_tt_followers_kb(),
        )
        return
    val = int(raw)
    await state.update_data(tt_min_followers=val)
    await state.set_state(AdminStates.tt_task_min_likes)
    await message.answer(
        f"{e('fire')} <b>Add TikTok Task (Step 6/9)</b>\n\n"
        f"<blockquote>Min Followers: <b>{val}</b>\n"
        "Select or type <b>Minimum Total Likes Required</b> "
        "(<code>0</code> for any):</blockquote>",
        reply_markup=_tt_likes_kb(),
    )


@admin_router.callback_query(
    AdminStates.tt_task_min_likes, F.data.startswith("admin:tttask:likes:")
)
async def cb_tt_task_min_likes(callback: CallbackQuery, state: FSMContext) -> None:
    val = int(callback.data.split(":")[-1])
    await state.update_data(tt_min_likes=val)
    await state.set_state(AdminStates.tt_task_min_videos)
    if callback.message:
        await _safe_edit(
            callback.message,
            f"{e('tasks')} <b>Add TikTok Task (Step 7/9)</b>\n\n"
            f"<blockquote>Min Likes: <b>{val}</b>\n"
            "Select or type <b>Minimum Videos Posted</b> "
            "(<code>0</code> for any):</blockquote>",
            _tt_videos_kb(),
        )
    await callback.answer()


@admin_router.message(AdminStates.tt_task_min_likes)
async def msg_tt_task_min_likes(message: Message, state: FSMContext) -> None:
    raw = (message.text or "").strip()
    if not raw.isdigit():
        await message.answer(
            "Enter a non-negative integer for minimum total likes (e.g. <code>0</code> or <code>200</code>):",
            reply_markup=_tt_likes_kb(),
        )
        return
    val = int(raw)
    await state.update_data(tt_min_likes=val)
    await state.set_state(AdminStates.tt_task_min_videos)
    await message.answer(
        f"{e('tasks')} <b>Add TikTok Task (Step 7/9)</b>\n\n"
        f"<blockquote>Min Likes: <b>{val}</b>\n"
        "Select or type <b>Minimum Videos Posted</b> "
        "(<code>0</code> for any):</blockquote>",
        reply_markup=_tt_videos_kb(),
    )


@admin_router.callback_query(
    AdminStates.tt_task_min_videos, F.data.startswith("admin:tttask:videos:")
)
async def cb_tt_task_min_videos(callback: CallbackQuery, state: FSMContext) -> None:
    val = int(callback.data.split(":")[-1])
    await state.update_data(tt_min_videos=val)
    await state.set_state(AdminStates.tt_task_stay_hours)
    if callback.message:
        await _safe_edit(
            callback.message,
            f"{e('clock')} <b>Add TikTok Task (Step 8/9)</b>\n\n"
            f"<blockquote>Min Videos: <b>{val}</b>\n"
            "Select or type <b>Stay / Hold Hours</b> "
            "(<code>0</code> for instant safe completion, or <code>24</code>–<code>180</code> hours for follow hold monitoring):</blockquote>",
            _tt_stay_kb(),
        )
    await callback.answer()


@admin_router.message(AdminStates.tt_task_min_videos)
async def msg_tt_task_min_videos(message: Message, state: FSMContext) -> None:
    raw = (message.text or "").strip()
    if not raw.isdigit():
        await message.answer(
            "Enter a non-negative integer for minimum videos posted (e.g. <code>0</code> or <code>3</code>):",
            reply_markup=_tt_videos_kb(),
        )
        return
    val = int(raw)
    await state.update_data(tt_min_videos=val)
    await state.set_state(AdminStates.tt_task_stay_hours)
    await message.answer(
        f"{e('clock')} <b>Add TikTok Task (Step 8/9)</b>\n\n"
        f"<blockquote>Min Videos: <b>{val}</b>\n"
        "Select or type <b>Stay / Hold Hours</b> "
        "(<code>0</code> for instant safe completion, or <code>24</code>–<code>180</code> hours for follow hold monitoring):</blockquote>",
        reply_markup=_tt_stay_kb(),
    )


@admin_router.callback_query(
    AdminStates.tt_task_stay_hours, F.data.startswith("admin:tttask:stay:")
)
async def cb_tt_task_stay_hours(callback: CallbackQuery, state: FSMContext) -> None:
    val = int(callback.data.split(":")[-1])
    await state.update_data(tt_stay_hours=val)
    await state.set_state(AdminStates.tt_task_max_users)
    if callback.message:
        await _safe_edit(
            callback.message,
            f"{e('users')} <b>Add TikTok Task (Step 9/9)</b>\n\n"
            f"<blockquote>Stay / Hold: <b>{'Instant Safe' if val == 0 else f'{val}h'}</b>\n"
            "Enter <b>Max Users</b> (<code>0</code> for unlimited):</blockquote>",
            _cancel_kb(),
        )
    await callback.answer()


@admin_router.message(AdminStates.tt_task_stay_hours)
async def msg_tt_task_stay_hours(message: Message, state: FSMContext) -> None:
    raw = (message.text or "").strip()
    if not raw.isdigit() or int(raw) > 180:
        await message.answer(
            "Enter a whole number of hours between <code>0</code> and <code>180</code>:",
            reply_markup=_tt_stay_kb(),
        )
        return
    val = int(raw)
    await state.update_data(tt_stay_hours=val)
    await state.set_state(AdminStates.tt_task_max_users)
    await message.answer(
        f"{e('users')} <b>Add TikTok Task (Step 9/9)</b>\n\n"
        f"<blockquote>Stay / Hold: <b>{'Instant Safe' if val == 0 else f'{val}h'}</b>\n"
        "Enter <b>Max Users</b> (<code>0</code> for unlimited):</blockquote>",
        reply_markup=_cancel_kb(),
    )


@admin_router.message(AdminStates.tt_task_max_users)
async def msg_tt_task_max_users(
    message: Message, db: Database, bot: Bot, state: FSMContext
) -> None:
    raw = (message.text or "").strip()
    if not raw.isdigit():
        await message.answer(
            "Please enter a non-negative integer (<code>0</code> for unlimited).",
            reply_markup=_cancel_kb(),
        )
        return

    await state.update_data(pending_task_platform="tiktok", pending_max_users=int(raw))
    await _prompt_task_audience_step(message, db, state)


@admin_router.message(AdminStates.task_chat_id)
async def msg_task_chat_id(message: Message, bot: Bot, state: FSMContext) -> None:
    try:
        raw_chat_id, auto_title = _extract_channel_from_message(message)
        if not raw_chat_id:
            await message.answer(
                f"{e('error')} <b>Invalid Channel Input</b>\n\n"
                "Please forward a message from the channel, or send its <b>@username</b> "
                "or numeric <b>-100...</b> ID (or tap Cancel below).",
                reply_markup=_cancel_kb(),
            )
            return

        is_admin, chat_title, err_reason = await _verify_bot_is_admin(bot, raw_chat_id)
        if not is_admin:
            detail = f"\n<i>Details: {escape(err_reason)}</i>" if err_reason else ""
            await message.answer(
                f"{e('error')} <b>Cannot Verify Admin Access for <code>{escape(raw_chat_id)}</code></b>\n\n"
                "<blockquote>Grant the bot <b>Administrator</b> access so real-time <code>chat_member</code> "
                f"leave monitoring works, then try again or tap Cancel.{detail}</blockquote>",
                reply_markup=_cancel_kb(),
            )
            return

        await state.update_data(task_chat_id=raw_chat_id, task_default_title=chat_title or auto_title)
        await state.set_state(AdminStates.task_invite_link)
        await message.answer(
            f"{e('success')} Bot admin verified in <b>{escape(chat_title or raw_chat_id)}</b>!\n\n"
            "<b>Step 2/6:</b> Send the channel <b>Invite Link</b> (<code>https://t.me/...</code>):",
            reply_markup=_cancel_kb(),
            disable_web_page_preview=True,
        )
    except Exception as exc:
        logger.exception("Unexpected error in msg_task_chat_id: %s", exc)
        await message.answer(
            f"{e('error')} <b>Could not process channel input.</b>\n"
            "Please try again with a valid <code>@username</code>, <code>-100...</code> ID, "
            "or forwarded channel message, or tap Cancel.",
            reply_markup=_cancel_kb(),
        )


@admin_router.message(AdminStates.task_invite_link)
async def msg_task_invite_link(message: Message, state: FSMContext) -> None:
    link = (message.text or "").strip()
    if not (link.startswith("https://t.me/") or link.startswith("http://t.me/")):
        await message.answer("Please send a valid Telegram link starting with <code>https://t.me/</code>.", reply_markup=_cancel_kb("admin:tasks"))
        return

    data = await state.get_data()
    default_title = data.get("task_default_title", "")
    await state.update_data(task_invite_link=link)
    await state.set_state(AdminStates.task_title)
    hint = f" (or send <code>.</code> to use <b>{escape(default_title)}</b>)" if default_title else ""
    await message.answer(
        f"<b>Step 3/6:</b> Send the task <b>Title</b>{hint}:",
        reply_markup=_cancel_kb("admin:tasks"),
    )


@admin_router.message(AdminStates.task_title)
async def msg_task_title(message: Message, state: FSMContext) -> None:
    data = await state.get_data()
    raw_title = (message.text or "").strip()
    title = data.get("task_default_title", "") if raw_title == "." else raw_title
    if not title:
        await message.answer("Title cannot be empty.", reply_markup=_cancel_kb("admin:tasks"))
        return

    await state.update_data(task_title=title)
    await state.set_state(AdminStates.task_reward)
    await message.answer(
        "<b>Step 4/6:</b> Enter the <b>Reward in USDT</b> (e.g. <code>0.05</code>):",
        reply_markup=_cancel_kb("admin:tasks"),
    )


@admin_router.message(AdminStates.task_reward)
async def msg_task_reward(message: Message, state: FSMContext) -> None:
    try:
        reward = Decimal((message.text or "").strip())
        if reward <= 0:
            raise InvalidOperation
    except InvalidOperation:
        await message.answer("Please enter a positive decimal number (e.g. <code>0.05</code>).", reply_markup=_cancel_kb("admin:tasks"))
        return

    await state.update_data(task_reward=str(reward))
    await state.set_state(AdminStates.task_stay_hours)
    await message.answer(
        "<b>Step 5/6:</b> Enter the required <b>Stay Duration in Hours</b> (e.g. <code>24</code>):",
        reply_markup=_cancel_kb("admin:tasks"),
    )


@admin_router.message(AdminStates.task_stay_hours)
async def msg_task_stay_hours(message: Message, state: FSMContext) -> None:
    raw = (message.text or "").strip()
    if not raw.isdigit() or int(raw) < 1:
        await message.answer("Please enter a positive integer (e.g. <code>24</code>).", reply_markup=_cancel_kb("admin:tasks"))
        return

    await state.update_data(task_stay_hours=int(raw))
    await state.set_state(AdminStates.task_max_users)
    await message.answer(
        "<b>Step 6/6:</b> Enter <b>Max Users</b> (enter <code>0</code> for unlimited):",
        reply_markup=_cancel_kb("admin:tasks"),
    )


@admin_router.message(AdminStates.task_max_users)
async def msg_task_max_users(
    message: Message, db: Database, bot: Bot, state: FSMContext
) -> None:
    raw = (message.text or "").strip()
    if not raw.isdigit():
        await message.answer("Please enter a non-negative integer (<code>0</code> for unlimited).", reply_markup=_cancel_kb("admin:tasks"))
        return

    await state.update_data(pending_task_platform="telegram", pending_max_users=int(raw))
    await _prompt_task_audience_step(message, db, state)


async def _prompt_task_audience_step(
    message: Message, db: Database, state: FSMContext
) -> None:
    default_allow = (await db.get_setting("antifraud_default_allow_duplicates", "false")).lower() == "true"
    default_label = "All Users (Include Duplicates) 🌐" if default_allow else "Organic Only (Block Duplicates) 🛡️"
    await state.set_state(AdminStates.task_audience_confirm)
    await message.answer(
        f"{e('shield')} <b>Final Step — Task Audience Filter</b>\n\n"
        f"<blockquote>"
        f"<b>Who can see and complete this task?</b>\n"
        f"Default Mode: <code>{default_label}</code>"
        f"</blockquote>\n\n"
        f"Choose the audience below to publish this task:",
        reply_markup=InlineKeyboardMarkup(
            inline_keyboard=[
                [
                    btn(
                        "Organic Only (Block Duplicates)",
                        callback_data="admin:task:create_aud:organic",
                        style="success",
                        emoji_key="shield",
                    )
                ],
                [
                    btn(
                        "All Users (Include Duplicates)",
                        callback_data="admin:task:create_aud:all",
                        style="primary",
                        emoji_key="users",
                    )
                ],
                [
                    btn("Cancel", callback_data="admin_cancel", style="danger", emoji_key="back"),
                ],
            ]
        ),
    )


@admin_router.callback_query(
    AdminStates.task_audience_confirm,
    F.data.in_({"admin:task:create_aud:organic", "admin:task:create_aud:all"}),
)
async def cb_admin_task_create_audience(
    callback: CallbackQuery, db: Database, bot: Bot, state: FSMContext
) -> None:
    if not callback.message:
        return
    allow_duplicates = callback.data.endswith(":all")
    data = await state.get_data()
    platform = (data.get("pending_task_platform") or "telegram").lower()
    max_users = int(data.get("pending_max_users", 0))
    aud_badge = "All Users 🌐" if allow_duplicates else "Organic Only 🛡️"

    if platform == "twitter":
        task_type = data.get("x_task_type", "x_follow")
        target_handle = data.get("x_target_handle")
        target_tweet_id = data.get("x_target_tweet_id")
        synthetic_chat_id = f"x:{target_handle or target_tweet_id or 'task'}"
        task = await db.add_task(
            chat_id=synthetic_chat_id,
            title=data["x_title"],
            invite_link=data["x_invite_link"],
            reward=Decimal(data["x_reward"]),
            stay_hours=int(data.get("x_stay_hours", 0)),
            max_users=max_users,
            platform="twitter",
            task_type=task_type,
            target_x_handle=target_handle,
            target_tweet_id=target_tweet_id,
            min_followers=int(data.get("x_min_followers", 0)),
            min_account_age_days=int(data.get("x_min_age", 0)),
            allow_duplicates=allow_duplicates,
        )
    elif platform == "tiktok":
        task_type = data.get("tt_task_type", "tt_follow")
        target_handle = data.get("tt_target_handle")
        target_sec_uid = data.get("tt_target_sec_uid")
        target_video_id = data.get("tt_target_video_id")
        synthetic_chat_id = f"tt:{target_handle or target_video_id or 'task'}"
        task = await db.add_task(
            chat_id=synthetic_chat_id,
            title=data["tt_title"],
            invite_link=data["tt_invite_link"],
            reward=Decimal(data["tt_reward"]),
            stay_hours=int(data.get("tt_stay_hours", 0)),
            max_users=max_users,
            platform="tiktok",
            task_type=task_type,
            min_followers=int(data.get("tt_min_followers", 0)),
            target_tt_handle=target_handle,
            target_tt_sec_uid=target_sec_uid,
            target_tt_video_id=target_video_id,
            min_likes=int(data.get("tt_min_likes", 0)),
            min_videos=int(data.get("tt_min_videos", 0)),
            allow_duplicates=allow_duplicates,
        )
    else:
        task_type = "tg_join"
        task = await db.add_task(
            chat_id=data["task_chat_id"],
            title=data["task_title"],
            invite_link=data["task_invite_link"],
            reward=Decimal(data["task_reward"]),
            stay_hours=int(data["task_stay_hours"]),
            max_users=max_users,
            allow_duplicates=allow_duplicates,
        )

    await state.clear()

    posted_msg_id = await post_new_task_to_channel(bot, db, task)
    try:
        payload = {
            "action": "created",
            "task_id": task["id"],
            "platform": platform,
            "task_type": task_type,
            "title": task["title"],
            "reward": float(Decimal(task["reward"])),
            "stay_hours": int(task["stay_hours"]),
            "max_users": int(task["max_users"]),
            "is_active": bool(task["is_active"]),
            "allow_duplicates": bool(task.get("allow_duplicates", False)),
        }
        await publish_global_event("task_updated", payload)
        await publish_global_event("tasks_updated", {"task_id": task["id"]})
    except Exception as exc:
        logger.debug("Could not publish task_updated create event: %s", exc)

    ch_note = f"\n{e('bell')} <b>Task Channel:</b> Live alert posted!" if posted_msg_id else ""
    cap = "Unlimited" if task["max_users"] == 0 else str(task["max_users"])
    stay_label = "Instant Safe" if int(task["stay_hours"]) <= 0 else f"{task['stay_hours']}h"

    if platform == "twitter":
        text = (
            f"{e('success')} <b>X Task #{task['id']} Created!</b>\n\n"
            f"<blockquote>"
            f"{e('link')} <b>Platform:</b> <b>X (Twitter) — {X_TASK_TYPE_LABELS.get(task_type, task_type)}</b>\n"
            f"<b>Title:</b> {escape(task['title'])}\n"
            f"{e('usdt')} <b>Reward:</b> <code>${Decimal(task['reward']):.4f} USDT</code>\n"
            f"{e('shield')} <b>Audience:</b> <b>{aud_badge}</b>\n"
            f"{e('shield')} <b>Min Followers:</b> <b>{task['min_followers']}</b> | <b>Min Age:</b> <b>{task['min_account_age_days']}d</b>\n"
            f"{e('clock')} <b>Hold:</b> <b>{stay_label}</b> | <b>Cap:</b> <b>{cap}</b>"
            f"{ch_note}"
            f"</blockquote>"
        )
    elif platform == "tiktok":
        text = (
            f"{e('success')} <b>TikTok Task #{task['id']} Created!</b>\n\n"
            f"<blockquote>"
            f"{e('fire')} <b>Platform:</b> <b>TikTok — {TT_TASK_TYPE_LABELS.get(task_type, task_type)}</b>\n"
            f"<b>Title:</b> {escape(task['title'])}\n"
            f"{e('usdt')} <b>Reward:</b> <code>${Decimal(task['reward']):.4f} USDT</code>\n"
            f"{e('shield')} <b>Audience:</b> <b>{aud_badge}</b>\n"
            f"{e('shield')} <b>Min Followers:</b> <b>{task['min_followers']}</b> | "
            f"<b>Min Likes:</b> <b>{task['min_likes']}</b> | <b>Min Videos:</b> <b>{task['min_videos']}</b>\n"
            f"{e('clock')} <b>Hold:</b> <b>{stay_label}</b> | <b>Cap:</b> <b>{cap}</b>"
            f"{ch_note}"
            f"</blockquote>"
        )
    else:
        text = (
            f"{e('success')} <b>Task #{task['id']} Created!</b>\n\n"
            f"<blockquote>"
            f"<b>Title:</b> {escape(task['title'])}\n"
            f"{e('usdt')} <b>Reward:</b> <code>${Decimal(task['reward']):.4f} USDT</code>\n"
            f"{e('shield')} <b>Audience:</b> <b>{aud_badge}</b>\n"
            f"{e('clock')} <b>Stay:</b> <b>{task['stay_hours']}h</b> | <b>Cap:</b> <b>{cap}</b>"
            f"{ch_note}"
            f"</blockquote>"
        )

    await _safe_edit(
        callback.message,
        text,
        InlineKeyboardMarkup(
            inline_keyboard=[
                [
                    btn("Task Manager", callback_data="admin:tasks", style="primary", emoji_key="tasks"),
                    btn("Admin Panel", callback_data="menu:admin", style="danger", emoji_key="back"),
                ]
            ]
        ),
    )
    await callback.answer("Task published!")


# ------------------------------------------------------------------
# Referral & Bot Settings + Channels & Notifications (Phase 5)
# ------------------------------------------------------------------
async def _render_settings(message: Message, db: Database) -> None:
    s = await db.get_all_settings()
    cond = s.get("ref_condition", "BOTH").upper()
    ip_on = s.get("ip_verify_enabled", "true").lower() == "true"
    x_on = s.get("x_tasks_enabled", "true").lower() == "true"
    tt_on = s.get("tt_tasks_enabled", "true").lower() == "true"
    tt_provider_label = (s.get("tiktok_provider") or "scrapecreators").strip() or "scrapecreators"
    task_ch = s.get("task_channel", "").strip() or "Not set"
    payout_ch = s.get("payout_channel_id", "").strip() or "Not set"

    text = (
        f"{e('settings')} <b>Referral &amp; Bot Settings</b>\n\n"
        f"<blockquote>"
        f"<b>Referral Condition:</b> <code>{cond}</code>\n"
        f"{e('usdt')} <b>Referral Reward:</b> <code>${Decimal(s.get('ref_reward', '0.05')):.4f} USDT</code>\n"
        f"{e('withdraw')} <b>Min Withdrawal:</b> <code>${Decimal(s.get('min_withdraw', '1.00')):.2f} USDT</code>\n"
        f"{e('warning')} <b>Max Warnings (Ban):</b> <b>{s.get('max_warnings_ban', '3')}</b>\n"
        f"{e('shield')} <b>IP Verification:</b> <b>{'ON' if ip_on else 'OFF'}</b>\n"
        f"{e('link')} <b>X (Twitter) Tasks:</b> <b>{'ON' if x_on else 'OFF'}</b> "
        f"(Provider: <code>{escape(config.x_provider)}</code>)\n"
        f"{e('fire')} <b>TikTok Tasks:</b> <b>{'ON' if tt_on else 'OFF'}</b> "
        f"(Provider: <code>{escape(tt_provider_label)}</code>)\n"
        f"{e('channel')} <b>Task Channel:</b> <code>{escape(task_ch)}</code>\n"
        f"{e('trophy')} <b>Payout Channel:</b> <code>{escape(payout_ch)}</code>"
        f"</blockquote>\n\n"
        f"Tap a referral condition below to switch live:"
    )

    markup = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                btn("JOIN_ONLY", callback_data="admin:setcond:JOIN_ONLY", style="success" if cond == "JOIN_ONLY" else "primary"),
                btn("TASK_ONLY", callback_data="admin:setcond:TASK_ONLY", style="success" if cond == "TASK_ONLY" else "primary"),
                btn("BOTH", callback_data="admin:setcond:BOTH", style="success" if cond == "BOTH" else "primary"),
            ],
            [
                btn(
                    f"IP Verification: {'ON' if ip_on else 'OFF'}",
                    callback_data="admin:toggle_ip_verify",
                    style="success" if ip_on else "danger",
                    emoji_key="shield",
                ),
                btn(
                    f"X Tasks: {'ON' if x_on else 'OFF'}",
                    callback_data="admin:toggle_x_tasks",
                    style="success" if x_on else "danger",
                    emoji_key="link",
                ),
            ],
            [
                btn(
                    f"TikTok Tasks: {'ON' if tt_on else 'OFF'}",
                    callback_data="admin:toggle_tt_tasks",
                    style="success" if tt_on else "danger",
                    emoji_key="fire",
                ),
                btn(
                    "TikTok Settings (ScrapeCreators)",
                    callback_data="admin:tt",
                    style="primary",
                    emoji_key="settings",
                ),
            ],
            [
                btn("Payment Methods", callback_data="admin:pm", style="success", emoji_key="withdraw"),
                btn("Channels & Notifications", callback_data="admin:channels", style="primary", emoji_key="bell"),
            ],
            [
                btn("Ref Reward", callback_data="admin:editset:ref_reward", style="primary", emoji_key="usdt"),
                btn("Min Withdraw", callback_data="admin:editset:min_withdraw", style="primary", emoji_key="withdraw"),
            ],
            [
                btn("Max Warnings", callback_data="admin:editset:max_warnings_ban", style="primary", emoji_key="warning"),
                btn("Back to Admin", callback_data="menu:admin", style="danger", emoji_key="back"),
            ],
        ]
    )
    await _safe_edit(message, text, markup)


async def _render_channels_settings(message: Message, db: Database) -> None:
    s = await db.get_all_settings()
    task_ch = s.get("task_channel", "").strip() or "Not set"
    payout_ch = s.get("payout_channel_id", "").strip() or "Not set"
    task_on = s.get("task_channel_enabled", "true").lower() == "true"
    payout_on = s.get("payout_channel_enabled", "true").lower() == "true"

    text = (
        f"{e('bell')} <b>Channels &amp; Notifications</b>\n\n"
        f"<blockquote>"
        f"{e('channel')} <b>Task Channel:</b> <code>{escape(task_ch)}</code>\n"
        f"<b>Task Alerts:</b> <b>{'ON' if task_on else 'OFF'}</b>\n\n"
        f"{e('trophy')} <b>Payout Channel:</b> <code>{escape(payout_ch)}</code>\n"
        f"<b>Live Payouts:</b> <b>{'ON' if payout_on else 'OFF'}</b>"
        f"</blockquote>\n\n"
        f"Both channels support <code>@username</code> or numeric <code>-100...</code> IDs."
    )
    markup = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                btn("Set Task Channel", callback_data="admin:ch:set:task_channel", style="primary", emoji_key="channel"),
                btn(
                    f"Task Alerts: {'ON' if task_on else 'OFF'}",
                    callback_data="admin:ch:toggle:task_channel_enabled",
                    style="success" if task_on else "danger",
                    emoji_key="bell",
                ),
            ],
            [
                btn("Set Payout Channel", callback_data="admin:ch:set:payout_channel_id", style="primary", emoji_key="trophy"),
                btn(
                    f"Live Payouts: {'ON' if payout_on else 'OFF'}",
                    callback_data="admin:ch:toggle:payout_channel_enabled",
                    style="success" if payout_on else "danger",
                    emoji_key="live",
                ),
            ],
            [
                btn("Send Test Task Post", callback_data="admin:ch:test:task", style="primary", emoji_key="fire"),
                btn("Send Test Payout Post", callback_data="admin:ch:test:payout", style="primary", emoji_key="money_bag"),
            ],
            [btn("Back to Settings", callback_data="admin:settings", style="danger", emoji_key="back")],
        ]
    )
    await _safe_edit(message, text, markup)


@admin_router.callback_query(F.data == "admin:settings")
async def cb_admin_settings(callback: CallbackQuery, db: Database, state: FSMContext) -> None:
    await state.clear()
    if callback.message:
        await _render_settings(callback.message, db)
    await callback.answer()


@admin_router.callback_query(F.data == "admin:channels")
async def cb_admin_channels(callback: CallbackQuery, db: Database, state: FSMContext) -> None:
    await state.clear()
    if callback.message:
        await _render_channels_settings(callback.message, db)
    await callback.answer()


@admin_router.callback_query(F.data.startswith("admin:ch:toggle:"))
async def cb_admin_ch_toggle(callback: CallbackQuery, db: Database) -> None:
    key = callback.data.split(":")[-1]
    if key not in {"task_channel_enabled", "payout_channel_enabled"}:
        await callback.answer("Invalid option.", show_alert=True)
        return
    current = (await db.get_setting(key, "true")).lower() == "true"
    new_val = "false" if current else "true"
    await db.set_setting(key, new_val)
    if callback.message:
        await _render_channels_settings(callback.message, db)
    label = "Task Alerts" if key == "task_channel_enabled" else "Live Payouts"
    await callback.answer(f"{label} turned {'ON' if new_val == 'true' else 'OFF'}.")


@admin_router.callback_query(F.data.startswith("admin:ch:set:"))
async def cb_admin_ch_set(callback: CallbackQuery, state: FSMContext) -> None:
    key = callback.data.split(":")[-1]
    if key not in {"task_channel", "payout_channel_id"}:
        await callback.answer("Invalid channel key.", show_alert=True)
        return
    title = "Task Channel" if key == "task_channel" else "Payout Channel"
    await state.set_state(AdminStates.edit_channel)
    await state.update_data(channel_setting_key=key)
    if callback.message:
        await _safe_edit(
            callback.message,
            f"{e('channel')} <b>Set {title}</b>\n\n"
            "<blockquote>Send the channel <b>@username</b> or numeric <b>-100...</b> ID "
            "(or forward a message from the channel).\n"
            "Send <code>clear</code> to disable it.\n\n"
            "<i>The bot must be an Administrator with Post Messages permission.</i></blockquote>",
            _cancel_kb("admin:channels"),
        )
    await callback.answer()


@admin_router.message(AdminStates.edit_channel)
async def msg_admin_edit_channel(
    message: Message, db: Database, bot: Bot, state: FSMContext
) -> None:
    try:
        data = await state.get_data()
        key = data.get("channel_setting_key", "")
        if key not in {"task_channel", "payout_channel_id"}:
            await state.clear()
            return

        raw_text = (message.text or "").strip()
        if raw_text.lower() == "clear":
            await db.set_setting(key, "")
            await state.clear()
            await message.answer(
                f"{e('success')} Channel cleared and disabled.",
                reply_markup=InlineKeyboardMarkup(
                    inline_keyboard=[[btn("Back to Channels", callback_data="admin:channels", style="primary", emoji_key="bell")]]
                ),
            )
            return

        raw, _ = _extract_channel_from_message(message)
        if not raw:
            await message.answer(
                f"{e('error')} <b>Invalid Channel Input</b>\n\n"
                "Please send a valid <b>@username</b>, numeric <b>-100...</b> ID, "
                "forward a channel message, or send <code>clear</code>.",
                reply_markup=_cancel_kb(),
            )
            return

        ok, stored_id, chat_title = await verify_channel_post_permission(bot, raw)
        if not ok or not stored_id:
            await message.answer(
                f"{e('error')} <b>Verification Failed for <code>{escape(raw)}</code></b>\n\n"
                "<blockquote>Make sure the bot is added as an <b>Administrator</b> in that channel "
                "with <b>Post Messages</b> permission, then try again or tap Cancel.</blockquote>",
                reply_markup=_cancel_kb(),
            )
            return

        await db.set_setting(key, stored_id)
        await state.clear()
        await message.answer(
            f"{e('success')} Saved <b>{escape(chat_title or stored_id)}</b> (<code>{escape(stored_id)}</code>)!",
            reply_markup=InlineKeyboardMarkup(
                inline_keyboard=[
                    [
                        btn("Channels & Notifications", callback_data="admin:channels", style="primary", emoji_key="bell"),
                        btn("Admin Panel", callback_data="menu:admin", style="danger", emoji_key="back"),
                    ]
                ]
            ),
        )
    except Exception as exc:
        logger.exception("Unexpected error in msg_admin_edit_channel: %s", exc)
        await message.answer(
            f"{e('error')} <b>Could not process channel input.</b>\n"
            "Please try again with a valid <code>@username</code>, <code>-100...</code> ID, "
            "or forwarded channel message, or tap Cancel.",
            reply_markup=_cancel_kb(),
        )


@admin_router.callback_query(F.data.startswith("admin:ch:test:"))
async def cb_admin_ch_test(callback: CallbackQuery, db: Database, bot: Bot) -> None:
    target = callback.data.split(":")[-1]
    if target == "task":
        ok, msg = await send_test_task_post(bot, db)
    else:
        ok, msg = await send_test_payout_post(bot, db)
    await callback.answer(msg[:195], show_alert=True)


@admin_router.callback_query(F.data == "admin:toggle_ip_verify")
async def cb_admin_toggle_ip_verify(callback: CallbackQuery, db: Database) -> None:
    current = (await db.get_setting("ip_verify_enabled", "true")).lower() == "true"
    new_val = "false" if current else "true"
    await db.set_setting("ip_verify_enabled", new_val)
    if callback.message:
        await _render_settings(callback.message, db)
    await callback.answer(f"IP Verification turned {'ON' if new_val == 'true' else 'OFF'}.")


@admin_router.callback_query(F.data == "admin:toggle_x_tasks")
async def cb_admin_toggle_x_tasks(callback: CallbackQuery, db: Database) -> None:
    current = (await db.get_setting("x_tasks_enabled", "true")).lower() == "true"
    new_val = "false" if current else "true"
    await db.set_setting("x_tasks_enabled", new_val)
    try:
        await publish_global_event("task_updated", {"action": "updated", "x_tasks_enabled": new_val == "true"})
    except Exception:
        pass
    if callback.message:
        await _render_settings(callback.message, db)
    await callback.answer(f"X (Twitter) Tasks turned {'ON' if new_val == 'true' else 'OFF'}.")


@admin_router.callback_query(F.data == "admin:toggle_tt_tasks")
async def cb_admin_toggle_tt_tasks(callback: CallbackQuery, db: Database) -> None:
    current = (await db.get_setting("tt_tasks_enabled", "true")).lower() == "true"
    new_val = "false" if current else "true"
    await db.set_setting("tt_tasks_enabled", new_val)
    try:
        await publish_global_event("task_updated", {"action": "updated", "tt_tasks_enabled": new_val == "true"})
    except Exception:
        pass
    if callback.message:
        await _render_settings(callback.message, db)
    await callback.answer(f"TikTok Tasks turned {'ON' if new_val == 'true' else 'OFF'}.")


@admin_router.callback_query(F.data.startswith("admin:setcond:"))
async def cb_admin_set_cond(callback: CallbackQuery, db: Database) -> None:
    cond = callback.data.split(":")[-1]
    if cond not in {"JOIN_ONLY", "TASK_ONLY", "BOTH"}:
        await callback.answer("Invalid condition.", show_alert=True)
        return
    await db.set_setting("ref_condition", cond)
    await invalidate_rewards_caches(db, broadcast=True)
    if callback.message:
        await _render_settings(callback.message, db)
    await callback.answer(f"Referral condition set to {cond}")


@admin_router.callback_query(F.data.startswith("admin:editset:"))
async def cb_admin_edit_setting(callback: CallbackQuery, state: FSMContext) -> None:
    key = callback.data.split(":")[-1]
    if key not in SETTING_META:
        await callback.answer("Unknown setting.", show_alert=True)
        return

    label, hint = SETTING_META[key]
    await state.set_state(AdminStates.edit_setting)
    await state.update_data(setting_key=key)
    if callback.message:
        await _safe_edit(
            callback.message,
            f"{e('settings')} <b>Edit {label}</b>\n\n<blockquote>{hint}</blockquote>",
            _cancel_kb("admin:settings"),
        )
    await callback.answer()


@admin_router.message(AdminStates.edit_setting)
async def msg_admin_edit_setting(
    message: Message, db: Database, state: FSMContext
) -> None:
    data = await state.get_data()
    key = data.get("setting_key", "")
    raw = (message.text or "").strip()

    if key in {"ref_reward", "min_withdraw"}:
        try:
            val = Decimal(raw)
            if val < 0:
                raise InvalidOperation
            stored = str(val)
        except InvalidOperation:
            await message.answer("Please enter a valid non-negative decimal.", reply_markup=_cancel_kb("admin:settings"))
            return
    elif key == "max_warnings_ban":
        if not raw.isdigit() or int(raw) < 1:
            await message.answer("Please enter an integer >= 1.", reply_markup=_cancel_kb("admin:settings"))
            return
        stored = str(int(raw))
    else:
        await state.clear()
        return

    await db.set_setting(key, stored)
    if key == "ref_reward":
        await invalidate_rewards_caches(db, broadcast=True)
    await state.clear()
    await message.answer(
        f"{e('success')} Updated <b>{key}</b> to <code>{escape(stored)}</code>.",
        reply_markup=InlineKeyboardMarkup(
            inline_keyboard=[
                [
                    btn("Back to Settings", callback_data="admin:settings", style="primary", emoji_key="settings"),
                    btn("Admin Panel", callback_data="menu:admin", style="danger", emoji_key="back"),
                ]
            ]
        ),
    )


# ------------------------------------------------------------------
# User Manager
# ------------------------------------------------------------------
async def _render_user_card(
    target_msg: Message, db: Database, user: dict[str, Any], edit: bool = True
) -> None:
    ref_stats = await db.get_referral_stats(user["user_id"])
    uname = f"@{user['username']}" if user.get("username") else "N/A"
    wallet = escape(user["wallet_bep20"]) if user.get("wallet_bep20") else "Not set"
    status = f"{e('banned')} BANNED" if user["is_banned"] else f"{e('live')} Active"

    ip_addr = user.get("ip_address") or ""
    if not user.get("ip_verified"):
        ip_status = f"{e('pending')} Unverified"
    elif user.get("ip_is_duplicate"):
        ip_status = f"{e('warning')} Duplicate IP"
    else:
        ip_status = f"{e('verified')} Unique"

    shared_count = (
        await db.count_other_users_with_ip(user["user_id"], ip_addr) if ip_addr else 0
    )
    qualified_refs = await get_qualified_referral_count(db, int(user["user_id"]))
    active_comm_pct = await get_user_active_commission_percent(
        db, int(user["user_id"]), qualified_ref_count=qualified_refs
    )
    adv_qual_str = "Yes" if user.get("adv_referral_qualified") else "No"
    comm_earned = Decimal(str(user.get("commission_earned") or 0))

    text = (
        f"{e('users')} <b>User Management</b>\n\n"
        f"<blockquote>"
        f"{e('user')} <b>ID:</b> <code>{user['user_id']}</code>\n"
        f"<b>Name:</b> {escape(user.get('full_name') or 'User')} ({escape(uname)})\n"
        f"<b>Status:</b> <b>{status}</b>\n"
        f"{e('usdt')} <b>Balance:</b> <code>${Decimal(user['balance']):.4f} USDT</code>\n"
        f"{e('trophy')} <b>Total Earned:</b> <code>${Decimal(user['total_earned']):.4f} USDT</code>\n"
        f"{e('refer')} <b>Referrals:</b> {ref_stats['total_referrals']} (Credited: {ref_stats['credited_referrals']})\n"
        f"{e('verified')} <b>Adv Qualified:</b> <b>{adv_qual_str}</b> | <b>Qualified Refs:</b> <b>{qualified_refs}</b>\n"
        f"{e('sparkles')} <b>Active Commission:</b> <code>{active_comm_pct:.2f}%</code>\n"
        f"{e('gift')} <b>Commission Earned:</b> <code>${comm_earned:.4f} USDT</code>\n"
        f"{e('tasks')} <b>Tasks Completed:</b> {user['tasks_completed_count']}\n"
        f"{e('warning')} <b>Warnings:</b> {user['warnings_count']}\n"
        f"{e('withdraw')} <b>BEP-20 Wallet:</b> <code>{wallet}</code>\n\n"
        f"{e('shield')} <b>IP Address:</b> <code>{escape(ip_addr) if ip_addr else 'N/A'}</code>\n"
        f"<b>IP Status:</b> <b>{ip_status}</b>\n"
        f"<b>Other Accounts on IP:</b> <b>{shared_count}</b>"
        f"</blockquote>"
    )
    uid = user["user_id"]
    markup = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                btn("Add / Deduct Balance", callback_data=f"admin:u:bal:{uid}", style="primary", emoji_key="usdt"),
                btn("Reset IP Check", callback_data=f"admin:u:resetip:{uid}", style="primary", emoji_key="shield"),
            ],
            [
                btn("Reset Warnings", callback_data=f"admin:u:resetw:{uid}", style="success", emoji_key="verified"),
                btn(
                    "Unban User" if user["is_banned"] else "Ban User",
                    callback_data=f"admin:u:ban:{uid}",
                    style="success" if user["is_banned"] else "danger",
                    emoji_key="banned",
                ),
            ],
            [
                btn("Search Another", callback_data="admin:users", style="primary", emoji_key="users"),
                btn("Back to Admin", callback_data="menu:admin", style="danger", emoji_key="back"),
            ],
        ]
    )
    if edit:
        await _safe_edit(target_msg, text, markup)
    else:
        await target_msg.answer(text, reply_markup=markup)


@admin_router.callback_query(F.data == "admin:users")
async def cb_admin_users(callback: CallbackQuery, state: FSMContext) -> None:
    await state.set_state(AdminStates.user_lookup)
    if callback.message:
        await _safe_edit(
            callback.message,
            f"{e('users')} <b>User Manager</b>\n\n"
            "<blockquote>Send the user's <b>Telegram User ID</b> or <b>@username</b> to inspect.</blockquote>",
            _cancel_kb("menu:admin"),
        )
    await callback.answer()


@admin_router.message(AdminStates.user_lookup)
async def msg_admin_user_lookup(
    message: Message, db: Database, state: FSMContext
) -> None:
    query = (message.text or "").strip()
    user = await db.find_user(query)
    if not user:
        await message.answer(
            f"{e('error')} No user found matching <code>{escape(query)}</code>. Try again:",
            reply_markup=_cancel_kb("menu:admin"),
        )
        return

    await state.clear()
    await _render_user_card(message, db, user, edit=False)


@admin_router.callback_query(F.data.startswith("admin:u:bal:"))
async def cb_admin_user_bal(callback: CallbackQuery, state: FSMContext) -> None:
    uid = int(callback.data.split(":")[-1])
    await state.set_state(AdminStates.user_balance_delta)
    await state.update_data(target_user_id=uid)
    if callback.message:
        await _safe_edit(
            callback.message,
            f"{e('usdt')} <b>Adjust Balance for User <code>{uid}</code></b>\n\n"
            "<blockquote>Send a positive or negative USDT amount (e.g. <code>+1.50</code> or <code>-0.50</code>).</blockquote>",
            _cancel_kb("menu:admin"),
        )
    await callback.answer()


@admin_router.message(AdminStates.user_balance_delta)
async def msg_admin_user_bal(
    message: Message, db: Database, state: FSMContext
) -> None:
    data = await state.get_data()
    uid = int(data["target_user_id"])
    try:
        delta = Decimal((message.text or "").strip())
    except InvalidOperation:
        await message.answer("Invalid number. Send e.g. <code>+1.00</code> or <code>-0.25</code>.", reply_markup=_cancel_kb("menu:admin"))
        return

    await db.adjust_user_balance(uid, delta)
    await state.clear()
    user = await db.get_user(uid)
    if user:
        await _render_user_card(message, db, user, edit=False)


@admin_router.callback_query(F.data.startswith("admin:u:resetw:"))
async def cb_admin_user_resetw(callback: CallbackQuery, db: Database) -> None:
    uid = int(callback.data.split(":")[-1])
    await db.reset_user_warnings(uid)
    user = await db.get_user(uid)
    if user and callback.message:
        await _render_user_card(callback.message, db, user, edit=True)
    await callback.answer("Warnings reset to 0.")


@admin_router.callback_query(F.data.startswith("admin:u:ban:"))
async def cb_admin_user_ban(callback: CallbackQuery, db: Database) -> None:
    uid = int(callback.data.split(":")[-1])
    new_banned = await db.toggle_user_ban(uid)
    user = await db.get_user(uid)
    if user and callback.message:
        await _render_user_card(callback.message, db, user, edit=True)
    await callback.answer("User banned." if new_banned else "User unbanned.")


@admin_router.callback_query(F.data.startswith("admin:u:resetip:"))
async def cb_admin_user_resetip(callback: CallbackQuery, db: Database) -> None:
    uid = int(callback.data.split(":")[-1])
    await db.reset_user_ip_verification(uid)
    user = await db.get_user(uid)
    if user and callback.message:
        await _render_user_card(callback.message, db, user, edit=True)
    await callback.answer("IP verification reset.")


# ------------------------------------------------------------------
# Phase BC-1: Premium Emoji & Styled Multi-Button Broadcast Studio
# ------------------------------------------------------------------
async def _build_broadcast_studio_home(db: Database) -> tuple[str, InlineKeyboardMarkup]:
    counts = await db.get_broadcast_audience_counts()
    text = (
        f"{e('megaphone')} <b>Broadcast Studio (Premium Emoji &amp; Multi-Button)</b>\n\n"
        f"<blockquote>"
        f"Step 1 of 4 — Choose your target audience segment below.\n"
        f"• Preserves 100% of Telegram Premium Custom Emojis in body &amp; button icons.\n"
        f"• Supports multi-row colored buttons (Blue / Green / Red), command triggers, Mini App &amp; copy buttons, auto-pin, scheduling &amp; templates."
        f"</blockquote>"
    )
    markup = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                btn(f"All Users ({counts['all']})", callback_data="admin:bc:aud:all", style="primary", emoji_key="users"),
                btn(f"Organic Only ({counts['organic_only']})", callback_data="admin:bc:aud:organic_only", style="success", emoji_key="shield"),
            ],
            [
                btn(f"Active 7 Days ({counts['active_7d']})", callback_data="admin:bc:aud:active_7d", style="primary", emoji_key="fire"),
                btn(f"Active 30 Days ({counts['active_30d']})", callback_data="admin:bc:aud:active_30d", style="primary", emoji_key="clock"),
            ],
            [
                btn(f"Unclaimed Streak ({counts['unclaimed_streak']})", callback_data="admin:bc:aud:unclaimed_streak", style="primary", emoji_key="sparkles"),
                btn(f"Zero Tasks ({counts['zero_tasks']})", callback_data="admin:bc:aud:zero_tasks", style="primary", emoji_key="tasks"),
            ],
            [
                btn(f"X / TikTok ({counts['social_connected']})", callback_data="admin:bc:aud:social_connected", style="primary", emoji_key="link"),
                btn(f"Saved Templates ({counts['templates']})", callback_data="admin:bc:templates", style="success", emoji_key="template"),
            ],
            [
                btn("Active / Recent Campaigns", callback_data="admin:bc:history", style="primary", emoji_key="chart"),
                btn("Back to Admin", callback_data="menu:admin", style="danger", emoji_key="back"),
            ],
        ]
    )
    return text, markup


def _build_broadcast_controls_card(
    draft: dict[str, Any],
    target_count: int,
    extra_note: str = "",
) -> tuple[str, InlineKeyboardMarkup]:
    aud = str(draft.get("audience_filter") or "all")
    aud_label = AUDIENCE_LABELS.get(aud, "All Users")
    pin_on = bool(draft.get("pin_message", False))
    media_type = str(draft.get("media_type") or "text").upper()
    btn_rows = draft.get("buttons_json") or []
    btn_count = sum(len(r) for r in btn_rows if isinstance(r, list))
    note_block = f"\n\n{extra_note}" if extra_note else ""

    text = (
        f"{e('megaphone')} <b>Step 4 of 4 — Live Preview &amp; Launch Controls</b>\n\n"
        f"<blockquote>"
        f"{e('users')} <b>Audience:</b> <b>{escape(aud_label)}</b> (<code>{target_count}</code> users)\n"
        f"{e('tasks')} <b>Type:</b> <code>{media_type}</code> | <b>Buttons:</b> <b>{btn_count}</b> ({len(btn_rows)} rows)\n"
        f"{e('pin')} <b>Pin in User Chat:</b> <b>{'ON' if pin_on else 'OFF'}</b>"
        f"</blockquote>{note_block}"
    )
    markup = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                btn(
                    f"Pin in User Chat: {'ON' if pin_on else 'OFF'}",
                    callback_data="admin:bc:toggle_pin",
                    style="success" if pin_on else "primary",
                    emoji_key="pin",
                ),
                btn("Save as Template", callback_data="admin:bc:save_tpl", style="primary", emoji_key="template"),
            ],
            [
                btn(
                    f"Send Now to {target_count} Users",
                    callback_data="admin:bc:send_now",
                    style="success",
                    emoji_key="rocket",
                ),
            ],
            [
                btn("Schedule Send", callback_data="admin:bc:schedule", style="primary", emoji_key="schedule"),
                btn("Edit Buttons", callback_data="admin:bc:edit_buttons", style="primary", emoji_key="settings"),
            ],
            [
                btn("Cancel", callback_data="admin:broadcast", style="danger", emoji_key="back"),
            ],
        ]
    )
    return text, markup


async def _send_broadcast_live_preview(
    bot: Bot,
    chat_id: int,
    db: Database,
    draft: dict[str, Any],
    extra_note: str = "",
) -> None:
    buttons_json = draft.get("buttons_json") or []
    primary_kb = build_broadcast_keyboard(buttons_json, include_custom_emojis=True)
    fallback_kb = build_broadcast_keyboard(buttons_json, include_custom_emojis=False)
    try:
        await send_broadcast_message_to_chat(
            bot,
            chat_id,
            draft,
            reply_markup=primary_kb,
            fallback_markup=fallback_kb,
        )
    except Exception as exc:
        extra_note = f"{e('warning')} <b>Preview warning:</b> <code>{escape(str(exc)[:180])}</code>"

    target_count = await db.count_broadcast_audience(str(draft.get("audience_filter") or "all"))
    ctrl_text, ctrl_kb = _build_broadcast_controls_card(draft, target_count, extra_note=extra_note)
    await bot.send_message(
        chat_id=chat_id,
        text=ctrl_text,
        reply_markup=ctrl_kb,
        disable_web_page_preview=True,
    )


def _broadcast_buttons_prompt_text() -> str:
    return (
        f"{e('settings')} <b>Step 3 of 4 — Multi-Button Builder (Optional)</b>\n\n"
        f"<blockquote>"
        f"Send button rows using <code>[ Label | Action | Color ]</code>.\n"
        f"Each new line creates a new row; put multiple <code>[ ... ]</code> on one line for side-by-side buttons!\n\n"
        f"<b>Copy-Paste Examples:</b>\n"
        f"<code>[🔥 Restart Bot | /start | primary]</code>\n"
        f"<code>[🎯 Earn Tasks | webapp:/app | success] [📢 Channel | https://t.me/TaskMineOfficial | primary]</code>\n"
        f"<code>[📋 Copy Code | copy:TASKMINE2026 | success] [❌ Close | /cancel | danger]</code>\n\n"
        f"<b>Colors:</b> <code>primary</code> (Blue), <code>success</code> (Green), <code>danger</code> (Red)\n"
        f"<b>Actions:</b> <code>/command</code>, <code>https://...</code>, <code>webapp:/app</code>, <code>copy:TEXT</code>\n"
        f"<i>Tip: Put Telegram Premium Custom Emojis right inside the button name — they become real button icons automatically!</i>"
        f"</blockquote>"
    )


@admin_router.callback_query(StateFilter("*"), F.data == "admin:broadcast")
async def cb_admin_broadcast(
    callback: CallbackQuery, db: Database, state: FSMContext
) -> None:
    await state.clear()
    if callback.message:
        text, kb = await _build_broadcast_studio_home(db)
        await _safe_edit(callback.message, text, kb)
    await callback.answer()


@admin_router.callback_query(F.data.startswith("admin:bc:aud:"))
async def cb_admin_bc_select_audience(
    callback: CallbackQuery, db: Database, state: FSMContext
) -> None:
    aud = (callback.data or "").split(":")[-1].strip().lower()
    if aud not in AUDIENCE_LABELS:
        aud = "all"
    count = await db.count_broadcast_audience(aud)
    await state.set_state(AdminStates.broadcast_content)
    await state.update_data(
        bc_draft={
            "audience_filter": aud,
            "pin_message": False,
            "buttons_json": [],
        }
    )
    if callback.message:
        await _safe_edit(
            callback.message,
            f"{e('megaphone')} <b>Step 2 of 4 — Compose Message</b>\n\n"
            f"<blockquote>"
            f"{e('users')} <b>Selected Audience:</b> <b>{escape(AUDIENCE_LABELS[aud])}</b> (<code>{count}</code> users)\n\n"
            f"Send your broadcast message now (<b>Text, Photo, Video, GIF, or Document</b>).\n"
            f"Any <b>Telegram Premium Custom Emojis</b>, bold/italic/quotes, and links you include will be preserved 100% identically!"
            f"</blockquote>",
            InlineKeyboardMarkup(
                inline_keyboard=[[btn("Back to Segments", callback_data="admin:broadcast", style="danger", emoji_key="back")]]
            ),
        )
    await callback.answer()


@admin_router.message(AdminStates.broadcast_content)
async def msg_admin_broadcast_compose(
    message: Message, state: FSMContext
) -> None:
    payload = extract_rich_message_payload(message)
    if payload["media_type"] == "text" and not payload["raw_text"].strip():
        await message.answer(
            f"{e('warning')} Please send text, photo, video, GIF, or document.",
            reply_markup=InlineKeyboardMarkup(
                inline_keyboard=[[btn("Cancel", callback_data="admin:broadcast", style="danger", emoji_key="back")]]
            ),
        )
        return

    data = await state.get_data()
    draft = dict(data.get("bc_draft") or {"audience_filter": "all", "pin_message": False})
    draft.update(payload)
    await state.update_data(bc_draft=draft)
    await state.set_state(AdminStates.broadcast_buttons)

    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [btn("Skip Buttons ->", callback_data="admin:bc:skip_buttons", style="primary", emoji_key="next")],
            [btn("Cancel", callback_data="admin:broadcast", style="danger", emoji_key="back")],
        ]
    )
    await message.answer(
        _broadcast_buttons_prompt_text(),
        reply_markup=kb,
        disable_web_page_preview=True,
    )


@admin_router.callback_query(F.data == "admin:bc:edit_buttons")
async def cb_admin_bc_edit_buttons(callback: CallbackQuery, state: FSMContext) -> None:
    data = await state.get_data()
    if not data.get("bc_draft"):
        await callback.answer("Draft expired. Start a new broadcast.", show_alert=True)
        return
    await state.set_state(AdminStates.broadcast_buttons)
    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [btn("Keep / Skip Buttons ->", callback_data="admin:bc:skip_buttons", style="primary", emoji_key="next")],
            [btn("Clear All Buttons", callback_data="admin:bc:clear_buttons", style="danger", emoji_key="error")],
        ]
    )
    if callback.message:
        await _safe_edit(callback.message, _broadcast_buttons_prompt_text(), kb)
    await callback.answer()


@admin_router.callback_query(F.data == "admin:bc:clear_buttons")
async def cb_admin_bc_clear_buttons(
    callback: CallbackQuery, bot: Bot, db: Database, state: FSMContext
) -> None:
    data = await state.get_data()
    draft = dict(data.get("bc_draft") or {})
    if not draft:
        await callback.answer("Draft expired.", show_alert=True)
        return
    draft["buttons_json"] = []
    await state.update_data(bc_draft=draft)
    await state.set_state(None)
    await callback.answer("Buttons cleared.")
    if callback.from_user:
        await _send_broadcast_live_preview(bot, callback.from_user.id, db, draft)


@admin_router.callback_query(F.data == "admin:bc:skip_buttons")
async def cb_admin_bc_skip_buttons(
    callback: CallbackQuery, bot: Bot, db: Database, state: FSMContext
) -> None:
    data = await state.get_data()
    draft = dict(data.get("bc_draft") or {})
    if not draft:
        await callback.answer("Draft expired. Please start again.", show_alert=True)
        return
    await state.set_state(None)
    await callback.answer("Generating live preview...")
    if callback.from_user:
        await _send_broadcast_live_preview(bot, callback.from_user.id, db, draft)


@admin_router.message(AdminStates.broadcast_buttons)
async def msg_admin_broadcast_buttons(
    message: Message, bot: Bot, db: Database, state: FSMContext
) -> None:
    data = await state.get_data()
    draft = dict(data.get("bc_draft") or {})
    if not draft:
        await state.clear()
        await message.answer("Broadcast draft expired. Open Broadcast Studio again.")
        return

    rows, warnings = parse_broadcast_buttons(message)
    if not rows:
        warn_txt = "\n".join(warnings[:4]) if warnings else "No valid [ Label | Action | Color ] blocks found."
        await message.answer(
            f"{e('warning')} <b>Could not parse buttons:</b>\n"
            f"<blockquote><code>{escape(warn_txt)}</code></blockquote>\n"
            f"Try again or tap <b>Skip Buttons</b>.",
            reply_markup=InlineKeyboardMarkup(
                inline_keyboard=[
                    [btn("Skip Buttons ->", callback_data="admin:bc:skip_buttons", style="primary", emoji_key="next")],
                    [btn("Cancel", callback_data="admin:broadcast", style="danger", emoji_key="back")],
                ]
            ),
        )
        return

    draft["buttons_json"] = rows
    await state.update_data(bc_draft=draft)
    await state.set_state(None)
    extra_note = ""
    if warnings:
        extra_note = f"{e('warning')} <i>Skipped lines:</i> <code>{escape('; '.join(warnings[:3]))}</code>"
    if message.from_user:
        await _send_broadcast_live_preview(bot, message.from_user.id, db, draft, extra_note=extra_note)


@admin_router.callback_query(F.data == "admin:bc:toggle_pin")
async def cb_admin_bc_toggle_pin(
    callback: CallbackQuery, db: Database, state: FSMContext
) -> None:
    data = await state.get_data()
    draft = dict(data.get("bc_draft") or {})
    if not draft:
        await callback.answer("Draft expired.", show_alert=True)
        return
    draft["pin_message"] = not bool(draft.get("pin_message", False))
    await state.update_data(bc_draft=draft)
    target_count = await db.count_broadcast_audience(str(draft.get("audience_filter") or "all"))
    ctrl_text, ctrl_kb = _build_broadcast_controls_card(draft, target_count)
    if callback.message:
        await _safe_edit(callback.message, ctrl_text, ctrl_kb)
    await callback.answer(f"Pin in User Chat: {'ON' if draft['pin_message'] else 'OFF'}")


@admin_router.callback_query(F.data == "admin:bc:save_tpl")
async def cb_admin_bc_save_tpl_start(callback: CallbackQuery, state: FSMContext) -> None:
    data = await state.get_data()
    if not data.get("bc_draft"):
        await callback.answer("Draft expired.", show_alert=True)
        return
    await state.set_state(AdminStates.broadcast_template_title)
    if callback.message:
        await _safe_edit(
            callback.message,
            f"{e('pending')} <b>Save Broadcast Template</b>\n\n"
            f"<blockquote>Send a short title for this template (e.g. <code>Weekend Streak Promo</code>):</blockquote>",
            InlineKeyboardMarkup(
                inline_keyboard=[[btn("Cancel", callback_data="admin:bc:skip_buttons", style="danger", emoji_key="back")]]
            ),
        )
    await callback.answer()


@admin_router.message(AdminStates.broadcast_template_title)
async def msg_admin_bc_save_tpl_done(
    message: Message, bot: Bot, db: Database, state: FSMContext
) -> None:
    title = (message.text or "").strip()[:80]
    if not title:
        await message.answer("Please send a non-empty template title.")
        return
    data = await state.get_data()
    draft = dict(data.get("bc_draft") or {})
    if not draft:
        await state.clear()
        await message.answer("Draft expired.")
        return

    await db.create_broadcast_campaign(
        title=title,
        media_type=draft.get("media_type", "text"),
        media_file_id=draft.get("media_file_id"),
        html_content=draft.get("html_content", ""),
        raw_text=draft.get("raw_text", ""),
        entities_json=draft.get("entities_json") or [],
        buttons_json=draft.get("buttons_json") or [],
        audience_filter=draft.get("audience_filter", "all"),
        pin_message=bool(draft.get("pin_message", False)),
        is_template=True,
        status="draft",
        created_by=message.from_user.id if message.from_user else None,
    )
    await state.set_state(None)
    if message.from_user:
        await _send_broadcast_live_preview(
            bot,
            message.from_user.id,
            db,
            draft,
            extra_note=f"{e('success')} Saved as template <b>{escape(title)}</b>!",
        )


@admin_router.callback_query(F.data == "admin:bc:send_now")
async def cb_admin_bc_send_now(
    callback: CallbackQuery, bot: Bot, db: Database, state: FSMContext
) -> None:
    data = await state.get_data()
    draft = dict(data.get("bc_draft") or {})
    if not draft or (draft.get("media_type", "text") == "text" and not draft.get("html_content")):
        await callback.answer("Nothing to broadcast. Draft expired.", show_alert=True)
        return

    aud = str(draft.get("audience_filter") or "all")
    total_targets = await db.count_broadcast_audience(aud)
    if total_targets <= 0:
        await callback.answer("No users match this audience segment.", show_alert=True)
        return

    campaign = await db.create_broadcast_campaign(
        title=draft.get("title") or f"Broadcast ({AUDIENCE_LABELS.get(aud, aud)})",
        media_type=draft.get("media_type", "text"),
        media_file_id=draft.get("media_file_id"),
        html_content=draft.get("html_content", ""),
        raw_text=draft.get("raw_text", ""),
        entities_json=draft.get("entities_json") or [],
        buttons_json=draft.get("buttons_json") or [],
        audience_filter=aud,
        pin_message=bool(draft.get("pin_message", False)),
        is_template=False,
        status="running",
        total_targets=total_targets,
        created_by=callback.from_user.id if callback.from_user else None,
    )
    await state.clear()
    await callback.answer(f"Broadcast #{campaign['id']} launched!")

    mon_text, mon_kb = build_campaign_monitor_view(campaign)
    monitor_chat_id = callback.message.chat.id if callback.message else None
    monitor_msg_id = callback.message.message_id if callback.message else None
    if callback.message:
        await _safe_edit(callback.message, mon_text, mon_kb)

    launch_broadcast_campaign(
        bot,
        db,
        int(campaign["id"]),
        monitor_chat_id=monitor_chat_id,
        monitor_message_id=monitor_msg_id,
    )


@admin_router.callback_query(F.data == "admin:bc:schedule")
async def cb_admin_bc_schedule_start(callback: CallbackQuery, state: FSMContext) -> None:
    data = await state.get_data()
    if not data.get("bc_draft"):
        await callback.answer("Draft expired.", show_alert=True)
        return
    await state.set_state(AdminStates.broadcast_schedule)
    now_utc = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M")
    if callback.message:
        await _safe_edit(
            callback.message,
            f"{e('clock')} <b>Schedule Broadcast</b>\n\n"
            f"<blockquote>"
            f"Current Server Time (UTC): <code>{now_utc}</code>\n\n"
            f"Send when to launch this broadcast:\n"
            f"• Relative: <code>+30m</code>, <code>+2h</code>, <code>+1d</code>\n"
            f"• Exact UTC: <code>YYYY-MM-DD HH:MM</code>"
            f"</blockquote>",
            InlineKeyboardMarkup(
                inline_keyboard=[[btn("Cancel", callback_data="admin:bc:skip_buttons", style="danger", emoji_key="back")]]
            ),
        )
    await callback.answer()


@admin_router.message(AdminStates.broadcast_schedule)
async def msg_admin_bc_schedule_done(
    message: Message, db: Database, state: FSMContext
) -> None:
    dt = parse_schedule_input(message.text or "")
    if not dt:
        await message.answer(
            f"{e('warning')} Invalid future time. Send <code>+30m</code>, <code>+2h</code>, or <code>YYYY-MM-DD HH:MM</code> (UTC).",
            reply_markup=InlineKeyboardMarkup(
                inline_keyboard=[[btn("Cancel", callback_data="admin:bc:skip_buttons", style="danger", emoji_key="back")]]
            ),
        )
        return

    data = await state.get_data()
    draft = dict(data.get("bc_draft") or {})
    if not draft:
        await state.clear()
        await message.answer("Draft expired.")
        return

    aud = str(draft.get("audience_filter") or "all")
    total_targets = await db.count_broadcast_audience(aud)
    campaign = await db.create_broadcast_campaign(
        title=draft.get("title") or f"Scheduled ({AUDIENCE_LABELS.get(aud, aud)})",
        media_type=draft.get("media_type", "text"),
        media_file_id=draft.get("media_file_id"),
        html_content=draft.get("html_content", ""),
        raw_text=draft.get("raw_text", ""),
        entities_json=draft.get("entities_json") or [],
        buttons_json=draft.get("buttons_json") or [],
        audience_filter=aud,
        pin_message=bool(draft.get("pin_message", False)),
        is_template=False,
        status="scheduled",
        scheduled_at=dt,
        total_targets=total_targets,
        created_by=message.from_user.id if message.from_user else None,
    )
    await state.clear()
    mon_text, mon_kb = build_campaign_monitor_view(campaign)
    await message.answer(mon_text, reply_markup=mon_kb, disable_web_page_preview=True)


# ------------------------------------------------------------------
# Saved Templates & Campaign History / Live Controls
# ------------------------------------------------------------------
@admin_router.callback_query(F.data == "admin:bc:templates")
async def cb_admin_bc_templates(callback: CallbackQuery, db: Database) -> None:
    templates = await db.list_broadcast_templates(limit=20)
    rows = []
    if not templates:
        body = "No saved templates yet. Create a broadcast and tap <b>Save as Template</b>."
    else:
        lines = []
        for tpl in templates:
            tid = int(tpl["id"])
            title = (tpl.get("title") or f"Template #{tid}")[:32]
            aud_lbl = AUDIENCE_LABELS.get(str(tpl.get("audience_filter") or "all"), "All")
            lines.append(f"• <b>#{tid}</b> {escape(title)} (<i>{escape(aud_lbl)}</i>)")
            rows.append(
                [
                    btn(f"Load: {title[:22]}", callback_data=f"admin:bc:tpl:load:{tid}", style="success", emoji_key="rocket"),
                    btn("Del", callback_data=f"admin:bc:tpl:del:{tid}", style="danger", emoji_key="error"),
                ]
            )
        body = "\n".join(lines)

    rows.append([btn("Back to Broadcast Studio", callback_data="admin:broadcast", style="primary", emoji_key="back")])
    if callback.message:
        await _safe_edit(
            callback.message,
            f"{e('pending')} <b>Saved Broadcast Templates ({len(templates)})</b>\n\n<blockquote>{body}</blockquote>",
            InlineKeyboardMarkup(inline_keyboard=rows),
        )
    await callback.answer()


@admin_router.callback_query(F.data.startswith("admin:bc:tpl:load:"))
async def cb_admin_bc_tpl_load(
    callback: CallbackQuery, bot: Bot, db: Database, state: FSMContext
) -> None:
    raw_id = (callback.data or "").split(":")[-1]
    if not raw_id.isdigit():
        await callback.answer("Invalid template.", show_alert=True)
        return
    tpl = await db.get_broadcast_campaign(int(raw_id))
    if not tpl:
        await callback.answer("Template not found.", show_alert=True)
        return
    draft = {
        "title": tpl.get("title"),
        "media_type": tpl.get("media_type", "text"),
        "media_file_id": tpl.get("media_file_id"),
        "html_content": tpl.get("html_content", ""),
        "raw_text": tpl.get("raw_text", ""),
        "entities_json": tpl.get("entities_json") or [],
        "buttons_json": tpl.get("buttons_json") or [],
        "audience_filter": tpl.get("audience_filter", "all"),
        "pin_message": bool(tpl.get("pin_message", False)),
    }
    await state.set_state(None)
    await state.update_data(bc_draft=draft)
    await callback.answer("Template loaded!")
    if callback.from_user:
        await _send_broadcast_live_preview(
            bot,
            callback.from_user.id,
            db,
            draft,
            extra_note=f"{e('success')} Loaded template: <b>{escape(str(tpl.get('title') or ''))}</b>",
        )


@admin_router.callback_query(F.data.startswith("admin:bc:tpl:del:"))
async def cb_admin_bc_tpl_del(callback: CallbackQuery, db: Database) -> None:
    raw_id = (callback.data or "").split(":")[-1]
    if raw_id.isdigit():
        await db.delete_broadcast_template(int(raw_id))
    await callback.answer("Template removed.")
    await cb_admin_bc_templates(callback, db)


@admin_router.callback_query(F.data == "admin:bc:history")
async def cb_admin_bc_history(callback: CallbackQuery, db: Database) -> None:
    campaigns = await db.list_recent_broadcast_campaigns(limit=10)
    rows = []
    if not campaigns:
        body = "No broadcast campaigns sent yet."
    else:
        lines = []
        for c in campaigns:
            cid = int(c["id"])
            st = str(c.get("status") or "draft").upper()
            sent = int(c.get("sent_count") or 0)
            tot = int(c.get("total_targets") or 0)
            lines.append(f"• <b>#{cid}</b> [{st}] — <code>{sent}/{tot}</code> sent")
            rows.append(
                [
                    btn(
                        f"#{cid} ({st}) {sent}/{tot}",
                        callback_data=f"admin:bc:monitor:{cid}",
                        style="success" if st == "RUNNING" else "primary",
                        emoji_key="megaphone",
                    )
                ]
            )
        body = "\n".join(lines)

    rows.append([btn("Back to Broadcast Studio", callback_data="admin:broadcast", style="danger", emoji_key="back")])
    if callback.message:
        await _safe_edit(
            callback.message,
            f"{e('chart')} <b>Recent &amp; Active Campaigns</b>\n\n<blockquote>{body}</blockquote>",
            InlineKeyboardMarkup(inline_keyboard=rows),
        )
    await callback.answer()


@admin_router.callback_query(F.data.startswith("admin:bc:monitor:"))
async def cb_admin_bc_monitor(callback: CallbackQuery, db: Database) -> None:
    raw_id = (callback.data or "").split(":")[-1]
    if not raw_id.isdigit():
        await callback.answer("Invalid campaign.", show_alert=True)
        return
    camp = await db.get_broadcast_campaign(int(raw_id))
    if not camp:
        await callback.answer("Campaign not found.", show_alert=True)
        return
    if callback.message:
        text, kb = build_campaign_monitor_view(camp)
        await _safe_edit(callback.message, text, kb)
    await callback.answer()


@admin_router.callback_query(F.data.startswith("admin:bc:pause:"))
async def cb_admin_bc_pause(callback: CallbackQuery, db: Database) -> None:
    raw_id = (callback.data or "").split(":")[-1]
    if not raw_id.isdigit():
        await callback.answer("Invalid campaign.", show_alert=True)
        return
    camp = await db.set_broadcast_status(int(raw_id), "paused")
    if camp and callback.message:
        text, kb = build_campaign_monitor_view(camp)
        await _safe_edit(callback.message, text, kb)
    await callback.answer("Campaign paused.")


@admin_router.callback_query(F.data.startswith("admin:bc:resume:"))
async def cb_admin_bc_resume(callback: CallbackQuery, bot: Bot, db: Database) -> None:
    raw_id = (callback.data or "").split(":")[-1]
    if not raw_id.isdigit():
        await callback.answer("Invalid campaign.", show_alert=True)
        return
    cid = int(raw_id)
    camp = await db.set_broadcast_status(cid, "running")
    if not camp:
        await callback.answer("Campaign not found.", show_alert=True)
        return
    if callback.message:
        text, kb = build_campaign_monitor_view(camp)
        await _safe_edit(callback.message, text, kb)
    launch_broadcast_campaign(
        bot,
        db,
        cid,
        monitor_chat_id=callback.message.chat.id if callback.message else None,
        monitor_message_id=callback.message.message_id if callback.message else None,
    )
    await callback.answer(f"Campaign #{cid} resumed!")


@admin_router.callback_query(F.data.startswith("admin:bc:stop:"))
async def cb_admin_bc_stop(callback: CallbackQuery, db: Database) -> None:
    raw_id = (callback.data or "").split(":")[-1]
    if not raw_id.isdigit():
        await callback.answer("Invalid campaign.", show_alert=True)
        return
    camp = await db.set_broadcast_status(int(raw_id), "cancelled", completed=True)
    if camp and callback.message:
        text, kb = build_campaign_monitor_view(camp)
        await _safe_edit(callback.message, text, kb)
    await callback.answer("Campaign stopped.")


# ==================================================================
# Phase R-2: Referral & Rewards Hub, Commission, Tiers & Quests CRUD
# ==================================================================
PLATFORM_LABELS: dict[str, str] = {
    "any": "Any Task",
    "twitter": "X (Twitter)",
    "telegram": "Telegram",
    "tiktok": "TikTok",
}

COMMISSION_MODE_LABELS: dict[str, str] = {
    "OFF": "Commission disabled",
    "IMMEDIATE": "Earn % immediately on every non-duplicate referral's tasks",
    "QUALIFIED_REFERRAL": "Earn % once the referred friend passes qualification rules",
    "TIER_ONLY": "Earn % only after referrer unlocks a Referral Tier with commission %",
}


async def _render_rr_hub(
    target_msg: Message, db: Database, edit: bool = True
) -> None:
    s = await db.get_all_settings()
    tiers = await list_referral_tiers(db)
    quests = await list_reward_quests(db)

    simple_on = s.get("simple_ref_enabled", "true").lower() == "true"
    adv_on = s.get("adv_ref_enabled", "true").lower() == "true"
    ref_reward = Decimal(s.get("ref_reward", "0.05"))
    ref_cond = s.get("ref_condition", "BOTH").upper()

    req_fj = s.get("adv_ref_require_force_join", "true").lower() == "true"
    req_x = s.get("adv_ref_require_x_connect", "true").lower() == "true"
    req_tt = s.get("adv_ref_require_tt_connect", "false").lower() == "true"
    min_tasks = int(s.get("adv_ref_min_tasks", "1") or 0)
    plat = (s.get("adv_ref_task_platform", "twitter") or "any").lower()
    plat_label = PLATFORM_LABELS.get(plat, "Any Task")

    comm_mode = (s.get("commission_mode", "QUALIFIED_REFERRAL") or "OFF").upper()
    comm_base = Decimal(s.get("commission_base_percent", "5"))

    active_tiers = sum(1 for t in tiers if t.get("is_active"))
    active_quests = sum(1 for q in quests if q.get("is_active"))

    adv_parts: list[str] = []
    if req_fj:
        adv_parts.append("Force-Join")
    if req_x:
        adv_parts.append("X Connect")
    if req_tt:
        adv_parts.append("TikTok Connect")
    if min_tasks > 0:
        adv_parts.append(f"{min_tasks}+ {plat_label}")
    adv_summary = ", ".join(adv_parts) if adv_parts else "No rules"

    text = (
        f"{e('gift')} <b>Referral &amp; Rewards Hub</b>\n\n"
        f"<blockquote>"
        f"{e('refer')} <b>Simple Referral:</b> <b>{'ON' if simple_on else 'OFF'}</b> "
        f"(<code>${ref_reward:.4f}</code> | <code>{ref_cond}</code>)\n"
        f"{e('trophy')} <b>Advanced Referral:</b> <b>{'ON' if adv_on else 'OFF'}</b> "
        f"({escape(adv_summary)})\n"
        f"{e('sparkles')} <b>Lifetime Commission:</b> <code>{comm_mode}</code> "
        f"(Base <code>{comm_base:.2f}%</code>)\n"
        f"{e('chart')} <b>Active Tiers:</b> <b>{active_tiers}</b>/{len(tiers)} | "
        f"<b>Active Quests:</b> <b>{active_quests}</b>/{len(quests)}"
        f"</blockquote>\n\n"
        f"Select a section to configure:"
    )

    markup = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                btn(
                    f"Simple Ref: {'ON' if simple_on else 'OFF'}",
                    callback_data="admin:rr:toggle:simple",
                    style="success" if simple_on else "danger",
                    emoji_key="refer",
                ),
                btn(
                    f"Adv Ref: {'ON' if adv_on else 'OFF'}",
                    callback_data="admin:rr:toggle:adv",
                    style="success" if adv_on else "danger",
                    emoji_key="trophy",
                ),
            ],
            [
                btn("Simple Ref Rules", callback_data="admin:rr:simple", style="primary", emoji_key="settings"),
                btn("Adv Qualification Rules", callback_data="admin:rr:adv", style="primary", emoji_key="verified"),
            ],
            [
                btn("Lifetime Commission Settings", callback_data="admin:rr:comm", style="primary", emoji_key="sparkles"),
            ],
            [
                btn("Manage Ref Tiers", callback_data="admin:rr:tiers", style="success", emoji_key="trophy"),
                btn("Manage Quests", callback_data="admin:rr:quests", style="success", emoji_key="tasks"),
            ],
            [btn("Back to Admin", callback_data="menu:admin", style="danger", emoji_key="back")],
        ]
    )
    if edit:
        await _safe_edit(target_msg, text, markup)
    else:
        await target_msg.answer(text, reply_markup=markup, disable_web_page_preview=True)


@admin_router.callback_query(StateFilter("*"), F.data == "admin:rr")
async def cb_admin_rr_hub(
    callback: CallbackQuery, db: Database, state: FSMContext
) -> None:
    await state.clear()
    if callback.message:
        await _render_rr_hub(callback.message, db, edit=True)
    await callback.answer()


@admin_router.callback_query(F.data.in_({"admin:rr:toggle:simple", "admin:rr:toggle:adv"}))
async def cb_admin_rr_quick_toggle(callback: CallbackQuery, db: Database) -> None:
    key = "simple_ref_enabled" if callback.data.endswith(":simple") else "adv_ref_enabled"
    cur = (await db.get_setting(key, "true")).lower() == "true"
    new_val = "false" if cur else "true"
    await db.set_setting(key, new_val)
    await invalidate_rewards_caches(db, broadcast=True)
    if callback.message:
        await _render_rr_hub(callback.message, db, edit=True)
    label = "Simple Referral" if key == "simple_ref_enabled" else "Advanced Referral"
    await callback.answer(f"{label} turned {'ON' if new_val == 'true' else 'OFF'}.")


# ------------------------------------------------------------------
# 2. Simple Referral Rules Submenu
# ------------------------------------------------------------------
async def _render_simple_ref_menu(
    target_msg: Message, db: Database, edit: bool = True
) -> None:
    s = await db.get_all_settings()
    enabled = s.get("simple_ref_enabled", "true").lower() == "true"
    cond = s.get("ref_condition", "BOTH").upper()
    reward = Decimal(s.get("ref_reward", "0.05"))

    text = (
        f"{e('refer')} <b>Simple Referral Rules</b>\n\n"
        f"<blockquote>"
        f"<b>Status:</b> <b>{'ON' if enabled else 'OFF'}</b>\n"
        f"{e('usdt')} <b>Per-Referral Reward:</b> <code>${reward:.4f} USDT</code>\n"
        f"{e('verified')} <b>Condition:</b> <code>{cond}</code>\n"
        f"<i>JOIN_ONLY: Force-Join | TASK_ONLY: 1+ Task | BOTH: Force-Join + 1+ Task</i>"
        f"</blockquote>"
    )
    markup = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                btn(
                    f"Simple Referral Mode: {'ON' if enabled else 'OFF'}",
                    callback_data="admin:rr:simple:toggle",
                    style="success" if enabled else "danger",
                    emoji_key="refer",
                ),
            ],
            [
                btn(
                    "JOIN_ONLY",
                    callback_data="admin:rr:simple:cond:JOIN_ONLY",
                    style="success" if cond == "JOIN_ONLY" else "primary",
                ),
                btn(
                    "TASK_ONLY",
                    callback_data="admin:rr:simple:cond:TASK_ONLY",
                    style="success" if cond == "TASK_ONLY" else "primary",
                ),
                btn(
                    "BOTH",
                    callback_data="admin:rr:simple:cond:BOTH",
                    style="success" if cond == "BOTH" else "primary",
                ),
            ],
            [
                btn("Edit Reward (USDT)", callback_data="admin:rr:simple:reward", style="primary", emoji_key="usdt"),
            ],
            [btn("Back to Referral Hub", callback_data="admin:rr", style="danger", emoji_key="back")],
        ]
    )
    if edit:
        await _safe_edit(target_msg, text, markup)
    else:
        await target_msg.answer(text, reply_markup=markup, disable_web_page_preview=True)


@admin_router.callback_query(StateFilter("*"), F.data == "admin:rr:simple")
async def cb_admin_rr_simple(
    callback: CallbackQuery, db: Database, state: FSMContext
) -> None:
    await state.clear()
    if callback.message:
        await _render_simple_ref_menu(callback.message, db, edit=True)
    await callback.answer()


@admin_router.callback_query(F.data == "admin:rr:simple:toggle")
async def cb_admin_rr_simple_toggle(callback: CallbackQuery, db: Database) -> None:
    cur = (await db.get_setting("simple_ref_enabled", "true")).lower() == "true"
    new_val = "false" if cur else "true"
    await db.set_setting("simple_ref_enabled", new_val)
    await invalidate_rewards_caches(db, broadcast=True)
    if callback.message:
        await _render_simple_ref_menu(callback.message, db, edit=True)
    await callback.answer(f"Simple Referral: {'ON' if new_val == 'true' else 'OFF'}")


@admin_router.callback_query(F.data.startswith("admin:rr:simple:cond:"))
async def cb_admin_rr_simple_cond(callback: CallbackQuery, db: Database) -> None:
    cond = callback.data.split(":")[-1].upper()
    if cond not in {"JOIN_ONLY", "TASK_ONLY", "BOTH"}:
        await callback.answer("Invalid condition.", show_alert=True)
        return
    await db.set_setting("ref_condition", cond)
    await invalidate_rewards_caches(db, broadcast=True)
    if callback.message:
        await _render_simple_ref_menu(callback.message, db, edit=True)
    await callback.answer(f"Condition set to {cond}")


@admin_router.callback_query(F.data == "admin:rr:simple:reward")
async def cb_admin_rr_simple_reward(callback: CallbackQuery, state: FSMContext) -> None:
    await state.set_state(AdminStates.rr_simple_reward)
    if callback.message:
        await _safe_edit(
            callback.message,
            f"{e('usdt')} <b>Edit Simple Referral Reward (USDT)</b>\n\n"
            "<blockquote>Send a positive decimal amount, e.g. <code>0.05</code></blockquote>",
            _cancel_kb(),
        )
    await callback.answer()


@admin_router.message(AdminStates.rr_simple_reward)
async def msg_admin_rr_simple_reward(
    message: Message, db: Database, state: FSMContext
) -> None:
    raw = (message.text or "").strip().replace("$", "")
    try:
        val = Decimal(raw)
        if not val.is_finite() or val < 0:
            raise InvalidOperation()
    except InvalidOperation:
        await message.answer(
            f"{e('error')} Invalid amount. Send a non-negative decimal like <code>0.05</code>:",
            reply_markup=_cancel_kb(),
        )
        return

    await db.set_setting("ref_reward", f"{val:.4f}")
    await invalidate_rewards_caches(db, broadcast=True)
    await state.clear()
    await _render_simple_ref_menu(message, db, edit=False)


# ------------------------------------------------------------------
# 3. Advanced Qualification Rules Submenu
# ------------------------------------------------------------------
async def _render_adv_rules_menu(
    target_msg: Message, db: Database, edit: bool = True
) -> None:
    s = await db.get_all_settings()
    req_fj = s.get("adv_ref_require_force_join", "true").lower() == "true"
    req_x = s.get("adv_ref_require_x_connect", "true").lower() == "true"
    req_tt = s.get("adv_ref_require_tt_connect", "false").lower() == "true"
    min_tasks = max(0, int(s.get("adv_ref_min_tasks", "1") or 0))
    plat = (s.get("adv_ref_task_platform", "twitter") or "any").lower()
    if plat not in PLATFORM_LABELS:
        plat = "any"

    text = (
        f"{e('verified')} <b>Advanced Referral Qualification Rules</b>\n\n"
        f"<blockquote>"
        f"A referred friend counts as a <b>Qualified Referral</b> (for Tiers &amp; Qualified Commission) once they satisfy:\n\n"
        f"• <b>Force-Join Required:</b> <b>{'ON' if req_fj else 'OFF'}</b>\n"
        f"• <b>X Account Connect Required:</b> <b>{'ON' if req_x else 'OFF'}</b>\n"
        f"• <b>TikTok Connect Required:</b> <b>{'ON' if req_tt else 'OFF'}</b>\n"
        f"• <b>Min Valid Tasks:</b> <code>{min_tasks}</code>\n"
        f"• <b>Task Platform Filter:</b> <b>{PLATFORM_LABELS[plat]}</b>"
        f"</blockquote>"
    )

    preset_row = [
        btn(
            str(n),
            callback_data=f"admin:rr:adv:min:{n}",
            style="success" if min_tasks == n else "primary",
        )
        for n in (0, 1, 2, 3, 5)
    ]

    markup = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                btn(
                    f"Require Force-Join: {'ON' if req_fj else 'OFF'}",
                    callback_data="admin:rr:adv:toggle:fj",
                    style="success" if req_fj else "danger",
                    emoji_key="channel",
                ),
            ],
            [
                btn(
                    f"Require X Account Connect: {'ON' if req_x else 'OFF'}",
                    callback_data="admin:rr:adv:toggle:x",
                    style="success" if req_x else "danger",
                    emoji_key="verified",
                ),
            ],
            [
                btn(
                    f"Require TikTok Connect: {'ON' if req_tt else 'OFF'}",
                    callback_data="admin:rr:adv:toggle:tt",
                    style="success" if req_tt else "danger",
                    emoji_key="fire",
                ),
            ],
            [
                btn(
                    "Any Task",
                    callback_data="admin:rr:adv:plat:any",
                    style="success" if plat == "any" else "primary",
                ),
                btn(
                    "X (Twitter)",
                    callback_data="admin:rr:adv:plat:twitter",
                    style="success" if plat == "twitter" else "primary",
                ),
            ],
            [
                btn(
                    "Telegram",
                    callback_data="admin:rr:adv:plat:telegram",
                    style="success" if plat == "telegram" else "primary",
                ),
                btn(
                    "TikTok",
                    callback_data="admin:rr:adv:plat:tiktok",
                    style="success" if plat == "tiktok" else "primary",
                ),
            ],
            preset_row,
            [
                btn("Custom Min Tasks", callback_data="admin:rr:adv:min:custom", style="primary", emoji_key="edit"),
            ],
            [btn("Back to Referral Hub", callback_data="admin:rr", style="danger", emoji_key="back")],
        ]
    )
    if edit:
        await _safe_edit(target_msg, text, markup)
    else:
        await target_msg.answer(text, reply_markup=markup, disable_web_page_preview=True)


@admin_router.callback_query(StateFilter("*"), F.data == "admin:rr:adv")
async def cb_admin_rr_adv(
    callback: CallbackQuery, db: Database, state: FSMContext
) -> None:
    await state.clear()
    if callback.message:
        await _render_adv_rules_menu(callback.message, db, edit=True)
    await callback.answer()


@admin_router.callback_query(
    F.data.in_({"admin:rr:adv:toggle:fj", "admin:rr:adv:toggle:x", "admin:rr:adv:toggle:tt"})
)
async def cb_admin_rr_adv_toggle(callback: CallbackQuery, db: Database) -> None:
    if callback.data.endswith(":fj"):
        key, default = "adv_ref_require_force_join", "true"
    elif callback.data.endswith(":tt"):
        key, default = "adv_ref_require_tt_connect", "false"
    else:
        key, default = "adv_ref_require_x_connect", "true"
    cur = (await db.get_setting(key, default)).lower() == "true"
    new_val = "false" if cur else "true"
    await db.set_setting(key, new_val)
    await invalidate_rewards_caches(db, broadcast=True)
    if callback.message:
        await _render_adv_rules_menu(callback.message, db, edit=True)
    await callback.answer(f"Updated to {'ON' if new_val == 'true' else 'OFF'}.")


@admin_router.callback_query(F.data.startswith("admin:rr:adv:plat:"))
async def cb_admin_rr_adv_plat(callback: CallbackQuery, db: Database) -> None:
    plat = callback.data.split(":")[-1].lower()
    if plat not in PLATFORM_LABELS:
        await callback.answer("Invalid platform.", show_alert=True)
        return
    await db.set_setting("adv_ref_task_platform", plat)
    await invalidate_rewards_caches(db, broadcast=True)
    if callback.message:
        await _render_adv_rules_menu(callback.message, db, edit=True)
    await callback.answer(f"Platform filter set to {PLATFORM_LABELS[plat]}.")


@admin_router.callback_query(F.data == "admin:rr:adv:min:custom")
async def cb_admin_rr_adv_min_custom(callback: CallbackQuery, state: FSMContext) -> None:
    await state.set_state(AdminStates.rr_adv_min_tasks)
    if callback.message:
        await _safe_edit(
            callback.message,
            f"{e('tasks')} <b>Custom Min Tasks Required</b>\n\n"
            "<blockquote>Send a whole number (<code>0</code> or higher), e.g. <code>4</code>.</blockquote>",
            _cancel_kb(),
        )
    await callback.answer()


@admin_router.callback_query(F.data.startswith("admin:rr:adv:min:"))
async def cb_admin_rr_adv_min_preset(callback: CallbackQuery, db: Database) -> None:
    raw = callback.data.split(":")[-1]
    if not raw.isdigit():
        await callback.answer("Invalid number.", show_alert=True)
        return
    await db.set_setting("adv_ref_min_tasks", str(int(raw)))
    await invalidate_rewards_caches(db, broadcast=True)
    if callback.message:
        await _render_adv_rules_menu(callback.message, db, edit=True)
    await callback.answer(f"Min tasks set to {raw}.")


@admin_router.message(AdminStates.rr_adv_min_tasks)
async def msg_admin_rr_adv_min_tasks(
    message: Message, db: Database, state: FSMContext
) -> None:
    raw = (message.text or "").strip()
    if not raw.isdigit() or int(raw) < 0 or int(raw) > 1000:
        await message.answer(
            f"{e('error')} Enter a valid integer between <code>0</code> and <code>1000</code>:",
            reply_markup=_cancel_kb(),
        )
        return
    await db.set_setting("adv_ref_min_tasks", str(int(raw)))
    await invalidate_rewards_caches(db, broadcast=True)
    await state.clear()
    await _render_adv_rules_menu(message, db, edit=False)


# ------------------------------------------------------------------
# 4. Lifetime Commission Settings Submenu
# ------------------------------------------------------------------
async def _render_comm_menu(
    target_msg: Message, db: Database, edit: bool = True
) -> None:
    s = await db.get_all_settings()
    mode = (s.get("commission_mode", "QUALIFIED_REFERRAL") or "OFF").upper()
    base_pct = Decimal(s.get("commission_base_percent", "5"))
    comm_dm_on = s.get("commission_notify_enabled", "true").lower() == "true"

    text = (
        f"{e('sparkles')} <b>Lifetime Commission Settings</b>\n\n"
        f"<blockquote>"
        f"<b>Active Mode:</b> <code>{mode}</code>\n"
        f"<b>Base Commission %:</b> <code>{base_pct:.2f}%</code>\n"
        f"<b>Commission DM Alerts:</b> <b>{'ON' if comm_dm_on else 'OFF'}</b>\n\n"
        f"• <b>OFF</b> — {COMMISSION_MODE_LABELS['OFF']}\n"
        f"• <b>IMMEDIATE</b> — {COMMISSION_MODE_LABELS['IMMEDIATE']}\n"
        f"• <b>QUALIFIED_REFERRAL</b> — {COMMISSION_MODE_LABELS['QUALIFIED_REFERRAL']}\n"
        f"• <b>TIER_ONLY</b> — {COMMISSION_MODE_LABELS['TIER_ONLY']}"
        f"</blockquote>"
    )

    pct_row = [
        btn(
            f"{p}%",
            callback_data=f"admin:rr:comm:pct:{p}",
            style="success" if base_pct == Decimal(str(p)) else "primary",
        )
        for p in (2, 5, 10, 15)
    ]

    markup = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                btn("OFF", callback_data="admin:rr:comm:mode:OFF", style="success" if mode == "OFF" else "primary"),
                btn("IMMEDIATE", callback_data="admin:rr:comm:mode:IMMEDIATE", style="success" if mode == "IMMEDIATE" else "primary"),
            ],
            [
                btn("QUALIFIED_REFERRAL", callback_data="admin:rr:comm:mode:QUALIFIED_REFERRAL", style="success" if mode == "QUALIFIED_REFERRAL" else "primary"),
                btn("TIER_ONLY", callback_data="admin:rr:comm:mode:TIER_ONLY", style="success" if mode == "TIER_ONLY" else "primary"),
            ],
            pct_row,
            [
                btn("Custom Base %", callback_data="admin:rr:comm:pct:custom", style="primary", emoji_key="edit"),
                btn(
                    f"Commission DM: {'ON' if comm_dm_on else 'OFF'}",
                    callback_data="admin:rr:comm:toggle_dm",
                    style="success" if comm_dm_on else "danger",
                    emoji_key="bell",
                ),
            ],
            [btn("Back to Referral Hub", callback_data="admin:rr", style="danger", emoji_key="back")],
        ]
    )
    if edit:
        await _safe_edit(target_msg, text, markup)
    else:
        await target_msg.answer(text, reply_markup=markup, disable_web_page_preview=True)


@admin_router.callback_query(F.data == "admin:rr:comm:toggle_dm")
async def cb_admin_rr_comm_toggle_dm(callback: CallbackQuery, db: Database) -> None:
    cur = (await db.get_setting("commission_notify_enabled", "true")).lower() == "true"
    new_val = "false" if cur else "true"
    await db.set_setting("commission_notify_enabled", new_val)
    await db.invalidate_settings_cache()
    if callback.message:
        await _render_comm_menu(callback.message, db, edit=True)
    await callback.answer(
        f"Commission DM Alerts turned {'ON' if new_val == 'true' else 'OFF'}."
    )


@admin_router.callback_query(StateFilter("*"), F.data == "admin:rr:comm")
async def cb_admin_rr_comm(
    callback: CallbackQuery, db: Database, state: FSMContext
) -> None:
    await state.clear()
    if callback.message:
        await _render_comm_menu(callback.message, db, edit=True)
    await callback.answer()


@admin_router.callback_query(F.data.startswith("admin:rr:comm:mode:"))
async def cb_admin_rr_comm_mode(callback: CallbackQuery, db: Database) -> None:
    mode = callback.data.split(":")[-1].upper()
    if mode not in COMMISSION_MODE_LABELS:
        await callback.answer("Invalid mode.", show_alert=True)
        return
    await db.set_setting("commission_mode", mode)
    await invalidate_rewards_caches(db, broadcast=True)
    if callback.message:
        await _render_comm_menu(callback.message, db, edit=True)
    await callback.answer(f"Commission mode set to {mode}.")


@admin_router.callback_query(F.data == "admin:rr:comm:pct:custom")
async def cb_admin_rr_comm_pct_custom(callback: CallbackQuery, state: FSMContext) -> None:
    await state.set_state(AdminStates.rr_comm_base_pct)
    if callback.message:
        await _safe_edit(
            callback.message,
            f"{e('sparkles')} <b>Custom Base Commission %</b>\n\n"
            "<blockquote>Send a percentage between <code>0</code> and <code>50</code> (e.g. <code>7.5</code>).</blockquote>",
            _cancel_kb(),
        )
    await callback.answer()


@admin_router.callback_query(F.data.startswith("admin:rr:comm:pct:"))
async def cb_admin_rr_comm_pct_preset(callback: CallbackQuery, db: Database) -> None:
    raw = callback.data.split(":")[-1]
    try:
        val = Decimal(raw)
        if val < 0 or val > 50:
            raise InvalidOperation()
    except InvalidOperation:
        await callback.answer("Invalid percentage.", show_alert=True)
        return
    await db.set_setting("commission_base_percent", str(val.normalize()))
    await invalidate_rewards_caches(db, broadcast=True)
    if callback.message:
        await _render_comm_menu(callback.message, db, edit=True)
    await callback.answer(f"Base commission set to {val}%.")


@admin_router.message(AdminStates.rr_comm_base_pct)
async def msg_admin_rr_comm_base_pct(
    message: Message, db: Database, state: FSMContext
) -> None:
    raw = (message.text or "").strip().replace("%", "")
    try:
        val = Decimal(raw)
        if not val.is_finite() or val < 0 or val > 50:
            raise InvalidOperation()
    except InvalidOperation:
        await message.answer(
            f"{e('error')} Invalid value. Enter a percentage between <code>0</code> and <code>50</code>:",
            reply_markup=_cancel_kb(),
        )
        return
    await db.set_setting("commission_base_percent", f"{val:.2f}")
    await invalidate_rewards_caches(db, broadcast=True)
    await state.clear()
    await _render_comm_menu(message, db, edit=False)


# ------------------------------------------------------------------
# 5. Referral Tiers Manager (Full CRUD)
# ------------------------------------------------------------------
async def _render_tiers_list(
    target_msg: Message, db: Database, edit: bool = True
) -> None:
    tiers = await list_referral_tiers(db)
    if tiers:
        lines = []
        for t in tiers:
            st = "ON" if t["is_active"] else "OFF"
            lines.append(
                f"• <b>#{t['id']}</b> {escape(t['title'])} — "
                f"<b>{t['required_referrals']}</b> Refs → "
                f"<code>${Decimal(t['reward_usdt']):.2f}</code> + "
                f"<code>{Decimal(t['commission_percent']):.1f}%</code> Comm [<b>{st}</b>]"
            )
        body = "\n".join(lines)
    else:
        body = "<i>No referral tiers configured yet.</i>"

    text = (
        f"{e('trophy')} <b>Referral Tiers Manager</b>\n\n"
        f"<blockquote>{body}</blockquote>\n\n"
        f"Tap a tier below to edit, toggle, or delete:"
    )

    kb_rows = [
        [btn("+ Add New Tier", callback_data="admin:rr:tier:add", style="success", emoji_key="add")]
    ]
    for t in tiers:
        st_tag = "ON" if t["is_active"] else "OFF"
        kb_rows.append(
            [
                btn(
                    f"#{t['id']} {t['title'][:24]} ({t['required_referrals']} Refs) [{st_tag}]",
                    callback_data=f"admin:rr:tier:view:{t['id']}",
                    style="primary" if t["is_active"] else "danger",
                )
            ]
        )
    kb_rows.append([btn("Back to Referral Hub", callback_data="admin:rr", style="danger", emoji_key="back")])
    markup = InlineKeyboardMarkup(inline_keyboard=kb_rows)
    if edit:
        await _safe_edit(target_msg, text, markup)
    else:
        await target_msg.answer(text, reply_markup=markup, disable_web_page_preview=True)


async def _render_tier_detail(
    target_msg: Message, db: Database, tier_id: int, edit: bool = True
) -> None:
    tier = await get_referral_tier(db, tier_id)
    if not tier:
        await _render_tiers_list(target_msg, db, edit=edit)
        return

    active = bool(tier["is_active"])
    text = (
        f"{e('trophy')} <b>Referral Tier #{tier['id']}</b>\n\n"
        f"<blockquote>"
        f"<b>Title:</b> {escape(tier['title'])}\n"
        f"<b>Required Qualified Refs:</b> <code>{tier['required_referrals']}</code>\n"
        f"<b>One-Time Reward:</b> <code>${Decimal(tier['reward_usdt']):.4f} USDT</code>\n"
        f"<b>Lifetime Commission %:</b> <code>{Decimal(tier['commission_percent']):.2f}%</code>\n"
        f"<b>Status:</b> <b>{'ON' if active else 'OFF'}</b>"
        f"</blockquote>"
    )
    markup = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                btn("Edit Title", callback_data=f"admin:rr:tier:edit:{tier_id}:title", style="primary", emoji_key="edit"),
                btn("Edit Required Refs (N)", callback_data=f"admin:rr:tier:edit:{tier_id}:refs", style="primary", emoji_key="refer"),
            ],
            [
                btn("Edit Reward ($)", callback_data=f"admin:rr:tier:edit:{tier_id}:reward", style="primary", emoji_key="usdt"),
                btn("Edit Commission (%)", callback_data=f"admin:rr:tier:edit:{tier_id}:comm", style="primary", emoji_key="sparkles"),
            ],
            [
                btn(
                    f"Status: {'ON' if active else 'OFF'}",
                    callback_data=f"admin:rr:tier:toggle:{tier_id}",
                    style="success" if active else "danger",
                ),
                btn("Delete Tier", callback_data=f"admin:rr:tier:del:{tier_id}", style="danger", emoji_key="delete"),
            ],
            [btn("Back to Tiers", callback_data="admin:rr:tiers", style="danger", emoji_key="back")],
        ]
    )
    if edit:
        await _safe_edit(target_msg, text, markup)
    else:
        await target_msg.answer(text, reply_markup=markup, disable_web_page_preview=True)


@admin_router.callback_query(StateFilter("*"), F.data == "admin:rr:tiers")
async def cb_admin_rr_tiers(
    callback: CallbackQuery, db: Database, state: FSMContext
) -> None:
    await state.clear()
    if callback.message:
        await _render_tiers_list(callback.message, db, edit=True)
    await callback.answer()


@admin_router.callback_query(F.data.startswith("admin:rr:tier:view:"))
async def cb_admin_rr_tier_view(callback: CallbackQuery, db: Database) -> None:
    tier_id = int(callback.data.split(":")[-1])
    if callback.message:
        await _render_tier_detail(callback.message, db, tier_id, edit=True)
    await callback.answer()


@admin_router.callback_query(F.data.startswith("admin:rr:tier:toggle:"))
async def cb_admin_rr_tier_toggle(callback: CallbackQuery, db: Database) -> None:
    tier_id = int(callback.data.split(":")[-1])
    tier = await get_referral_tier(db, tier_id)
    if not tier:
        await callback.answer("Tier not found.", show_alert=True)
        return
    new_active = not bool(tier["is_active"])
    await update_referral_tier(db, tier_id, is_active=new_active)
    if callback.message:
        await _render_tier_detail(callback.message, db, tier_id, edit=True)
    await callback.answer(f"Tier {'enabled' if new_active else 'disabled'}.")


@admin_router.callback_query(F.data.startswith("admin:rr:tier:del:"))
async def cb_admin_rr_tier_del_confirm(callback: CallbackQuery, db: Database) -> None:
    tier_id = int(callback.data.split(":")[-1])
    tier = await get_referral_tier(db, tier_id)
    if not tier:
        await callback.answer("Tier not found.", show_alert=True)
        return
    if callback.message:
        await _safe_edit(
            callback.message,
            f"{e('warning')} <b>Confirm Delete Tier #{tier_id}</b>\n\n"
            f"<blockquote>Delete <b>{escape(tier['title'])}</b>? This cannot be undone.</blockquote>",
            InlineKeyboardMarkup(
                inline_keyboard=[
                    [
                        btn("Yes, Delete Tier", callback_data=f"admin:rr:tier:delok:{tier_id}", style="danger", emoji_key="delete"),
                        btn("Cancel", callback_data=f"admin:rr:tier:view:{tier_id}", style="primary", emoji_key="back"),
                    ]
                ]
            ),
        )
    await callback.answer()


@admin_router.callback_query(F.data.startswith("admin:rr:tier:delok:"))
async def cb_admin_rr_tier_del_execute(callback: CallbackQuery, db: Database) -> None:
    tier_id = int(callback.data.split(":")[-1])
    await delete_referral_tier(db, tier_id)
    if callback.message:
        await _render_tiers_list(callback.message, db, edit=True)
    await callback.answer("Tier deleted.")


@admin_router.callback_query(F.data.startswith("admin:rr:tier:edit:"))
async def cb_admin_rr_tier_edit_start(callback: CallbackQuery, state: FSMContext) -> None:
    parts = callback.data.split(":")
    tier_id = int(parts[4])
    field = parts[5]
    prompts = {
        "title": ("Edit Tier Title", "Send the new tier title (e.g. <code>Tier 2 — Growth Builder</code>):"),
        "refs": ("Edit Required Qualified Refs", "Send a positive integer (e.g. <code>10</code>):"),
        "reward": ("Edit One-Time Reward (USDT)", "Send a non-negative decimal (e.g. <code>0.60</code>):"),
        "comm": ("Edit Lifetime Commission %", "Send a percentage between <code>0</code> and <code>50</code> (e.g. <code>5</code>):"),
    }
    if field not in prompts:
        await callback.answer("Invalid field.", show_alert=True)
        return
    await state.set_state(AdminStates.tier_edit_value)
    await state.update_data(edit_tier_id=tier_id, edit_tier_field=field)
    title, hint = prompts[field]
    if callback.message:
        await _safe_edit(
            callback.message,
            f"{e('edit')} <b>{title} (Tier #{tier_id})</b>\n\n<blockquote>{hint}</blockquote>",
            _cancel_kb(),
        )
    await callback.answer()


@admin_router.message(AdminStates.tier_edit_value)
async def msg_admin_rr_tier_edit_value(
    message: Message, db: Database, state: FSMContext
) -> None:
    data = await state.get_data()
    tier_id = int(data["edit_tier_id"])
    field = data["edit_tier_field"]
    raw = (message.text or "").strip()

    if field == "title":
        if not raw or len(raw) > 80:
            await message.answer(
                f"{e('error')} Title must be 1–80 characters. Try again:",
                reply_markup=_cancel_kb(),
            )
            return
        await update_referral_tier(db, tier_id, title=raw)
    elif field == "refs":
        if not raw.isdigit() or int(raw) <= 0:
            await message.answer(
                f"{e('error')} Enter a positive integer (e.g. <code>10</code>):",
                reply_markup=_cancel_kb(),
            )
            return
        await update_referral_tier(db, tier_id, required_referrals=int(raw))
    elif field == "reward":
        try:
            val = Decimal(raw.replace("$", ""))
            if not val.is_finite() or val < 0:
                raise InvalidOperation()
        except InvalidOperation:
            await message.answer(
                f"{e('error')} Enter a valid non-negative USDT amount (e.g. <code>0.60</code>):",
                reply_markup=_cancel_kb(),
            )
            return
        await update_referral_tier(db, tier_id, reward_usdt=val)
    elif field == "comm":
        try:
            val = Decimal(raw.replace("%", ""))
            if not val.is_finite() or val < 0 or val > 50:
                raise InvalidOperation()
        except InvalidOperation:
            await message.answer(
                f"{e('error')} Enter a percentage between <code>0</code> and <code>50</code>:",
                reply_markup=_cancel_kb(),
            )
            return
        await update_referral_tier(db, tier_id, commission_percent=val)

    await state.clear()
    await _render_tier_detail(message, db, tier_id, edit=False)


# Add New Tier FSM (4 steps)
@admin_router.callback_query(F.data == "admin:rr:tier:add")
async def cb_admin_rr_tier_add(callback: CallbackQuery, state: FSMContext) -> None:
    await state.set_state(AdminStates.tier_add_title)
    if callback.message:
        await _safe_edit(
            callback.message,
            f"{e('trophy')} <b>Add Referral Tier — Step 1/4</b>\n\n"
            "<blockquote>Enter the <b>Tier Title</b> (e.g. <code>Tier 1 — Starter Squad</code>):</blockquote>",
            _cancel_kb(),
        )
    await callback.answer()


@admin_router.message(AdminStates.tier_add_title)
async def msg_tier_add_title(message: Message, state: FSMContext) -> None:
    title = (message.text or "").strip()
    if not title or len(title) > 80:
        await message.answer(
            f"{e('error')} Title must be 1–80 characters. Try again:",
            reply_markup=_cancel_kb(),
        )
        return
    await state.update_data(new_tier_title=title)
    await state.set_state(AdminStates.tier_add_refs)
    await message.answer(
        f"{e('refer')} <b>Add Referral Tier — Step 2/4</b>\n\n"
        "<blockquote>Enter <b>Required Qualified Referrals (N)</b> (positive integer, e.g. <code>3</code>):</blockquote>",
        reply_markup=_cancel_kb(),
    )


@admin_router.message(AdminStates.tier_add_refs)
async def msg_tier_add_refs(message: Message, state: FSMContext) -> None:
    raw = (message.text or "").strip()
    if not raw.isdigit() or int(raw) <= 0:
        await message.answer(
            f"{e('error')} Enter a positive integer (e.g. <code>3</code>):",
            reply_markup=_cancel_kb(),
        )
        return
    await state.update_data(new_tier_refs=int(raw))
    await state.set_state(AdminStates.tier_add_reward)
    await message.answer(
        f"{e('usdt')} <b>Add Referral Tier — Step 3/4</b>\n\n"
        "<blockquote>Enter <b>One-Time Bonus Reward in USDT</b> (<code>&gt;= 0</code>, e.g. <code>0.15</code>):</blockquote>",
        reply_markup=_cancel_kb(),
    )


@admin_router.message(AdminStates.tier_add_reward)
async def msg_tier_add_reward(message: Message, state: FSMContext) -> None:
    raw = (message.text or "").strip().replace("$", "")
    try:
        val = Decimal(raw)
        if not val.is_finite() or val < 0:
            raise InvalidOperation()
    except InvalidOperation:
        await message.answer(
            f"{e('error')} Enter a valid non-negative decimal (e.g. <code>0.15</code>):",
            reply_markup=_cancel_kb(),
        )
        return
    await state.update_data(new_tier_reward=str(val))
    await state.set_state(AdminStates.tier_add_comm)
    await message.answer(
        f"{e('sparkles')} <b>Add Referral Tier — Step 4/4</b>\n\n"
        "<blockquote>Enter <b>Lifetime Commission %</b> unlocked by this tier (<code>0</code> to <code>50</code>, e.g. <code>5</code> or <code>0</code> for none):</blockquote>",
        reply_markup=_cancel_kb(),
    )


@admin_router.message(AdminStates.tier_add_comm)
async def msg_tier_add_comm(
    message: Message, db: Database, state: FSMContext
) -> None:
    raw = (message.text or "").strip().replace("%", "")
    try:
        comm = Decimal(raw)
        if not comm.is_finite() or comm < 0 or comm > 50:
            raise InvalidOperation()
    except InvalidOperation:
        await message.answer(
            f"{e('error')} Enter a percentage between <code>0</code> and <code>50</code>:",
            reply_markup=_cancel_kb(),
        )
        return

    data = await state.get_data()
    tier = await create_referral_tier(
        db=db,
        title=data["new_tier_title"],
        required_referrals=int(data["new_tier_refs"]),
        reward_usdt=Decimal(data["new_tier_reward"]),
        commission_percent=comm,
    )
    await state.clear()
    await message.answer(
        f"{e('success')} <b>Referral Tier Created!</b>\n\n"
        f"<blockquote>"
        f"<b>#{tier['id']} {escape(tier['title'])}</b>\n"
        f"Required Qualified Refs: <code>{tier['required_referrals']}</code>\n"
        f"One-Time Bonus: <code>${Decimal(tier['reward_usdt']):.4f} USDT</code>\n"
        f"Lifetime Commission: <code>{Decimal(tier['commission_percent']):.2f}%</code>"
        f"</blockquote>",
        reply_markup=InlineKeyboardMarkup(
            inline_keyboard=[
                [btn("Manage Ref Tiers", callback_data="admin:rr:tiers", style="success", emoji_key="trophy")],
                [btn("Back to Referral Hub", callback_data="admin:rr", style="danger", emoji_key="back")],
            ]
        ),
    )


# ------------------------------------------------------------------
# 6. Reward Quests Manager (Full CRUD)
# ------------------------------------------------------------------
async def _render_quests_list(
    target_msg: Message, db: Database, edit: bool = True
) -> None:
    quests = await list_reward_quests(db)
    if quests:
        lines = []
        for q in quests:
            st = "ON" if q["is_active"] else "OFF"
            pf = (q.get("platform_filter") or "any").lower()
            pf_label = PLATFORM_LABELS.get(pf, "Any Task")
            lines.append(
                f"• <b>#{q['id']}</b> {escape(q['title'])} — "
                f"<b>{q['target_count']}</b> {pf_label} → "
                f"<code>${Decimal(q['reward_usdt']):.2f}</code> [<b>{st}</b>]"
            )
        body = "\n".join(lines)
    else:
        body = "<i>No reward quests configured yet.</i>"

    text = (
        f"{e('tasks')} <b>Reward Quests Manager</b>\n\n"
        f"<blockquote>{body}</blockquote>\n\n"
        f"Tap a quest below to edit, toggle, or delete:"
    )

    kb_rows = [
        [btn("+ Add New Quest", callback_data="admin:rr:quest:add", style="success", emoji_key="add")]
    ]
    for q in quests:
        st_tag = "ON" if q["is_active"] else "OFF"
        kb_rows.append(
            [
                btn(
                    f"#{q['id']} {q['title'][:24]} ({q['target_count']}) [{st_tag}]",
                    callback_data=f"admin:rr:quest:view:{q['id']}",
                    style="primary" if q["is_active"] else "danger",
                )
            ]
        )
    kb_rows.append([btn("Back to Referral Hub", callback_data="admin:rr", style="danger", emoji_key="back")])
    markup = InlineKeyboardMarkup(inline_keyboard=kb_rows)
    if edit:
        await _safe_edit(target_msg, text, markup)
    else:
        await target_msg.answer(text, reply_markup=markup, disable_web_page_preview=True)


async def _render_quest_detail(
    target_msg: Message, db: Database, quest_id: int, edit: bool = True
) -> None:
    quest = await get_reward_quest(db, quest_id)
    if not quest:
        await _render_quests_list(target_msg, db, edit=edit)
        return

    active = bool(quest["is_active"])
    pf = (quest.get("platform_filter") or "any").lower()
    pf_label = PLATFORM_LABELS.get(pf, "Any Task")
    text = (
        f"{e('tasks')} <b>Reward Quest #{quest['id']}</b>\n\n"
        f"<blockquote>"
        f"<b>Title:</b> {escape(quest['title'])}\n"
        f"<b>Platform Filter:</b> <b>{pf_label}</b> (<code>{pf}</code>)\n"
        f"<b>Target Tasks:</b> <code>{quest['target_count']}</code>\n"
        f"<b>Reward:</b> <code>${Decimal(quest['reward_usdt']):.4f} USDT</code>\n"
        f"<b>Status:</b> <b>{'ON' if active else 'OFF'}</b>"
        f"</blockquote>"
    )
    markup = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                btn("Edit Title", callback_data=f"admin:rr:quest:edit:{quest_id}:title", style="primary", emoji_key="edit"),
                btn("Edit Target Count", callback_data=f"admin:rr:quest:edit:{quest_id}:target", style="primary", emoji_key="tasks"),
            ],
            [
                btn("Edit Reward ($)", callback_data=f"admin:rr:quest:edit:{quest_id}:reward", style="primary", emoji_key="usdt"),
                btn(f"Platform: {pf_label}", callback_data=f"admin:rr:quest:plat:{quest_id}", style="primary", emoji_key="refresh"),
            ],
            [
                btn(
                    f"Status: {'ON' if active else 'OFF'}",
                    callback_data=f"admin:rr:quest:toggle:{quest_id}",
                    style="success" if active else "danger",
                ),
                btn("Delete Quest", callback_data=f"admin:rr:quest:del:{quest_id}", style="danger", emoji_key="delete"),
            ],
            [btn("Back to Quests", callback_data="admin:rr:quests", style="danger", emoji_key="back")],
        ]
    )
    if edit:
        await _safe_edit(target_msg, text, markup)
    else:
        await target_msg.answer(text, reply_markup=markup, disable_web_page_preview=True)


@admin_router.callback_query(StateFilter("*"), F.data == "admin:rr:quests")
async def cb_admin_rr_quests(
    callback: CallbackQuery, db: Database, state: FSMContext
) -> None:
    await state.clear()
    if callback.message:
        await _render_quests_list(callback.message, db, edit=True)
    await callback.answer()


@admin_router.callback_query(F.data.startswith("admin:rr:quest:view:"))
async def cb_admin_rr_quest_view(callback: CallbackQuery, db: Database) -> None:
    quest_id = int(callback.data.split(":")[-1])
    if callback.message:
        await _render_quest_detail(callback.message, db, quest_id, edit=True)
    await callback.answer()


@admin_router.callback_query(F.data.startswith("admin:rr:quest:plat:"))
async def cb_admin_rr_quest_cycle_platform(callback: CallbackQuery, db: Database) -> None:
    quest_id = int(callback.data.split(":")[-1])
    quest = await get_reward_quest(db, quest_id)
    if not quest:
        await callback.answer("Quest not found.", show_alert=True)
        return
    order = ["any", "twitter", "telegram", "tiktok"]
    cur = (quest.get("platform_filter") or "any").lower()
    nxt = order[(order.index(cur) + 1) % len(order)] if cur in order else "any"
    await update_reward_quest(db, quest_id, platform_filter=nxt)
    if callback.message:
        await _render_quest_detail(callback.message, db, quest_id, edit=True)
    await callback.answer(f"Platform switched to {PLATFORM_LABELS[nxt]}.")


@admin_router.callback_query(F.data.startswith("admin:rr:quest:toggle:"))
async def cb_admin_rr_quest_toggle(callback: CallbackQuery, db: Database) -> None:
    quest_id = int(callback.data.split(":")[-1])
    quest = await get_reward_quest(db, quest_id)
    if not quest:
        await callback.answer("Quest not found.", show_alert=True)
        return
    new_active = not bool(quest["is_active"])
    await update_reward_quest(db, quest_id, is_active=new_active)
    if callback.message:
        await _render_quest_detail(callback.message, db, quest_id, edit=True)
    await callback.answer(f"Quest {'enabled' if new_active else 'disabled'}.")


@admin_router.callback_query(F.data.startswith("admin:rr:quest:del:"))
async def cb_admin_rr_quest_del_confirm(callback: CallbackQuery, db: Database) -> None:
    quest_id = int(callback.data.split(":")[-1])
    quest = await get_reward_quest(db, quest_id)
    if not quest:
        await callback.answer("Quest not found.", show_alert=True)
        return
    if callback.message:
        await _safe_edit(
            callback.message,
            f"{e('warning')} <b>Confirm Delete Quest #{quest_id}</b>\n\n"
            f"<blockquote>Delete <b>{escape(quest['title'])}</b>? This cannot be undone.</blockquote>",
            InlineKeyboardMarkup(
                inline_keyboard=[
                    [
                        btn("Yes, Delete Quest", callback_data=f"admin:rr:quest:delok:{quest_id}", style="danger", emoji_key="delete"),
                        btn("Cancel", callback_data=f"admin:rr:quest:view:{quest_id}", style="primary", emoji_key="back"),
                    ]
                ]
            ),
        )
    await callback.answer()


@admin_router.callback_query(F.data.startswith("admin:rr:quest:delok:"))
async def cb_admin_rr_quest_del_execute(callback: CallbackQuery, db: Database) -> None:
    quest_id = int(callback.data.split(":")[-1])
    await delete_reward_quest(db, quest_id)
    if callback.message:
        await _render_quests_list(callback.message, db, edit=True)
    await callback.answer("Quest deleted.")


@admin_router.callback_query(F.data.startswith("admin:rr:quest:edit:"))
async def cb_admin_rr_quest_edit_start(callback: CallbackQuery, state: FSMContext) -> None:
    parts = callback.data.split(":")
    quest_id = int(parts[4])
    field = parts[5]
    prompts = {
        "title": ("Edit Quest Title", "Send the new quest title (e.g. <code>Complete 10 X Tasks</code>):"),
        "target": ("Edit Target Task Count", "Send a positive integer (e.g. <code>10</code>):"),
        "reward": ("Edit Quest Reward (USDT)", "Send a positive decimal (e.g. <code>0.25</code>):"),
    }
    if field not in prompts:
        await callback.answer("Invalid field.", show_alert=True)
        return
    await state.set_state(AdminStates.quest_edit_value)
    await state.update_data(edit_quest_id=quest_id, edit_quest_field=field)
    title, hint = prompts[field]
    if callback.message:
        await _safe_edit(
            callback.message,
            f"{e('edit')} <b>{title} (Quest #{quest_id})</b>\n\n<blockquote>{hint}</blockquote>",
            _cancel_kb(),
        )
    await callback.answer()


@admin_router.message(AdminStates.quest_edit_value)
async def msg_admin_rr_quest_edit_value(
    message: Message, db: Database, state: FSMContext
) -> None:
    data = await state.get_data()
    quest_id = int(data["edit_quest_id"])
    field = data["edit_quest_field"]
    raw = (message.text or "").strip()

    if field == "title":
        if not raw or len(raw) > 100:
            await message.answer(
                f"{e('error')} Title must be 1–100 characters. Try again:",
                reply_markup=_cancel_kb(),
            )
            return
        await update_reward_quest(db, quest_id, title=raw)
    elif field == "target":
        if not raw.isdigit() or int(raw) <= 0:
            await message.answer(
                f"{e('error')} Enter a positive integer (e.g. <code>10</code>):",
                reply_markup=_cancel_kb(),
            )
            return
        await update_reward_quest(db, quest_id, target_count=int(raw))
    elif field == "reward":
        try:
            val = Decimal(raw.replace("$", ""))
            if not val.is_finite() or val <= 0:
                raise InvalidOperation()
        except InvalidOperation:
            await message.answer(
                f"{e('error')} Enter a positive USDT amount (e.g. <code>0.25</code>):",
                reply_markup=_cancel_kb(),
            )
            return
        await update_reward_quest(db, quest_id, reward_usdt=val)

    await state.clear()
    await _render_quest_detail(message, db, quest_id, edit=False)


# Add New Quest FSM (4 steps)
@admin_router.callback_query(F.data == "admin:rr:quest:add")
async def cb_admin_rr_quest_add(callback: CallbackQuery, state: FSMContext) -> None:
    await state.set_state(AdminStates.quest_add_title)
    if callback.message:
        await _safe_edit(
            callback.message,
            f"{e('tasks')} <b>Add Reward Quest — Step 1/4</b>\n\n"
            "<blockquote>Enter the <b>Quest Title</b> (e.g. <code>Complete 10 X Tasks</code>):</blockquote>",
            _cancel_kb(),
        )
    await callback.answer()


@admin_router.message(AdminStates.quest_add_title)
async def msg_quest_add_title(message: Message, state: FSMContext) -> None:
    title = (message.text or "").strip()
    if not title or len(title) > 100:
        await message.answer(
            f"{e('error')} Title must be 1–100 characters. Try again:",
            reply_markup=_cancel_kb(),
        )
        return
    await state.update_data(new_quest_title=title)
    await state.set_state(AdminStates.quest_add_platform)
    await message.answer(
        f"{e('tasks')} <b>Add Reward Quest — Step 2/4</b>\n\n"
        "<blockquote>Choose the <b>Platform Filter</b> for this quest:</blockquote>",
        reply_markup=InlineKeyboardMarkup(
            inline_keyboard=[
                [
                    btn("Any Task", callback_data="admin:rr:quest:addplat:any", style="primary"),
                    btn("X (Twitter)", callback_data="admin:rr:quest:addplat:twitter", style="primary"),
                ],
                [
                    btn("Telegram", callback_data="admin:rr:quest:addplat:telegram", style="primary"),
                    btn("TikTok", callback_data="admin:rr:quest:addplat:tiktok", style="primary"),
                ],
                [btn("Cancel", callback_data="admin_cancel", style="danger", emoji_key="back")],
            ]
        ),
    )


@admin_router.callback_query(
    AdminStates.quest_add_platform, F.data.startswith("admin:rr:quest:addplat:")
)
async def cb_quest_add_platform(callback: CallbackQuery, state: FSMContext) -> None:
    pf = callback.data.split(":")[-1].lower()
    if pf not in PLATFORM_LABELS:
        await callback.answer("Invalid platform.", show_alert=True)
        return
    await state.update_data(new_quest_platform=pf)
    await state.set_state(AdminStates.quest_add_target)
    if callback.message:
        await _safe_edit(
            callback.message,
            f"{e('tasks')} <b>Add Reward Quest — Step 3/4</b>\n\n"
            f"<blockquote>Platform: <b>{PLATFORM_LABELS[pf]}</b>\n"
            f"Enter <b>Target Task Count (N)</b> (positive integer, e.g. <code>10</code>):</blockquote>",
            _cancel_kb(),
        )
    await callback.answer()


@admin_router.message(AdminStates.quest_add_target)
async def msg_quest_add_target(message: Message, state: FSMContext) -> None:
    raw = (message.text or "").strip()
    if not raw.isdigit() or int(raw) <= 0:
        await message.answer(
            f"{e('error')} Enter a positive integer (e.g. <code>10</code>):",
            reply_markup=_cancel_kb(),
        )
        return
    await state.update_data(new_quest_target=int(raw))
    await state.set_state(AdminStates.quest_add_reward)
    await message.answer(
        f"{e('usdt')} <b>Add Reward Quest — Step 4/4</b>\n\n"
        "<blockquote>Enter <b>Reward in USDT</b> (<code>&gt; 0</code>, e.g. <code>0.25</code>):</blockquote>",
        reply_markup=_cancel_kb(),
    )


@admin_router.message(AdminStates.quest_add_reward)
async def msg_quest_add_reward(
    message: Message, db: Database, state: FSMContext
) -> None:
    raw = (message.text or "").strip().replace("$", "")
    try:
        reward = Decimal(raw)
        if not reward.is_finite() or reward <= 0:
            raise InvalidOperation()
    except InvalidOperation:
        await message.answer(
            f"{e('error')} Enter a positive USDT amount (e.g. <code>0.25</code>):",
            reply_markup=_cancel_kb(),
        )
        return

    data = await state.get_data()
    quest = await create_reward_quest(
        db=db,
        title=data["new_quest_title"],
        platform_filter=data["new_quest_platform"],
        target_count=int(data["new_quest_target"]),
        reward_usdt=reward,
    )
    await state.clear()
    pf_label = PLATFORM_LABELS.get(quest["platform_filter"], "Any Task")
    await message.answer(
        f"{e('success')} <b>Reward Quest Created!</b>\n\n"
        f"<blockquote>"
        f"<b>#{quest['id']} {escape(quest['title'])}</b>\n"
        f"Platform: <b>{pf_label}</b>\n"
        f"Target Tasks: <code>{quest['target_count']}</code>\n"
        f"Reward: <code>${Decimal(quest['reward_usdt']):.4f} USDT</code>"
        f"</blockquote>",
        reply_markup=InlineKeyboardMarkup(
            inline_keyboard=[
                [btn("Manage Quests", callback_data="admin:rr:quests", style="success", emoji_key="tasks")],
                [btn("Back to Referral Hub", callback_data="admin:rr", style="danger", emoji_key="back")],
            ]
        ),
    )


# ==================================================================
# Phase P-1: Admin Payment Methods Settings (USDT BEP-20 & Binance UID)
# ==================================================================
async def _broadcast_payments_updated(db: Database) -> None:
    await db.invalidate_settings_cache()
    try:
        await publish_global_event("settings_updated", {"section": "payments"})
    except Exception as exc:
        logger.debug("Could not publish settings_updated(payments): %s", exc)


async def _render_payment_methods_menu(
    target_msg: Message, db: Database, edit: bool = True
) -> None:
    s = await db.get_all_settings()
    pm = get_payment_methods_config(s)
    uid_cfg = pm["binance_uid"]
    bep_cfg = pm["bep20"]

    uid_fee_str = format_fee_summary(uid_cfg["fee_type"], uid_cfg["fee_value"])
    bep_fee_str = format_fee_summary(bep_cfg["fee_type"], bep_cfg["fee_value"])

    text = (
        f"{e('withdraw')} <b>Payment Methods Configuration</b>\n\n"
        f"<blockquote>"
        f"{e('usdt')} <b>Binance Pay (UID)</b> — <b>{'ON' if uid_cfg['enabled'] else 'OFF'}</b>\n"
        f"• Min Withdraw: <code>${uid_cfg['min_withdraw']:.2f} USDT</code>\n"
        f"• Fee: <code>{uid_fee_str}</code> (Type: <code>{uid_cfg['fee_type'].upper()}</code>)\n\n"
        f"{e('bsc')} <b>USDT (BEP-20)</b> — <b>{'ON' if bep_cfg['enabled'] else 'OFF'}</b>\n"
        f"• Min Withdraw: <code>${bep_cfg['min_withdraw']:.2f} USDT</code>\n"
        f"• Fee: <code>{bep_fee_str}</code> (Type: <code>{bep_cfg['fee_type'].upper()}</code>)"
        f"</blockquote>\n\n"
        f"Tap any control below to update live:"
    )

    markup = InlineKeyboardMarkup(
        inline_keyboard=[
            # Binance UID controls
            [
                btn(
                    f"Binance UID: {'ON' if uid_cfg['enabled'] else 'OFF'}",
                    callback_data="admin:pm:toggle:binance_uid",
                    style="success" if uid_cfg["enabled"] else "danger",
                    emoji_key="usdt",
                ),
                btn(
                    f"UID Min: ${uid_cfg['min_withdraw']:.2f}",
                    callback_data="admin:pm:edit:binance_uid:min",
                    style="primary",
                    emoji_key="edit",
                ),
            ],
            [
                btn(
                    f"UID Fee Type: {'Fixed $' if uid_cfg['fee_type'] == 'fixed' else 'Percent %'}",
                    callback_data="admin:pm:feetype:binance_uid",
                    style="primary",
                    emoji_key="refresh",
                ),
                btn(
                    f"UID Fee: {uid_cfg['fee_value']:.2f}",
                    callback_data="admin:pm:edit:binance_uid:fee",
                    style="primary",
                    emoji_key="settings",
                ),
            ],
            # BEP-20 controls
            [
                btn(
                    f"BEP-20: {'ON' if bep_cfg['enabled'] else 'OFF'}",
                    callback_data="admin:pm:toggle:bep20",
                    style="success" if bep_cfg["enabled"] else "danger",
                    emoji_key="bsc",
                ),
                btn(
                    f"BEP-20 Min: ${bep_cfg['min_withdraw']:.2f}",
                    callback_data="admin:pm:edit:bep20:min",
                    style="primary",
                    emoji_key="edit",
                ),
            ],
            [
                btn(
                    f"BEP-20 Fee Type: {'Fixed $' if bep_cfg['fee_type'] == 'fixed' else 'Percent %'}",
                    callback_data="admin:pm:feetype:bep20",
                    style="primary",
                    emoji_key="refresh",
                ),
                btn(
                    f"BEP-20 Fee: {bep_cfg['fee_value']:.2f}",
                    callback_data="admin:pm:edit:bep20:fee",
                    style="primary",
                    emoji_key="settings",
                ),
            ],
            [
                btn("Back to Settings", callback_data="admin:settings", style="primary", emoji_key="settings"),
                btn("Back to Admin", callback_data="menu:admin", style="danger", emoji_key="back"),
            ],
        ]
    )
    if edit:
        await _safe_edit(target_msg, text, markup)
    else:
        await target_msg.answer(text, reply_markup=markup, disable_web_page_preview=True)


@admin_router.callback_query(StateFilter("*"), F.data == "admin:pm")
async def cb_admin_pm_menu(
    callback: CallbackQuery, db: Database, state: FSMContext
) -> None:
    await state.clear()
    if callback.message:
        await _render_payment_methods_menu(callback.message, db, edit=True)
    await callback.answer()


@admin_router.callback_query(F.data.startswith("admin:pm:toggle:"))
async def cb_admin_pm_toggle(callback: CallbackQuery, db: Database) -> None:
    method = normalize_payment_method(callback.data.split(":")[-1])
    if method not in ("bep20", "binance_uid"):
        await callback.answer("Invalid payment method.", show_alert=True)
        return
    key = f"{method}_enabled"
    cur = (await db.get_setting(key, "true")).lower() == "true"
    new_val = "false" if cur else "true"
    await db.set_setting(key, new_val)
    await _broadcast_payments_updated(db)
    if callback.message:
        await _render_payment_methods_menu(callback.message, db, edit=True)
    label = "Binance UID" if method == "binance_uid" else "USDT (BEP-20)"
    await callback.answer(f"{label} turned {'ON' if new_val == 'true' else 'OFF'}.")


@admin_router.callback_query(F.data.startswith("admin:pm:feetype:"))
async def cb_admin_pm_feetype(callback: CallbackQuery, db: Database) -> None:
    method = normalize_payment_method(callback.data.split(":")[-1])
    if method not in ("bep20", "binance_uid"):
        await callback.answer("Invalid payment method.", show_alert=True)
        return
    key = f"{method}_fee_type"
    cur = (await db.get_setting(key, "fixed")).strip().lower()
    new_val = "percent" if cur == "fixed" else "fixed"
    await db.set_setting(key, new_val)
    await _broadcast_payments_updated(db)
    if callback.message:
        await _render_payment_methods_menu(callback.message, db, edit=True)
    await callback.answer(f"Fee type switched to {'Percent %' if new_val == 'percent' else 'Fixed $'}.")


@admin_router.callback_query(F.data.startswith("admin:pm:edit:"))
async def cb_admin_pm_edit_start(callback: CallbackQuery, state: FSMContext) -> None:
    parts = callback.data.split(":")
    method = normalize_payment_method(parts[3])
    field = parts[4]
    if method not in ("bep20", "binance_uid") or field not in ("min", "fee"):
        await callback.answer("Invalid option.", show_alert=True)
        return

    label = "Binance UID" if method == "binance_uid" else "USDT (BEP-20)"
    await state.set_state(AdminStates.pm_edit_value)
    await state.update_data(pm_method=method, pm_field=field)

    if field == "min":
        prompt = (
            f"{e('withdraw')} <b>Edit {label} Min Withdraw (USDT)</b>\n\n"
            "<blockquote>Send a positive decimal amount, e.g. <code>0.50</code> or <code>1.00</code>:</blockquote>"
        )
    else:
        prompt = (
            f"{e('settings')} <b>Edit {label} Fee Value</b>\n\n"
            "<blockquote>Send a non-negative number:\n"
            "• <code>0</code> for Free (0 Fee)\n"
            "• e.g. <code>0.30</code> for Fixed $ fee\n"
            "• e.g. <code>2</code> for 2% Percent fee</blockquote>"
        )

    if callback.message:
        await _safe_edit(callback.message, prompt, _cancel_kb("admin:pm"))
    await callback.answer()


@admin_router.message(AdminStates.pm_edit_value)
async def msg_admin_pm_edit_value(
    message: Message, db: Database, state: FSMContext
) -> None:
    data = await state.get_data()
    method = data.get("pm_method", "bep20")
    field = data.get("pm_field", "min")
    raw = (message.text or "").strip().replace("$", "").replace("%", "")

    try:
        val = Decimal(raw)
        if not val.is_finite():
            raise InvalidOperation()
    except InvalidOperation:
        await message.answer(
            f"{e('error')} Invalid number. Please send a valid decimal:",
            reply_markup=_cancel_kb("admin:pm"),
        )
        return

    if field == "min":
        if val <= 0:
            await message.answer(
                f"{e('error')} Min withdrawal must be greater than <code>0</code>:",
                reply_markup=_cancel_kb("admin:pm"),
            )
            return
        await db.set_setting(f"{method}_min_withdraw", f"{val:.2f}")
    else:
        fee_type = (await db.get_setting(f"{method}_fee_type", "fixed")).strip().lower()
        if val < 0 or (fee_type == "percent" and val > 50):
            hint = "between <code>0</code> and <code>50</code>" if fee_type == "percent" else "<code>&gt;= 0</code>"
            await message.answer(
                f"{e('error')} Invalid fee value. Must be {hint}:",
                reply_markup=_cancel_kb("admin:pm"),
            )
            return
        await db.set_setting(f"{method}_fee_value", f"{val:.4f}".rstrip("0").rstrip(".") or "0")

    await _broadcast_payments_updated(db)
    await state.clear()
    await _render_payment_methods_menu(message, db, edit=False)


# ==================================================================
# Phase A-2: Admin AdsGram Monetization Hub
# ==================================================================
async def _broadcast_ads_updated(db: Database) -> None:
    await db.invalidate_settings_cache()
    try:
        await publish_global_event("settings_updated", {"section": "ads"})
    except Exception as exc:
        logger.debug("Could not publish settings_updated(ads): %s", exc)


async def _render_ads_hub(
    target_msg: Message, db: Database, edit: bool = True
) -> None:
    settings = await db.get_all_settings()
    cfg = get_ads_config(settings)
    try:
        stats = await db.get_ads_stats_summary()
    except Exception as exc:
        logger.warning("Could not fetch get_ads_stats_summary: %s", exc)
        stats = {
            "today": {
                "total_views": 0,
                "total_payout_usdt": 0.0,
                "by_type": {
                    "rewarded": {"views": 0, "payout_usdt": 0.0},
                    "task": {"views": 0, "payout_usdt": 0.0},
                    "interstitial": {"views": 0, "payout_usdt": 0.0},
                },
            },
            "all_time": {
                "total_views": 0,
                "total_payout_usdt": 0.0,
                "by_type": {
                    "rewarded": {"views": 0, "payout_usdt": 0.0},
                    "task": {"views": 0, "payout_usdt": 0.0},
                    "interstitial": {"views": 0, "payout_usdt": 0.0},
                },
            },
        }

    master_on = cfg["enabled"]
    comm_on = cfg["commission_enabled"]
    miniapp_fj_on = settings.get("miniapp_force_join_enabled", "true").lower() == "true"
    r_cfg = cfg["rewarded"]
    t_cfg = cfg["task"]
    i_cfg = cfg["interstitial"]

    secret_status = (
        f"{e('verified')} <b>Configured ✓</b>"
        if config.adsgram_webhook_secret
        else f"{e('warning')} <b>⚠️ Missing ADSGRAM_WEBHOOK_SECRET</b>"
    )

    today_by = stats.get("today", {}).get("by_type", {})
    r_today = today_by.get("rewarded", {"views": 0, "payout_usdt": 0.0})
    t_today = today_by.get("task", {"views": 0, "payout_usdt": 0.0})
    i_today = today_by.get("interstitial", {"views": 0, "payout_usdt": 0.0})
    today_total = Decimal(str(stats.get("today", {}).get("total_payout_usdt", 0)))
    all_time_total = Decimal(str(stats.get("all_time", {}).get("total_payout_usdt", 0)))

    r_block = escape(r_cfg["block_id"]) if r_cfg["block_id"] else "Not Set"
    t_block = escape(t_cfg["block_id"]) if t_cfg["block_id"] else "Not Set"
    i_block = escape(i_cfg["block_id"]) if i_cfg["block_id"] else "Not Set"

    text = (
        f"{e('fire')} <b>AdsGram Monetization Hub</b>\n\n"
        f"<blockquote>"
        f"{e('shield')} <b>Master Status:</b> <b>{'ON' if master_on else 'OFF'}</b>\n"
        f"{e('lock')} <b>S2S Secret Status:</b> {secret_status}\n"
        f"{e('gift')} <b>Ad Referral Commission:</b> <b>{'ON' if comm_on else 'OFF'}</b>\n"
        f"{e('channel')} <b>Mini App Force-Join:</b> <b>{'ON' if miniapp_fj_on else 'OFF'}</b> "
        f"— <i>turn OFF during AdsGram moderation review so reviewers can access directly</i>"
        f"</blockquote>\n\n"
        f"<b>Format Summary:</b>\n"
        f"<blockquote>"
        f"• <b>Rewarded Video:</b> <b>{'ON' if r_cfg['enabled'] else 'OFF'}</b> | "
        f"Block: <code>{r_block}</code> | <code>${r_cfg['payout']:.4f}</code> | "
        f"<code>{r_cfg['daily_limit']}/day</code> | <code>{r_cfg['cooldown_sec']}s CD</code>\n"
        f"• <b>AdsGram Tasks:</b> <b>{'ON' if t_cfg['enabled'] else 'OFF'}</b> | "
        f"Block: <code>{t_block}</code> | <code>${t_cfg['payout']:.4f}</code> | "
        f"<code>{t_cfg['daily_limit']}/day</code>\n"
        f"• <b>Interstitial Ads:</b> <b>{'ON' if i_cfg['enabled'] else 'OFF'}</b> | "
        f"Block: <code>{i_block}</code> | Every <code>{i_cfg['every_n_tasks']}</code> tasks | "
        f"<code>{i_cfg['cooldown_sec']}s CD</code>"
        f"</blockquote>\n\n"
        f"{e('chart')} <b>Today's Live Stats (UTC):</b>\n"
        f"<blockquote>"
        f"• <b>Rewarded Views:</b> <b>{int(r_today.get('views', 0))}</b> "
        f"(<code>${Decimal(str(r_today.get('payout_usdt', 0))):.4f}</code> paid)\n"
        f"• <b>Sponsored Tasks:</b> <b>{int(t_today.get('views', 0))}</b> "
        f"(<code>${Decimal(str(t_today.get('payout_usdt', 0))):.4f}</code> paid)\n"
        f"• <b>Interstitial Views:</b> <b>{int(i_today.get('views', 0))}</b> "
        f"(<code>$0.0000</code> cost)\n"
        f"• <b>Total Ad Payout Today:</b> <code>${today_total:.4f}</code> | "
        f"<b>All-Time:</b> <code>${all_time_total:.4f}</code>"
        f"</blockquote>"
    )

    markup = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                btn(
                    f"Master Ads: {'ON' if master_on else 'OFF'}",
                    callback_data="admin:ads:toggle:master",
                    style="success" if master_on else "danger",
                    emoji_key="shield",
                ),
                btn(
                    f"Ad Commission: {'ON' if comm_on else 'OFF'}",
                    callback_data="admin:ads:toggle:commission",
                    style="success" if comm_on else "danger",
                    emoji_key="gift",
                ),
            ],
            [
                btn(
                    f"Mini App Force-Join: {'ON' if miniapp_fj_on else 'OFF'}",
                    callback_data="admin:ads:toggle:miniapp_fj",
                    style="success" if miniapp_fj_on else "danger",
                    emoji_key="channel",
                ),
            ],
            [
                btn(
                    "Rewarded Video Settings",
                    callback_data="admin:ads:rewarded",
                    style="primary",
                    emoji_key="fire",
                ),
                btn(
                    "AdsGram Task Settings",
                    callback_data="admin:ads:task",
                    style="primary",
                    emoji_key="tasks",
                ),
            ],
            [
                btn(
                    "Interstitial Settings",
                    callback_data="admin:ads:interstitial",
                    style="primary",
                    emoji_key="clock",
                ),
                btn(
                    "S2S Callback URLs",
                    callback_data="admin:ads:s2s",
                    style="primary",
                    emoji_key="link",
                ),
            ],
            [
                btn(
                    "Refresh Stats",
                    callback_data="admin:ads:refresh",
                    style="success",
                    emoji_key="refresh",
                ),
                btn(
                    "Back to Admin",
                    callback_data="menu:admin",
                    style="danger",
                    emoji_key="back",
                ),
            ],
        ]
    )
    if edit:
        await _safe_edit(target_msg, text, markup)
    else:
        await target_msg.answer(text, reply_markup=markup, disable_web_page_preview=True)


async def _render_ads_rewarded_menu(
    target_msg: Message, db: Database, edit: bool = True
) -> None:
    cfg = get_ads_config(await db.get_all_settings())["rewarded"]
    block_display = escape(cfg["block_id"]) if cfg["block_id"] else "Not Set"
    text = (
        f"{e('fire')} <b>Rewarded Video Settings</b>\n\n"
        f"<blockquote>"
        f"• <b>Status:</b> <b>{'ON' if cfg['enabled'] else 'OFF'}</b>\n"
        f"• <b>Block ID:</b> <code>{block_display}</code>\n"
        f"• <b>Payout per View:</b> <code>${cfg['payout']:.4f} USDT</code>\n"
        f"• <b>Daily Limit:</b> <code>{cfg['daily_limit']}</code> views / UTC day\n"
        f"• <b>Cooldown:</b> <code>{cfg['cooldown_sec']}s</code> between views"
        f"</blockquote>\n\n"
        f"Choose a setting to update:"
    )
    markup = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                btn(
                    f"Status: {'ON' if cfg['enabled'] else 'OFF'}",
                    callback_data="admin:ads:toggle:rewarded",
                    style="success" if cfg["enabled"] else "danger",
                    emoji_key="verified" if cfg["enabled"] else "banned",
                ),
                btn(
                    "Edit Block ID",
                    callback_data="admin:ads:fsm:rewarded:block_id",
                    style="primary",
                    emoji_key="edit",
                ),
            ],
            [
                btn(
                    f"Edit Payout (${cfg['payout']:.4f})",
                    callback_data="admin:ads:pick:rewarded:payout",
                    style="primary",
                    emoji_key="usdt",
                ),
                btn(
                    f"Edit Daily Limit ({cfg['daily_limit']})",
                    callback_data="admin:ads:pick:rewarded:limit",
                    style="primary",
                    emoji_key="chart",
                ),
            ],
            [
                btn(
                    f"Edit Cooldown ({cfg['cooldown_sec']}s)",
                    callback_data="admin:ads:pick:rewarded:cooldown",
                    style="primary",
                    emoji_key="clock",
                ),
            ],
            [
                btn(
                    "Back to AdsGram Hub",
                    callback_data="admin:ads",
                    style="danger",
                    emoji_key="back",
                ),
            ],
        ]
    )
    if edit:
        await _safe_edit(target_msg, text, markup)
    else:
        await target_msg.answer(text, reply_markup=markup, disable_web_page_preview=True)


async def _render_ads_task_menu(
    target_msg: Message, db: Database, edit: bool = True
) -> None:
    cfg = get_ads_config(await db.get_all_settings())["task"]
    block_display = escape(cfg["block_id"]) if cfg["block_id"] else "Not Set"
    text = (
        f"{e('tasks')} <b>AdsGram Task Settings</b>\n\n"
        f"<blockquote>"
        f"• <b>Status:</b> <b>{'ON' if cfg['enabled'] else 'OFF'}</b>\n"
        f"• <b>Block ID:</b> <code>{block_display}</code>\n"
        f"• <b>Payout per Task:</b> <code>${cfg['payout']:.4f} USDT</code>\n"
        f"• <b>Daily Limit:</b> <code>{cfg['daily_limit']}</code> tasks / UTC day"
        f"</blockquote>\n\n"
        f"Choose a setting to update:"
    )
    markup = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                btn(
                    f"Status: {'ON' if cfg['enabled'] else 'OFF'}",
                    callback_data="admin:ads:toggle:task",
                    style="success" if cfg["enabled"] else "danger",
                    emoji_key="verified" if cfg["enabled"] else "banned",
                ),
                btn(
                    "Edit Block ID",
                    callback_data="admin:ads:fsm:task:block_id",
                    style="primary",
                    emoji_key="edit",
                ),
            ],
            [
                btn(
                    f"Edit Payout (${cfg['payout']:.4f})",
                    callback_data="admin:ads:pick:task:payout",
                    style="primary",
                    emoji_key="usdt",
                ),
                btn(
                    f"Edit Daily Limit ({cfg['daily_limit']})",
                    callback_data="admin:ads:pick:task:limit",
                    style="primary",
                    emoji_key="chart",
                ),
            ],
            [
                btn(
                    "Back to AdsGram Hub",
                    callback_data="admin:ads",
                    style="danger",
                    emoji_key="back",
                ),
            ],
        ]
    )
    if edit:
        await _safe_edit(target_msg, text, markup)
    else:
        await target_msg.answer(text, reply_markup=markup, disable_web_page_preview=True)


async def _render_ads_interstitial_menu(
    target_msg: Message, db: Database, edit: bool = True
) -> None:
    cfg = get_ads_config(await db.get_all_settings())["interstitial"]
    block_display = escape(cfg["block_id"]) if cfg["block_id"] else "Not Set"
    text = (
        f"{e('clock')} <b>Interstitial Ad Settings</b>\n\n"
        f"<blockquote>"
        f"• <b>Status:</b> <b>{'ON' if cfg['enabled'] else 'OFF'}</b>\n"
        f"• <b>Block ID:</b> <code>{block_display}</code>\n"
        f"• <b>Show Every N Tasks:</b> Every <code>{cfg['every_n_tasks']}</code> completed tasks\n"
        f"• <b>Cooldown:</b> <code>{cfg['cooldown_sec']}s</code> between interstitials"
        f"</blockquote>\n\n"
        f"Choose a setting to update:"
    )
    markup = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                btn(
                    f"Status: {'ON' if cfg['enabled'] else 'OFF'}",
                    callback_data="admin:ads:toggle:interstitial",
                    style="success" if cfg["enabled"] else "danger",
                    emoji_key="verified" if cfg["enabled"] else "banned",
                ),
                btn(
                    "Edit Block ID",
                    callback_data="admin:ads:fsm:interstitial:block_id",
                    style="primary",
                    emoji_key="edit",
                ),
            ],
            [
                btn(
                    f"Show Every N Tasks ({cfg['every_n_tasks']})",
                    callback_data="admin:ads:pick:interstitial:every",
                    style="primary",
                    emoji_key="tasks",
                ),
                btn(
                    f"Edit Cooldown ({cfg['cooldown_sec']}s)",
                    callback_data="admin:ads:pick:interstitial:cooldown",
                    style="primary",
                    emoji_key="clock",
                ),
            ],
            [
                btn(
                    "Back to AdsGram Hub",
                    callback_data="admin:ads",
                    style="danger",
                    emoji_key="back",
                ),
            ],
        ]
    )
    if edit:
        await _safe_edit(target_msg, text, markup)
    else:
        await target_msg.answer(text, reply_markup=markup, disable_web_page_preview=True)


async def _render_ads_section(
    target_msg: Message, db: Database, section: str, edit: bool = True
) -> None:
    if section == "rewarded":
        await _render_ads_rewarded_menu(target_msg, db, edit=edit)
    elif section == "task":
        await _render_ads_task_menu(target_msg, db, edit=edit)
    elif section == "interstitial":
        await _render_ads_interstitial_menu(target_msg, db, edit=edit)
    else:
        await _render_ads_hub(target_msg, db, edit=edit)


async def _render_ads_s2s_menu(target_msg: Message, edit: bool = True) -> None:
    base_url = (
        config.webhook_url
        or os.getenv("MINIAPP_URL", "").strip().rstrip("/")
        or "https://YOUR-BACKEND-DOMAIN"
    ).rstrip("/")
    secret = config.adsgram_webhook_secret
    has_secret = bool(secret)
    secret_display = secret if has_secret else "<SET_ADSGRAM_WEBHOOK_SECRET>"

    reward_url = f"{base_url}/api/webhooks/adsgram/reward?userid=[userId]&secret={secret_display}"
    task_url = f"{base_url}/api/webhooks/adsgram/task?userid=[userId]&secret={secret_display}"

    warning_block = (
        f"\n\n{e('warning')} <b>Warning:</b> <code>ADSGRAM_WEBHOOK_SECRET</code> is not set in your "
        f"environment yet. S2S callbacks will return HTTP 503 until configured."
        if not has_secret
        else ""
    )

    text = (
        f"{e('link')} <b>AdsGram S2S Callback URLs</b>\n\n"
        f"<b>Rewarded Video S2S URL:</b>\n"
        f"<blockquote><code>{escape(reward_url)}</code></blockquote>\n\n"
        f"<b>AdsGram Task S2S URL:</b>\n"
        f"<blockquote><code>{escape(task_url)}</code></blockquote>\n\n"
        f"{e('shield')} <b>Important:</b> Keep <code>[userId]</code> literal when pasting into the "
        f"AdsGram Publisher Dashboard — AdsGram automatically replaces it with each user's Telegram ID."
        f"{warning_block}"
    )

    rows: list[list[Any]] = []
    if has_secret:
        rows.append(
            [
                btn(
                    "Copy Rewarded S2S URL",
                    copy_text=reward_url,
                    style="success",
                    emoji_key="copy",
                )
            ]
        )
        rows.append(
            [
                btn(
                    "Copy Task S2S URL",
                    copy_text=task_url,
                    style="success",
                    emoji_key="copy",
                )
            ]
        )
    rows.append(
        [
            btn(
                "Back to AdsGram Hub",
                callback_data="admin:ads",
                style="danger",
                emoji_key="back",
            )
        ]
    )

    markup = InlineKeyboardMarkup(inline_keyboard=rows)
    if edit:
        await _safe_edit(target_msg, text, markup)
    else:
        await target_msg.answer(text, reply_markup=markup, disable_web_page_preview=True)


@admin_router.callback_query(StateFilter("*"), F.data.in_({"admin:ads", "admin:ads:refresh"}))
async def cb_admin_ads_hub(
    callback: CallbackQuery, db: Database, state: FSMContext
) -> None:
    await state.clear()
    if callback.message:
        await _render_ads_hub(callback.message, db, edit=True)
    await callback.answer("Stats refreshed." if callback.data == "admin:ads:refresh" else None)


@admin_router.callback_query(StateFilter("*"), F.data == "admin:ads:rewarded")
async def cb_admin_ads_rewarded(
    callback: CallbackQuery, db: Database, state: FSMContext
) -> None:
    await state.clear()
    if callback.message:
        await _render_ads_rewarded_menu(callback.message, db, edit=True)
    await callback.answer()


@admin_router.callback_query(StateFilter("*"), F.data == "admin:ads:task")
async def cb_admin_ads_task(
    callback: CallbackQuery, db: Database, state: FSMContext
) -> None:
    await state.clear()
    if callback.message:
        await _render_ads_task_menu(callback.message, db, edit=True)
    await callback.answer()


@admin_router.callback_query(StateFilter("*"), F.data == "admin:ads:interstitial")
async def cb_admin_ads_interstitial(
    callback: CallbackQuery, db: Database, state: FSMContext
) -> None:
    await state.clear()
    if callback.message:
        await _render_ads_interstitial_menu(callback.message, db, edit=True)
    await callback.answer()


@admin_router.callback_query(StateFilter("*"), F.data == "admin:ads:s2s")
async def cb_admin_ads_s2s(
    callback: CallbackQuery, state: FSMContext
) -> None:
    await state.clear()
    if callback.message:
        await _render_ads_s2s_menu(callback.message, edit=True)
    await callback.answer()


_ADS_TOGGLE_MAP: dict[str, tuple[str, str, str, str]] = {
    # target -> (setting_key, default, label, return_section)
    "master": ("ads_enabled", "true", "Master Ads", "hub"),
    "commission": ("ads_commission_enabled", "false", "Ad Commission", "hub"),
    "miniapp_fj": ("miniapp_force_join_enabled", "true", "Mini App Force-Join", "hub"),
    "rewarded": ("ads_rewarded_enabled", "true", "Rewarded Video", "rewarded"),
    "task": ("ads_task_enabled", "true", "AdsGram Tasks", "task"),
    "interstitial": ("ads_interstitial_enabled", "true", "Interstitial Ads", "interstitial"),
}


@admin_router.callback_query(F.data.startswith("admin:ads:toggle:"))
async def cb_admin_ads_toggle(callback: CallbackQuery, db: Database) -> None:
    target = callback.data.split(":")[-1]
    meta = _ADS_TOGGLE_MAP.get(target)
    if not meta:
        await callback.answer("Invalid toggle.", show_alert=True)
        return
    key, default_val, label, section = meta
    cur = (await db.get_setting(key, default_val)).lower() == "true"
    new_val = "false" if cur else "true"
    await db.set_setting(key, new_val)
    if target == "miniapp_fj":
        await db.invalidate_settings_cache()
        await publish_global_event("settings_updated", {"section": "gates"})
    else:
        await _broadcast_ads_updated(db)
    if callback.message:
        await _render_ads_section(callback.message, db, section, edit=True)
    await callback.answer(f"{label} turned {'ON' if new_val == 'true' else 'OFF'}.")


_ADS_PRESETS: dict[tuple[str, str], dict[str, Any]] = {
    ("rewarded", "payout"): {
        "title": "Rewarded Video Payout (USDT)",
        "key": "ads_rewarded_payout",
        "presets": [("0.0003", "$0.0003"), ("0.0005", "$0.0005"), ("0.0010", "$0.0010"), ("0.0020", "$0.0020")],
        "custom_label": "Custom $",
    },
    ("rewarded", "limit"): {
        "title": "Rewarded Video Daily Limit",
        "key": "ads_rewarded_daily_limit",
        "presets": [("5", "5"), ("10", "10"), ("15", "15"), ("25", "25"), ("50", "50")],
        "custom_label": "Custom",
    },
    ("rewarded", "cooldown"): {
        "title": "Rewarded Video Cooldown (seconds)",
        "key": "ads_rewarded_cooldown_sec",
        "presets": [("30", "30s"), ("60", "60s"), ("120", "120s"), ("300", "300s")],
        "custom_label": "Custom",
    },
    ("task", "payout"): {
        "title": "AdsGram Task Payout (USDT)",
        "key": "ads_task_payout",
        "presets": [("0.0005", "$0.0005"), ("0.0010", "$0.0010"), ("0.0020", "$0.0020"), ("0.0050", "$0.0050")],
        "custom_label": "Custom $",
    },
    ("task", "limit"): {
        "title": "AdsGram Task Daily Limit",
        "key": "ads_task_daily_limit",
        "presets": [("10", "10"), ("20", "20"), ("30", "30"), ("50", "50")],
        "custom_label": "Custom",
    },
    ("interstitial", "every"): {
        "title": "Interstitial Frequency (Every N Tasks)",
        "key": "ads_interstitial_every_n_tasks",
        "presets": [("1", "1"), ("2", "2"), ("3", "3"), ("5", "5"), ("10", "10")],
        "custom_label": "Custom",
    },
    ("interstitial", "cooldown"): {
        "title": "Interstitial Cooldown (seconds)",
        "key": "ads_interstitial_cooldown_sec",
        "presets": [("180", "180s"), ("300", "300s"), ("600", "600s"), ("900", "900s")],
        "custom_label": "Custom",
    },
}


@admin_router.callback_query(StateFilter("*"), F.data.startswith("admin:ads:pick:"))
async def cb_admin_ads_pick(
    callback: CallbackQuery, db: Database, state: FSMContext
) -> None:
    await state.clear()
    parts = callback.data.split(":")
    if len(parts) < 5:
        await callback.answer("Invalid option.", show_alert=True)
        return
    section, field = parts[3], parts[4]
    meta = _ADS_PRESETS.get((section, field))
    if not meta:
        await callback.answer("Invalid setting.", show_alert=True)
        return

    cur_val = await db.get_setting(meta["key"], "")
    text = (
        f"{e('settings')} <b>{meta['title']}</b>\n\n"
        f"<blockquote>Current value: <code>{escape(str(cur_val))}</code></blockquote>\n\n"
        f"Select a quick preset or tap <b>{meta['custom_label']}</b> to enter a custom value:"
    )

    preset_buttons = [
        btn(
            label,
            callback_data=f"admin:ads:set:{section}:{field}:{val}",
            style="primary",
        )
        for val, label in meta["presets"]
    ]
    rows: list[list[Any]] = []
    # Arrange presets cleanly in rows of 2 or 3
    per_row = 3 if len(preset_buttons) >= 5 else 2
    for idx in range(0, len(preset_buttons), per_row):
        rows.append(preset_buttons[idx : idx + per_row])
    rows.append(
        [
            btn(
                meta["custom_label"],
                callback_data=f"admin:ads:fsm:{section}:{field}",
                style="success",
                emoji_key="edit",
            )
        ]
    )
    rows.append(
        [
            btn(
                "Back",
                callback_data=f"admin:ads:{section}",
                style="danger",
                emoji_key="back",
            )
        ]
    )

    if callback.message:
        await _safe_edit(callback.message, text, InlineKeyboardMarkup(inline_keyboard=rows))
    await callback.answer()


@admin_router.callback_query(F.data.startswith("admin:ads:set:"))
async def cb_admin_ads_set_preset(callback: CallbackQuery, db: Database) -> None:
    parts = callback.data.split(":")
    if len(parts) < 6:
        await callback.answer("Invalid preset.", show_alert=True)
        return
    section, field, val = parts[3], parts[4], parts[5]
    meta = _ADS_PRESETS.get((section, field))
    if not meta:
        await callback.answer("Invalid setting.", show_alert=True)
        return

    await db.set_setting(meta["key"], val)
    await _broadcast_ads_updated(db)
    if callback.message:
        await _render_ads_section(callback.message, db, section, edit=True)
    await callback.answer(f"Updated to {val}.")


@admin_router.callback_query(StateFilter("*"), F.data.startswith("admin:ads:fsm:"))
async def cb_admin_ads_fsm_start(callback: CallbackQuery, state: FSMContext) -> None:
    parts = callback.data.split(":")
    if len(parts) < 5:
        await callback.answer("Invalid option.", show_alert=True)
        return
    section, field = parts[3], parts[4]
    if section not in ("rewarded", "task", "interstitial") or field not in (
        "block_id",
        "payout",
        "limit",
        "cooldown",
        "every",
    ):
        await callback.answer("Invalid setting.", show_alert=True)
        return

    await state.set_state(AdminStates.ads_edit_value)
    await state.update_data(ads_section=section, ads_field=field)

    if field == "block_id":
        example = (
            "<code>12345</code>"
            if section == "rewarded"
            else ("<code>task-12345</code>" if section == "task" else "<code>int-12345</code>")
        )
        prompt = (
            f"{e('edit')} <b>Edit {section.title()} Block ID</b>\n\n"
            f"<blockquote>Send the AdsGram Block ID (e.g. {example}), "
            f"or send <code>clear</code> to reset it to empty:</blockquote>"
        )
    elif field == "payout":
        prompt = (
            f"{e('usdt')} <b>Edit {section.title()} Payout (USDT)</b>\n\n"
            f"<blockquote>Send a decimal value between <code>0</code> and <code>1.0</code> "
            f"(e.g. <code>0.0005</code> or <code>0.0010</code>):</blockquote>"
        )
    elif field == "limit":
        prompt = (
            f"{e('chart')} <b>Edit {section.title()} Daily Limit</b>\n\n"
            f"<blockquote>Send a positive integer (e.g. <code>15</code> or <code>20</code>):</blockquote>"
        )
    elif field == "every":
        prompt = (
            f"{e('tasks')} <b>Edit Interstitial Frequency (Every N Tasks)</b>\n\n"
            f"<blockquote>Send a positive integer (e.g. <code>3</code>):</blockquote>"
        )
    else:
        min_cd = 60 if section == "interstitial" else 0
        prompt = (
            f"{e('clock')} <b>Edit {section.title()} Cooldown (seconds)</b>\n\n"
            f"<blockquote>Send an integer <code>&gt;= {min_cd}</code> "
            f"(e.g. <code>{'600' if section == 'interstitial' else '60'}</code>):</blockquote>"
        )

    if callback.message:
        await _safe_edit(callback.message, prompt, _cancel_kb())
    await callback.answer()


@admin_router.message(AdminStates.ads_edit_value)
async def msg_admin_ads_edit_value(
    message: Message, db: Database, state: FSMContext
) -> None:
    data = await state.get_data()
    section = str(data.get("ads_section") or "hub")
    field = str(data.get("ads_field") or "")
    raw = (message.text or "").strip()

    if field == "block_id":
        setting_key = f"ads_{section}_block_id"
        new_val = "" if raw.lower() == "clear" else raw
        await db.set_setting(setting_key, new_val)
        await _broadcast_ads_updated(db)
        await state.clear()
        await _render_ads_section(message, db, section, edit=False)
        return

    if field == "payout":
        cleaned = raw.replace("$", "").strip()
        try:
            val = Decimal(cleaned)
            if not val.is_finite() or val < Decimal("0") or val > Decimal("1.0"):
                raise InvalidOperation()
        except InvalidOperation:
            await message.answer(
                f"{e('error')} Invalid payout. Send a decimal between <code>0</code> and <code>1.0</code>:",
                reply_markup=_cancel_kb(),
            )
            return
        setting_key = f"ads_{section}_payout"
        await db.set_setting(setting_key, f"{val:.4f}")
        await _broadcast_ads_updated(db)
        await state.clear()
        await _render_ads_section(message, db, section, edit=False)
        return

    if field in ("limit", "every"):
        if not raw.isdigit() or int(raw) <= 0:
            await message.answer(
                f"{e('error')} Please enter a positive whole number (e.g. <code>10</code>):",
                reply_markup=_cancel_kb(),
            )
            return
        setting_key = (
            "ads_interstitial_every_n_tasks"
            if field == "every"
            else f"ads_{section}_daily_limit"
        )
        await db.set_setting(setting_key, str(int(raw)))
        await _broadcast_ads_updated(db)
        await state.clear()
        await _render_ads_section(message, db, section, edit=False)
        return

    if field == "cooldown":
        cleaned = raw.lower().rstrip("s").strip()
        min_cd = 60 if section == "interstitial" else 0
        if not cleaned.isdigit() or int(cleaned) < min_cd:
            await message.answer(
                f"{e('error')} Invalid cooldown. Send a whole number <code>&gt;= {min_cd}</code>:",
                reply_markup=_cancel_kb(),
            )
            return
        setting_key = f"ads_{section}_cooldown_sec"
        await db.set_setting(setting_key, str(int(cleaned)))
        await _broadcast_ads_updated(db)
        await state.clear()
        await _render_ads_section(message, db, section, edit=False)
        return

    await state.clear()
    await _render_ads_hub(message, db, edit=False)


# ------------------------------------------------------------------
# Phase N-1: Daily Streak & TM Token Admin Hub
# ------------------------------------------------------------------
async def _broadcast_streak_updated(db: Database) -> None:
    await db.invalidate_settings_cache()
    try:
        await publish_global_event("settings_updated", {"section": "streak"})
    except Exception as exc:
        logger.debug("Could not broadcast settings_updated (streak): %s", exc)


async def _render_streak_hub(
    target_msg: Message, db: Database, edit: bool = True
) -> None:
    from streak_service import (
        REQUIREMENT_LABELS,
        get_local_today,
        get_streak_config,
    )

    s = await db.get_all_settings()
    cfg = get_streak_config(s)
    today = get_local_today(cfg["timezone"])
    stats = await db.get_streak_admin_stats(today)

    req_label = REQUIREMENT_LABELS.get(cfg["requirement_type"], cfg["requirement_type"])
    req_line = (
        req_label
        if cfg["requirement_type"] == "none"
        else f"{req_label} (<b>{cfg['requirement_count']}</b>)"
    )

    text = (
        f"{e('sparkles')} <b>Daily Streak &amp; TM Token Hub</b>\n\n"
        f"<blockquote>"
        f"🔥 <b>Today's Check-Ins:</b> <code>{stats['checkins_today']}</code>\n"
        f"🪙 <b>TM Paid (24h):</b> <code>{stats['tm_paid_today']:g} TM</code>\n"
        f"🏦 <b>All-Time TM Distributed:</b> <code>{stats['tm_all_time']:g} TM</code>\n"
        f"🏆 <b>Longest Active Streak:</b> <code>{stats['longest_active_streak']} Days</code> "
        f"(Best: <code>{stats['all_time_best_streak']}d</code>)\n\n"
        f"⚙️ <b>Status:</b> <b>{'ON' if cfg['enabled'] else 'OFF'}</b>\n"
        f"🎯 <b>Requirement:</b> {req_line}\n"
        f"🎁 <b>7-Day TM Rewards:</b> <code>{cfg['rewards_csv']}</code>\n"
        f"⏰ <b>Daily Reminder:</b> <b>{'ON' if cfg['reminder_enabled'] else 'OFF'}</b> "
        f"at <code>{escape(cfg['reminder_time'])}</code> (<code>{escape(cfg['timezone'])}</code>)"
        f"</blockquote>"
    )

    markup = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                btn(
                    f"Streak: {'ON' if cfg['enabled'] else 'OFF'}",
                    callback_data="admin:streak:toggle:enabled",
                    style="success" if cfg["enabled"] else "danger",
                    emoji_key="fire",
                ),
                btn(
                    f"{cfg['reminder_time']} Reminder: {'ON' if cfg['reminder_enabled'] else 'OFF'}",
                    callback_data="admin:streak:toggle:reminder",
                    style="success" if cfg["reminder_enabled"] else "danger",
                    emoji_key="bell",
                ),
            ],
            [
                btn(
                    "Requirement Mode",
                    callback_data="admin:streak:req_mode",
                    style="primary",
                    emoji_key="tasks",
                ),
                btn(
                    f"Req Count ({cfg['requirement_count']})",
                    callback_data="admin:streak:req_count",
                    style="primary",
                    emoji_key="settings",
                ),
            ],
            [
                btn(
                    "Edit 7-Day TM Rewards",
                    callback_data="admin:streak:edit_rewards",
                    style="primary",
                    emoji_key="edit",
                ),
                btn(
                    "Edit Time & TZ",
                    callback_data="admin:streak:time_tz",
                    style="primary",
                    emoji_key="clock",
                ),
            ],
            [
                btn(
                    "Send Test Reminder to Me",
                    callback_data="admin:streak:test_reminder",
                    style="primary",
                    emoji_key="megaphone",
                ),
            ],
            [
                btn(
                    "TM Shop & Swap Hub",
                    callback_data="admin:tmshop",
                    style="success",
                    emoji_key="coin",
                ),
            ],
            [
                btn("Refresh", callback_data="admin:streak", style="primary", emoji_key="refresh"),
                btn("Back to Admin", callback_data="menu:admin", style="danger", emoji_key="back"),
            ],
        ]
    )
    if edit:
        await _safe_edit(target_msg, text, markup)
    else:
        await target_msg.answer(text, reply_markup=markup, disable_web_page_preview=True)


@admin_router.callback_query(StateFilter("*"), F.data == "admin:streak")
async def cb_admin_streak_hub(
    callback: CallbackQuery, db: Database, state: FSMContext
) -> None:
    await state.clear()
    if callback.message:
        await _render_streak_hub(callback.message, db, edit=True)
    await callback.answer()


@admin_router.callback_query(F.data.startswith("admin:streak:toggle:"))
async def cb_admin_streak_toggle(callback: CallbackQuery, db: Database) -> None:
    which = callback.data.split(":")[-1]
    if which == "enabled":
        cur = (await db.get_setting("streak_enabled", "true")).lower() == "true"
        new_val = "false" if cur else "true"
        await db.set_setting("streak_enabled", new_val)
        msg = f"Daily Streak turned {'ON' if new_val == 'true' else 'OFF'}."
    elif which == "reminder":
        cur = (await db.get_setting("streak_reminder_enabled", "true")).lower() == "true"
        new_val = "false" if cur else "true"
        await db.set_setting("streak_reminder_enabled", new_val)
        msg = f"Daily Streak Reminder turned {'ON' if new_val == 'true' else 'OFF'}."
    else:
        await callback.answer("Unknown toggle.", show_alert=True)
        return

    await _broadcast_streak_updated(db)
    if callback.message:
        await _render_streak_hub(callback.message, db, edit=True)
    await callback.answer(msg)


@admin_router.callback_query(F.data == "admin:streak:req_mode")
async def cb_admin_streak_req_mode_menu(callback: CallbackQuery, db: Database) -> None:
    from streak_service import REQUIREMENT_LABELS

    cur = (await db.get_setting("streak_requirement_type", "none") or "none").lower()
    text = (
        f"{e('tasks')} <b>Select Check-In Requirement Mode</b>\n\n"
        f"<blockquote>"
        f"<b>Current:</b> <code>{escape(REQUIREMENT_LABELS.get(cur, cur))}</code>\n\n"
        f"• <b>Free Tap:</b> Users can check in immediately each day\n"
        f"• <b>Complete Tasks Today:</b> Must complete N valid tasks today\n"
        f"• <b>Watch Ads Today:</b> Must watch N rewarded ads today\n"
        f"• <b>Task or Ad:</b> Must complete N tasks/ads combined today"
        f"</blockquote>"
    )
    markup = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                btn(
                    "Free Tap",
                    callback_data="admin:streak:set_req:none",
                    style="success" if cur == "none" else "primary",
                ),
                btn(
                    "Complete Tasks",
                    callback_data="admin:streak:set_req:min_tasks",
                    style="success" if cur == "min_tasks" else "primary",
                ),
            ],
            [
                btn(
                    "Watch Ads",
                    callback_data="admin:streak:set_req:min_ads",
                    style="success" if cur == "min_ads" else "primary",
                ),
                btn(
                    "Task or Ad",
                    callback_data="admin:streak:set_req:task_or_ad",
                    style="success" if cur == "task_or_ad" else "primary",
                ),
            ],
            [btn("Back to Streak Hub", callback_data="admin:streak", style="danger", emoji_key="back")],
        ]
    )
    if callback.message:
        await _safe_edit(callback.message, text, markup)
    await callback.answer()


@admin_router.callback_query(F.data.startswith("admin:streak:set_req:"))
async def cb_admin_streak_set_req(callback: CallbackQuery, db: Database) -> None:
    from streak_service import VALID_REQUIREMENT_TYPES

    mode = callback.data.split(":")[-1].strip().lower()
    if mode not in VALID_REQUIREMENT_TYPES:
        await callback.answer("Invalid requirement mode.", show_alert=True)
        return
    await db.set_setting("streak_requirement_type", mode)
    await _broadcast_streak_updated(db)
    if callback.message:
        await _render_streak_hub(callback.message, db, edit=True)
    await callback.answer(f"Requirement mode updated to {mode}.")


@admin_router.callback_query(F.data == "admin:streak:req_count")
async def cb_admin_streak_req_count_menu(callback: CallbackQuery, db: Database) -> None:
    cur = str(await db.get_setting("streak_requirement_count", "1"))
    text = (
        f"{e('settings')} <b>Daily Requirement Count</b>\n\n"
        f"<blockquote>Current required count: <code>{escape(cur)}</code>\n"
        f"Pick a preset or enter a custom positive integer:</blockquote>"
    )
    markup = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                btn("1", callback_data="admin:streak:set_count:1", style="success" if cur == "1" else "primary"),
                btn("2", callback_data="admin:streak:set_count:2", style="success" if cur == "2" else "primary"),
                btn("3", callback_data="admin:streak:set_count:3", style="success" if cur == "3" else "primary"),
            ],
            [btn("Custom Count", callback_data="admin:streak:set_count:custom", style="primary", emoji_key="edit")],
            [btn("Back to Streak Hub", callback_data="admin:streak", style="danger", emoji_key="back")],
        ]
    )
    if callback.message:
        await _safe_edit(callback.message, text, markup)
    await callback.answer()


@admin_router.callback_query(F.data == "admin:streak:set_count:custom")
async def cb_admin_streak_count_custom(callback: CallbackQuery, state: FSMContext) -> None:
    await state.set_state(AdminStates.streak_edit_req_count)
    if callback.message:
        await _safe_edit(
            callback.message,
            f"{e('settings')} <b>Custom Daily Requirement Count</b>\n\n"
            "<blockquote>Send a positive integer (e.g. <code>1</code>, <code>2</code>, <code>5</code>):</blockquote>",
            _cancel_kb(),
        )
    await callback.answer()


@admin_router.callback_query(F.data.startswith("admin:streak:set_count:"))
async def cb_admin_streak_set_count(callback: CallbackQuery, db: Database) -> None:
    raw = callback.data.split(":")[-1]
    if not raw.isdigit() or int(raw) <= 0:
        await callback.answer("Invalid count.", show_alert=True)
        return
    await db.set_setting("streak_requirement_count", str(int(raw)))
    await _broadcast_streak_updated(db)
    if callback.message:
        await _render_streak_hub(callback.message, db, edit=True)
    await callback.answer(f"Requirement count set to {raw}.")


@admin_router.message(AdminStates.streak_edit_req_count)
async def msg_admin_streak_req_count(
    message: Message, db: Database, state: FSMContext
) -> None:
    raw = (message.text or "").strip()
    if not raw.isdigit() or int(raw) <= 0 or int(raw) > 100:
        await message.answer(
            f"{e('error')} Please enter a whole number between <code>1</code> and <code>100</code>:",
            reply_markup=_cancel_kb(),
        )
        return
    await db.set_setting("streak_requirement_count", str(int(raw)))
    await _broadcast_streak_updated(db)
    await state.clear()
    await _render_streak_hub(message, db, edit=False)


@admin_router.callback_query(F.data == "admin:streak:edit_rewards")
async def cb_admin_streak_edit_rewards(
    callback: CallbackQuery, db: Database, state: FSMContext
) -> None:
    cur = await db.get_setting("streak_rewards_csv", "10,15,20,30,40,50,100")
    await state.set_state(AdminStates.streak_edit_rewards)
    if callback.message:
        await _safe_edit(
            callback.message,
            f"{e('edit')} <b>Edit 7-Day TM Rewards</b>\n\n"
            f"<blockquote>Current: <code>{escape(cur)}</code>\n\n"
            f"Send 7 comma-separated positive integers (Day 1 to Day 7).\n"
            f"Example: <code>10,15,20,30,40,50,100</code></blockquote>",
            _cancel_kb(),
        )
    await callback.answer()


@admin_router.message(AdminStates.streak_edit_rewards)
async def msg_admin_streak_rewards(
    message: Message, db: Database, state: FSMContext
) -> None:
    raw = (message.text or "").strip()
    parts = [p.strip() for p in raw.split(",") if p.strip()]
    nums: list[int] = []
    for p in parts:
        if not p.isdigit() or int(p) <= 0:
            nums = []
            break
        nums.append(int(p))
    if len(nums) != 7:
        await message.answer(
            f"{e('error')} Please send exactly <b>7</b> comma-separated positive whole numbers "
            f"(e.g. <code>10,15,20,30,40,50,100</code>):",
            reply_markup=_cancel_kb(),
        )
        return
    csv_val = ",".join(str(x) for x in nums)
    await db.set_setting("streak_rewards_csv", csv_val)
    await _broadcast_streak_updated(db)
    await state.clear()
    await _render_streak_hub(message, db, edit=False)


@admin_router.callback_query(F.data == "admin:streak:time_tz")
async def cb_admin_streak_time_tz_menu(callback: CallbackQuery, db: Database) -> None:
    r_time = await db.get_setting("streak_reminder_time", "19:30")
    tz = await db.get_setting("streak_timezone", "Asia/Dhaka")
    text = (
        f"{e('clock')} <b>Reminder Time &amp; Timezone</b>\n\n"
        f"<blockquote>Current: <code>{escape(r_time)}</code> in <code>{escape(tz)}</code>\n\n"
        f"Select a quick preset or enter custom <code>HH:MM Timezone</code>:</blockquote>"
    )
    markup = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                btn("19:30 Asia/Dhaka", callback_data="admin:streak:set_tz:dhaka", style="primary"),
                btn("19:30 UTC", callback_data="admin:streak:set_tz:utc", style="primary"),
            ],
            [btn("Custom Time & TZ", callback_data="admin:streak:set_tz:custom", style="primary", emoji_key="edit")],
            [btn("Back to Streak Hub", callback_data="admin:streak", style="danger", emoji_key="back")],
        ]
    )
    if callback.message:
        await _safe_edit(callback.message, text, markup)
    await callback.answer()


@admin_router.callback_query(F.data == "admin:streak:set_tz:custom")
async def cb_admin_streak_tz_custom(callback: CallbackQuery, state: FSMContext) -> None:
    await state.set_state(AdminStates.streak_edit_time_tz)
    if callback.message:
        await _safe_edit(
            callback.message,
            f"{e('clock')} <b>Custom Reminder Time &amp; Timezone</b>\n\n"
            "<blockquote>Send in format: <code>HH:MM IANA_Timezone</code>\n"
            "Example: <code>19:30 Asia/Dhaka</code> or <code>20:00 UTC</code></blockquote>",
            _cancel_kb(),
        )
    await callback.answer()


@admin_router.callback_query(F.data.startswith("admin:streak:set_tz:"))
async def cb_admin_streak_set_tz_preset(callback: CallbackQuery, db: Database) -> None:
    preset = callback.data.split(":")[-1]
    if preset == "dhaka":
        await db.set_setting("streak_reminder_time", "19:30")
        await db.set_setting("streak_timezone", "Asia/Dhaka")
    elif preset == "utc":
        await db.set_setting("streak_reminder_time", "19:30")
        await db.set_setting("streak_timezone", "UTC")
    else:
        await callback.answer("Unknown preset.", show_alert=True)
        return
    await _broadcast_streak_updated(db)
    if callback.message:
        await _render_streak_hub(callback.message, db, edit=True)
    await callback.answer("Reminder schedule updated.")


@admin_router.message(AdminStates.streak_edit_time_tz)
async def msg_admin_streak_time_tz(
    message: Message, db: Database, state: FSMContext
) -> None:
    from zoneinfo import ZoneInfo

    raw = (message.text or "").strip()
    parts = raw.split()
    if len(parts) != 2:
        await message.answer(
            f"{e('error')} Use format <code>HH:MM IANA_Timezone</code> (e.g. <code>19:30 Asia/Dhaka</code>):",
            reply_markup=_cancel_kb(),
        )
        return

    hhmm, tz_name = parts[0], parts[1]
    try:
        h_str, m_str = hhmm.split(":")
        h, m = int(h_str), int(m_str)
        if not (0 <= h <= 23 and 0 <= m <= 59):
            raise ValueError()
        hhmm_norm = f"{h:02d}:{m:02d}"
    except Exception:
        await message.answer(
            f"{e('error')} Invalid time <code>{escape(hhmm)}</code>. Use 24h format like <code>19:30</code>:",
            reply_markup=_cancel_kb(),
        )
        return

    try:
        ZoneInfo(tz_name)
    except Exception:
        await message.answer(
            f"{e('error')} Invalid IANA timezone <code>{escape(tz_name)}</code>. "
            f"Examples: <code>Asia/Dhaka</code>, <code>UTC</code>, <code>Asia/Dubai</code>:",
            reply_markup=_cancel_kb(),
        )
        return

    await db.set_setting("streak_reminder_time", hhmm_norm)
    await db.set_setting("streak_timezone", tz_name)
    await _broadcast_streak_updated(db)
    await state.clear()
    await _render_streak_hub(message, db, edit=False)


@admin_router.callback_query(F.data == "admin:streak:test_reminder")
async def cb_admin_streak_test_reminder(
    callback: CallbackQuery, db: Database, bot: Bot
) -> None:
    if not callback.from_user:
        return
    from notifications_service import send_daily_streak_reminder
    from streak_service import get_user_streak_status

    status = await get_user_streak_status(db, callback.from_user.id)
    req_desc = status.get("requirement", {}).get("description") or ""
    outcome = await send_daily_streak_reminder(
        bot=bot,
        user_id=callback.from_user.id,
        streak_days=int(status.get("streak_days") or 3),
        today_reward_tm=int(status.get("today_reward_tm") or 20),
        requirement_description=req_desc,
    )
    if outcome == "sent":
        await callback.answer("Test streak reminder sent to your DM!", show_alert=True)
    else:
        await callback.answer(f"Could not send test DM ({outcome}).", show_alert=True)


# ------------------------------------------------------------------
# Phase N-1: Admin-Triggered Filtered Private Task Alert Flow
# ------------------------------------------------------------------
@admin_router.callback_query(F.data.startswith("admin:task:alert:"))
async def cb_admin_task_alert_picker(callback: CallbackQuery, db: Database) -> None:
    if not callback.message:
        return
    raw_id = callback.data.split(":")[-1]
    if not raw_id.isdigit():
        await callback.answer("Invalid task.", show_alert=True)
        return
    task_id = int(raw_id)
    t = await db.get_task_by_id(task_id)
    if not t or not t["is_active"]:
        await callback.answer("Task must be active to send alerts.", show_alert=True)
        return

    counts = await db.get_task_alert_audience_counts(task_id)
    text = (
        f"{e('megaphone')} <b>Send Private Task Alert — Task #{task_id}</b>\n\n"
        f"<blockquote>"
        f"📌 <b>Task:</b> {escape(t['title'])}\n"
        f"💎 <b>Reward:</b> <code>+${Decimal(t['reward']):.4f} USDT</code>\n\n"
        f"Select your target audience below.\n"
        f"<i>Users who already completed this task or muted task alerts are automatically excluded.</i>"
        f"</blockquote>"
    )
    markup = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                btn(
                    f"All Eligible ({counts['all']})",
                    callback_data=f"admin:task:alert_preview:{task_id}:all",
                    style="primary",
                ),
            ],
            [
                btn(
                    f"Active 7 Days ({counts['active_7d']})",
                    callback_data=f"admin:task:alert_preview:{task_id}:active_7d",
                    style="primary",
                ),
                btn(
                    f"Active 30 Days ({counts['active_30d']})",
                    callback_data=f"admin:task:alert_preview:{task_id}:active_30d",
                    style="primary",
                ),
            ],
            [
                btn(
                    f"Verified X ({counts['x_verified']})",
                    callback_data=f"admin:task:alert_preview:{task_id}:x_verified",
                    style="primary",
                ),
                btn(
                    f"Verified TikTok ({counts['tiktok_verified']})",
                    callback_data=f"admin:task:alert_preview:{task_id}:tiktok_verified",
                    style="primary",
                ),
            ],
            [btn("Back to Task", callback_data=f"admin:task:view:{task_id}", style="danger", emoji_key="back")],
        ]
    )
    await _safe_edit(callback.message, text, markup)
    await callback.answer()


@admin_router.callback_query(F.data.startswith("admin:task:alert_preview:"))
async def cb_admin_task_alert_preview(callback: CallbackQuery, db: Database) -> None:
    if not callback.message:
        return
    from notifications_service import AUDIENCE_FILTER_LABELS, build_task_alert_message

    parts = callback.data.split(":")
    if len(parts) < 5 or not parts[3].isdigit():
        await callback.answer("Invalid preview request.", show_alert=True)
        return
    task_id = int(parts[3])
    filt = parts[4].strip().lower()
    if filt not in AUDIENCE_FILTER_LABELS:
        await callback.answer("Invalid audience filter.", show_alert=True)
        return

    t = await db.get_task_by_id(task_id)
    if not t or not t["is_active"]:
        await callback.answer("Task is no longer active.", show_alert=True)
        return

    counts = await db.get_task_alert_audience_counts(task_id)
    target_count = int(counts.get(filt, 0))
    preview_msg, _ = build_task_alert_message(t)

    text = (
        f"{e('megaphone')} <b>Confirm Task Alert Dispatch</b>\n\n"
        f"🎯 <b>Audience:</b> <code>{escape(AUDIENCE_FILTER_LABELS[filt])}</code>\n"
        f"👥 <b>Eligible Recipients:</b> <code>{target_count}</code>\n\n"
        f"<b>Preview Message:</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"{preview_msg}\n"
        f"━━━━━━━━━━━━━━━━━━━━"
    )
    kb_rows = []
    if target_count > 0:
        kb_rows.append(
            [
                btn(
                    f"Confirm & Send to {target_count} Users",
                    callback_data=f"admin:task:alert_send:{task_id}:{filt}",
                    style="success",
                    emoji_key="rocket",
                )
            ]
        )
    kb_rows.append(
        [
            btn("Cancel", callback_data=f"admin:task:alert:{task_id}", style="danger", emoji_key="back")
        ]
    )
    await _safe_edit(callback.message, text, InlineKeyboardMarkup(inline_keyboard=kb_rows))
    await callback.answer()


@admin_router.callback_query(F.data.startswith("admin:task:alert_send:"))
async def cb_admin_task_alert_send(
    callback: CallbackQuery, db: Database, bot: Bot
) -> None:
    if not callback.message or not callback.from_user:
        return
    from notifications_service import AUDIENCE_FILTER_LABELS, send_filtered_task_alert

    parts = callback.data.split(":")
    if len(parts) < 5 or not parts[3].isdigit():
        await callback.answer("Invalid dispatch request.", show_alert=True)
        return
    task_id = int(parts[3])
    filt = parts[4].strip().lower()
    if filt not in AUDIENCE_FILTER_LABELS:
        await callback.answer("Invalid audience filter.", show_alert=True)
        return

    t = await db.get_task_by_id(task_id)
    if not t or not t["is_active"]:
        await callback.answer("Task is no longer active.", show_alert=True)
        return

    await _safe_edit(
        callback.message,
        f"{e('rocket')} <b>Dispatching Task Alert...</b>\n\n"
        f"<blockquote>"
        f"📌 <b>Task:</b> {escape(t['title'])}\n"
        f"🎯 <b>Filter:</b> <code>{escape(AUDIENCE_FILTER_LABELS[filt])}</code>\n"
        f"⏳ Sending in background at ~20 msgs/sec. You will see the summary here when complete."
        f"</blockquote>",
        InlineKeyboardMarkup(
            inline_keyboard=[
                [btn("Back to Task", callback_data=f"admin:task:view:{task_id}", style="primary", emoji_key="back")]
            ]
        ),
    )
    await callback.answer("Task alert dispatch started!")

    asyncio.create_task(
        send_filtered_task_alert(
            bot=bot,
            db=db,
            task=t,
            audience_filter=filt,
            admin_chat_id=callback.message.chat.id,
            status_message_id=callback.message.message_id,
        )
    )


# ------------------------------------------------------------------
# Phase AF-1: Anti-Fraud & Device Lock Hub
# ------------------------------------------------------------------
AF_TOGGLE_SETTINGS: list[tuple[str, str]] = [
    ("antifraud_enabled", "Master Anti-Fraud"),
    ("antifraud_block_dup_referrals", "Block Dup Referrals"),
    ("antifraud_one_claim_per_device", "1 Claim / Device"),
    ("antifraud_ip_duplicate_detection", "IP Dup Check"),
    ("antifraud_vpn_check_enabled", "VPN Check"),
    ("antifraud_payout_history_lock", "Payout History Lock"),
]


async def _render_antifraud_hub(message: Message, db: Database) -> None:
    from antifraud_service import get_blocked_device_claims_today

    stats = await db.get_antifraud_admin_stats()
    blocked_today = await get_blocked_device_claims_today(db)
    s = await db.get_all_settings()

    def _is_on(k: str, default: str = "true") -> bool:
        return s.get(k, default).lower() == "true"

    def _badge(val: bool) -> str:
        return "ON ✅" if val else "OFF ❌"

    default_all = _is_on("antifraud_default_allow_duplicates", "false")
    default_mode_label = "All Users 🌐" if default_all else "Organic Only 🛡️"

    text = (
        f"{e('shield')} <b>Anti-Fraud & Device Lock Hub</b>\n\n"
        f"<blockquote>"
        f"🟢 <b>Organic Users:</b> <code>{stats['organic_users']}</code>\n"
        f"🔴 <b>Flagged Duplicates:</b> <code>{stats['duplicate_users']}</code>\n"
        f"🛡️ <b>Whitelisted Users:</b> <code>{stats['whitelisted_users']}</code>\n"
        f"📵 <b>Blocked Device Claims Today:</b> <code>{blocked_today}</code>\n"
        f"🔐 <b>Locked Payout Identities:</b> <code>{stats['locked_payout_identities']}</code>"
        f"</blockquote>\n\n"
        f"<blockquote>"
        f"• <b>Master Anti-Fraud:</b> <code>{_badge(_is_on('antifraud_enabled'))}</code>\n"
        f"• <b>Block Dup Referrals:</b> <code>{_badge(_is_on('antifraud_block_dup_referrals'))}</code>\n"
        f"• <b>1 Claim / Device:</b> <code>{_badge(_is_on('antifraud_one_claim_per_device'))}</code>\n"
        f"• <b>IP Dup Check:</b> <code>{_badge(_is_on('antifraud_ip_duplicate_detection'))}</code>\n"
        f"• <b>VPN Check:</b> <code>{_badge(_is_on('antifraud_vpn_check_enabled'))}</code>\n"
        f"• <b>Payout History Lock:</b> <code>{_badge(_is_on('antifraud_payout_history_lock'))}</code>\n"
        f"• <b>Default New Task Mode:</b> <code>{default_mode_label}</code>"
        f"</blockquote>"
    )

    rows: list[list[Any]] = []
    # Pair the 6 boolean toggles in 2-column rows
    for idx in range(0, len(AF_TOGGLE_SETTINGS), 2):
        row_btns = []
        for key, label in AF_TOGGLE_SETTINGS[idx : idx + 2]:
            on = _is_on(key)
            row_btns.append(
                btn(
                    f"{label}: {'ON' if on else 'OFF'}",
                    callback_data=f"admin:af:toggle:{key}",
                    style="success" if on else "danger",
                )
            )
        rows.append(row_btns)

    rows.append(
        [
            btn(
                f"Default Task: {'All Users' if default_all else 'Organic Only'}",
                callback_data="admin:af:toggle:antifraud_default_allow_duplicates",
                style="primary" if default_all else "success",
                emoji_key="shield",
            )
        ]
    )
    rows.append(
        [
            btn(
                "Anti-Leave & Health Hub",
                callback_data="admin:antileave",
                style="danger",
                emoji_key="shield",
            )
        ]
    )
    rows.append(
        [
            btn(
                f"Inspect Flagged Accounts ({stats['duplicate_users']})",
                callback_data="admin:af:flagged:0",
                style="primary",
                emoji_key="users",
            )
        ]
    )
    rows.append(
        [
            btn("Refresh", callback_data="admin:af", style="primary", emoji_key="refresh"),
            btn("Back to Admin", callback_data="menu:admin", style="danger", emoji_key="back"),
        ]
    )

    await _safe_edit(message, text, InlineKeyboardMarkup(inline_keyboard=rows))


@admin_router.callback_query(StateFilter("*"), F.data == "admin:af")
async def cb_admin_antifraud_hub(
    callback: CallbackQuery, db: Database, state: FSMContext
) -> None:
    await state.clear()
    if callback.message:
        await _render_antifraud_hub(callback.message, db)
    await callback.answer()


@admin_router.callback_query(F.data.startswith("admin:af:toggle:"))
async def cb_admin_antifraud_toggle(callback: CallbackQuery, db: Database) -> None:
    key = callback.data.split(":")[-1]
    allowed_keys = {k for k, _ in AF_TOGGLE_SETTINGS} | {"antifraud_default_allow_duplicates"}
    if key not in allowed_keys:
        await callback.answer("Unknown anti-fraud setting.", show_alert=True)
        return

    default_val = "false" if key == "antifraud_default_allow_duplicates" else "true"
    curr = (await db.get_setting(key, default_val)).lower() == "true"
    new_val = "false" if curr else "true"
    await db.set_setting(key, new_val)

    if key in ("antifraud_enabled", "antifraud_one_claim_per_device"):
        try:
            await publish_global_event("tasks_updated", {"reason": key})
        except Exception:
            pass

    if callback.message:
        await _render_antifraud_hub(callback.message, db)
    await callback.answer(f"Updated {key} -> {new_val.upper()}")


async def _render_flagged_accounts_page(
    message: Message, db: Database, page: int = 0
) -> None:
    per_page = 6
    page = max(0, page)
    users, total = await db.get_flagged_duplicate_users(limit=per_page, offset=page * per_page)
    total_pages = max(1, (total + per_page - 1) // per_page)
    if page >= total_pages:
        page = total_pages - 1
        users, total = await db.get_flagged_duplicate_users(limit=per_page, offset=page * per_page)

    if not users:
        text = (
            f"{e('shield')} <b>Inspect Flagged Duplicate Accounts</b>\n\n"
            f"<blockquote>✅ No duplicate-flagged accounts found!</blockquote>"
        )
        kb = InlineKeyboardMarkup(
            inline_keyboard=[
                [btn("Back to Anti-Fraud Hub", callback_data="admin:af", style="danger", emoji_key="back")]
            ]
        )
        await _safe_edit(message, text, kb)
        return

    lines = [
        f"{e('shield')} <b>Flagged Duplicate Accounts</b> (Page {page + 1}/{total_pages} — Total: <code>{total}</code>)\n",
        "<blockquote>",
    ]
    rows: list[list[Any]] = []
    for u in users:
        uid = int(u["user_id"])
        uname = f"@{u['username']}" if u.get("username") else "no_username"
        reason = u.get("duplicate_reason") or "duplicate"
        risk = int(u.get("risk_score") or 0)
        primary_uid = u.get("primary_user_id") or "—"
        cluster = int(u.get("device_cluster_count") or 0)
        banned_tag = " [BANNED]" if u.get("is_banned") else ""
        lines.append(
            f"• <code>{uid}</code> ({escape(uname)}){banned_tag}\n"
            f"  Reason: <code>{escape(str(reason))}</code> | Risk: <code>{risk}/100</code> | "
            f"Primary: <code>{primary_uid}</code> | Device Cluster: <code>{cluster}</code>"
        )
        rows.append(
            [
                btn(
                    f"Inspect {uid} ({uname}) • Risk {risk}",
                    callback_data=f"admin:af:user:{uid}:{page}",
                    style="primary",
                )
            ]
        )
    lines.append("</blockquote>")

    nav: list[Any] = []
    if page > 0:
        nav.append(btn("Prev", callback_data=f"admin:af:flagged:{page - 1}", style="primary"))
    if page + 1 < total_pages:
        nav.append(btn("Next", callback_data=f"admin:af:flagged:{page + 1}", style="primary"))
    if nav:
        rows.append(nav)
    rows.append([btn("Back to Anti-Fraud Hub", callback_data="admin:af", style="danger", emoji_key="back")])

    await _safe_edit(message, "\n".join(lines), InlineKeyboardMarkup(inline_keyboard=rows))


@admin_router.callback_query(F.data.startswith("admin:af:flagged:"))
async def cb_admin_af_flagged_list(callback: CallbackQuery, db: Database) -> None:
    if not callback.message:
        return
    raw_page = callback.data.split(":")[-1]
    page = int(raw_page) if raw_page.isdigit() else 0
    await _render_flagged_accounts_page(callback.message, db, page=page)
    await callback.answer()


@admin_router.callback_query(F.data.startswith("admin:af:user:"))
async def cb_admin_af_user_detail(callback: CallbackQuery, db: Database) -> None:
    if not callback.message:
        return
    parts = callback.data.split(":")
    uid = int(parts[3])
    page = int(parts[4]) if len(parts) > 4 and parts[4].isdigit() else 0

    u = await db.get_flagged_user_detail(uid)
    if not u:
        await callback.answer("User not found.", show_alert=True)
        await _render_flagged_accounts_page(callback.message, db, page=page)
        return

    uname = f"@{escape(u['username'])}" if u.get("username") else "None"
    trust = str(u.get("trust_status") or "organic")
    reason = str(u.get("duplicate_reason") or "—")
    risk = int(u.get("risk_score") or 0)
    primary_uid = u.get("primary_user_id") or "—"
    cluster = int(u.get("device_cluster_count") or 0)
    vpn_str = "YES ⚠️" if u.get("is_vpn_flagged") else "No"
    ban_str = "BANNED 🚫" if u.get("is_banned") else "Active"
    did_short = (str(u.get("primary_device_id") or "—"))[:22]

    text = (
        f"{e('shield')} <b>Flagged User Inspection</b>\n\n"
        f"<blockquote>"
        f"<b>User ID:</b> <code>{uid}</code>\n"
        f"<b>Username:</b> {uname}\n"
        f"<b>Trust Status:</b> <code>{escape(trust)}</code> ({ban_str})\n"
        f"<b>Reason:</b> <code>{escape(reason)}</code>\n"
        f"<b>Risk Score:</b> <code>{risk}/100</code> | <b>VPN:</b> <code>{vpn_str}</code>\n"
        f"<b>Primary User ID:</b> <code>{primary_uid}</code>\n"
        f"<b>Device Token:</b> <code>{escape(did_short)}</code>\n"
        f"<b>Accounts on Device:</b> <code>{cluster}</code>\n"
        f"<b>Balance:</b> <code>${Decimal(u.get('balance') or 0):.4f} USDT</code>"
        f"</blockquote>\n\n"
        f"Choose an action below:"
    )

    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                btn(
                    "Whitelist (Mark Organic)",
                    callback_data=f"admin:af:act:whitelist:{uid}:{page}",
                    style="success",
                    emoji_key="success",
                )
            ],
            [
                btn(
                    "Keep Duplicate",
                    callback_data=f"admin:af:act:keep:{uid}:{page}",
                    style="primary",
                    emoji_key="shield",
                ),
                btn(
                    "Ban Account",
                    callback_data=f"admin:af:act:ban:{uid}:{page}",
                    style="danger",
                    emoji_key="banned",
                ),
            ],
            [
                btn("Back to Flagged List", callback_data=f"admin:af:flagged:{page}", style="danger", emoji_key="back")
            ],
        ]
    )
    await _safe_edit(callback.message, text, kb)
    await callback.answer()


@admin_router.callback_query(F.data.startswith("admin:af:act:"))
async def cb_admin_af_user_action(callback: CallbackQuery, db: Database) -> None:
    if not callback.message:
        return
    parts = callback.data.split(":")
    action = parts[3]
    uid = int(parts[4])
    page = int(parts[5]) if len(parts) > 5 and parts[5].isdigit() else 0

    if action == "whitelist":
        await db.set_user_trust_status(uid, "whitelisted")
        try:
            await publish_user_event(uid, "tasks_updated", {"trust_status": "whitelisted"})
        except Exception:
            pass
        await callback.answer(f"User {uid} whitelisted (marked organic)!", show_alert=True)
    elif action == "ban":
        await db.set_user_banned(uid, True)
        await callback.answer(f"User {uid} has been banned.", show_alert=True)
    else:
        await db.set_user_trust_status(uid, "duplicate")
        await callback.answer(f"User {uid} kept as duplicate.")

    await _render_flagged_accounts_page(callback.message, db, page=page)


# ==================================================================
# Phase O-1: Client Orders Hub & Confirm & Margin Edit
# ==================================================================
ORDER_ADDON_SETTINGS_META: dict[str, tuple[str, str, str]] = {
    "order_organic_surcharge_pct": ("Organic Only Surcharge (%)", "pct", "e.g. <code>25</code>"),
    "order_tg_ret_48h_pct": ("Telegram 48h Hold (%)", "pct", "e.g. <code>15</code>"),
    "order_tg_ret_72h_pct": ("Telegram 72h Hold (%)", "pct", "e.g. <code>30</code>"),
    "order_tg_ret_168h_pct": ("Telegram 7-Day Hold (%)", "pct", "e.g. <code>60</code>"),
    "order_x_age_90d_pct": ("X 90+ Days Account Age (%)", "pct", "e.g. <code>20</code>"),
    "order_x_age_180d_pct": ("X 180+ Days Account Age (%)", "pct", "e.g. <code>35</code>"),
    "order_min_followers_50_pct": ("50+ Followers Filter (%)", "pct", "e.g. <code>20</code>"),
    "order_min_followers_200_pct": ("200+ Followers Filter (%)", "pct", "e.g. <code>40</code>"),
    "order_priority_push_fee_usdt": ("Priority Push Flat Fee (USDT)", "usdt", "e.g. <code>2.00</code>"),
}

ORDER_WALLET_SETTINGS_META: dict[str, tuple[str, str]] = {
    "order_payment_bep20_address": (
        "USDT BEP-20 Receiving Wallet",
        "Send your <code>0x...</code> BEP-20 wallet address (or <code>clear</code> to empty).",
    ),
    "order_payment_binance_uid": (
        "Binance Pay Receiving UID",
        "Send your Binance Pay UID (or <code>clear</code> to empty).",
    ),
    "order_payment_note": (
        "Client Payment Instructions Note",
        "Send the short payment instruction shown to clients on checkout.",
    ),
}


async def _build_orders_hub_view(db: Database) -> tuple[str, InlineKeyboardMarkup]:
    stats = await db.get_order_marketplace_stats()
    settings = await db.get_all_settings()
    portal_on = settings.get("order_portal_enabled", "true").lower() == "true"

    pending_n = int(stats.get("pending_review", 0))
    live_n = int(stats.get("live", 0))
    completed_n = int(stats.get("completed", 0))
    awaiting_n = int(stats.get("awaiting_payment", 0))
    revenue = Decimal(stats.get("total_revenue_usdt") or 0)

    text = (
        f"{e('rocket')} <b>Client Orders Hub (@{escape(config.order_bot_username)})</b>\n\n"
        f"<blockquote>"
        f"🔎 <b>Pending Review:</b> <code>{pending_n}</code>\n"
        f"🟢 <b>Live Orders:</b> <code>{live_n}</code>\n"
        f"✅ <b>Completed Orders:</b> <code>{completed_n}</code>\n"
        f"⏳ <b>Awaiting Payment:</b> <code>{awaiting_n}</code>\n"
        f"💰 <b>Total Client Revenue:</b> <code>${revenue:.2f} USDT</code>\n"
        f"🌐 <b>Order Portal:</b> <code>{'ON' if portal_on else 'OFF'}</code>"
        f"</blockquote>\n\n"
        f"Manage incoming client orders, package 1K rates, surcharges, and receiving wallets:"
    )

    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                btn(
                    f"Pending Orders ({pending_n})",
                    callback_data="admin:orders:list:pending:0",
                    style="success" if pending_n > 0 else "primary",
                    emoji_key="pending",
                ),
                btn(
                    f"Live & Completed ({live_n + completed_n})",
                    callback_data="admin:orders:list:live:0",
                    style="primary",
                    emoji_key="live",
                ),
            ],
            [
                btn(
                    "Manage Packages & 1K Prices",
                    callback_data="admin:orders:pkgs",
                    style="primary",
                    emoji_key="chart",
                ),
            ],
            [
                btn(
                    "Add-on Surcharges",
                    callback_data="admin:orders:addons",
                    style="primary",
                    emoji_key="sparkles",
                ),
                btn(
                    "Receiving Payment Wallets",
                    callback_data="admin:orders:wallets",
                    style="primary",
                    emoji_key="wallet",
                ),
            ],
            [
                btn(
                    "Client Deposits & Wallets",
                    callback_data="admin:orders:deposits",
                    style="success",
                    emoji_key="rocket",
                ),
            ],
            [
                btn(
                    f"Order Portal: {'ON' if portal_on else 'OFF'}",
                    callback_data="admin:orders:toggle_portal",
                    style="success" if portal_on else "danger",
                    emoji_key="settings",
                ),
            ],
            [
                btn("Back to Admin Panel", callback_data="menu:admin", style="danger", emoji_key="back"),
            ],
        ]
    )
    return text, kb


def _build_order_confirm_view(order: dict[str, Any]) -> tuple[str, InlineKeyboardMarkup]:
    from order_service import (
        PLATFORM_LABELS,
        format_order_status_badge,
        format_payment_method_label,
    )

    order_id = int(order["id"])
    order_code = escape(str(order.get("order_code") or f"ORD-{1000 + order_id}"))
    status = str(order.get("status") or "pending_review").lower()
    badge = format_order_status_badge(status)

    client_uid = int(order["client_user_id"])
    uname = (order.get("client_username") or "").strip().lstrip("@")
    client_disp = f"@{escape(uname)}" if uname else escape(str(order.get("client_first_name") or f"User {client_uid}"))

    plat_raw = str(order.get("platform") or "telegram").lower()
    plat_label = PLATFORM_LABELS.get(plat_raw, plat_raw.title())
    pkg_title = escape(str(order.get("package_title") or order.get("action_type") or "Service"))
    title = escape(str(order.get("task_title") or ""))
    target_url = escape(str(order.get("target_url") or ""))
    qty = int(order.get("quantity") or 0)
    quality = "Organic Only 🛡️" if str(order.get("quality_tier") or "organic").lower() == "organic" else "Standard 🌐"
    client_ret = int(order.get("retention_hours") or 0)

    extra = order.get("extra_options") or {}
    filter_parts: list[str] = []
    if int(extra.get("min_account_age_days") or 0) > 0:
        filter_parts.append(f"{int(extra['min_account_age_days'])}d+ Age")
    if int(extra.get("min_followers") or 0) > 0:
        filter_parts.append(f"{int(extra['min_followers'])}+ Followers")
    if extra.get("x_actions"):
        filter_parts.append("Actions: " + ", ".join(str(a) for a in extra["x_actions"]))
    filters_str = ", ".join(filter_parts) if filter_parts else "None"
    priority_req = "Yes" if bool(extra.get("priority_push", False)) else "No"

    # Payment block
    method_label = format_payment_method_label(order.get("payment_method"))
    final_price = Decimal(order.get("final_price_usdt") or 0)
    ref_raw = str(order.get("payment_reference") or "").strip()
    if ref_raw.lower().startswith("0x") and len(ref_raw) >= 20:
        ref_html = f'<a href="https://bscscan.com/tx/{escape(ref_raw)}"><code>{escape(ref_raw[:24])}...</code></a>'
    else:
        ref_html = f"<code>{escape(ref_raw or 'N/A')}</code>"

    # Admin publish settings & live profit calculator
    worker_reward = Decimal(
        order.get("admin_worker_reward") or order.get("package_default_reward") or Decimal("0.0050")
    )
    total_worker_cost = worker_reward * Decimal(qty)
    net_profit = final_price - total_worker_cost
    margin_pct = (net_profit / final_price * Decimal("100")) if final_price > 0 else Decimal("0")

    allow_dup = bool(order.get("admin_allow_duplicates", False))
    audience_str = "All Users 🌐" if allow_dup else "Organic Only 🛡️"
    admin_ret = (
        int(order["admin_retention_hours"])
        if order.get("admin_retention_hours") is not None
        else client_ret
    )
    send_push = bool(order.get("admin_send_push", False))

    progress_block = ""
    if status in ("live", "completed"):
        done = int(order.get("completed_count") or 0)
        max_slots = int(order.get("max_slots") or qty)
        pct = int(min(100, (done * 100) / max_slots)) if max_slots > 0 else 0
        progress_block = (
            f"\n📊 <b>Live Fill Progress:</b> <code>{done:,} / {max_slots:,}</code> (<code>{pct}%</code>)"
            f"\n🔗 <b>Published Task ID:</b> <code>#{order.get('published_task_id')}</code>"
        )

    text = (
        f"{e('verified')} <b>Order {order_code} — {badge}</b>\n"
        f"👤 <b>Client:</b> {client_disp} (<code>{client_uid}</code>)\n\n"
        f"<b>🔒 Locked Client Order Specs:</b>\n"
        f"<blockquote>"
        f"🌐 <b>Service:</b> {escape(plat_label)} — {pkg_title}\n"
        f"📌 <b>Title:</b> {title}\n"
        f"🔗 <b>Target:</b> <code>{target_url}</code>\n"
        f"🎯 <b>Quantity:</b> <code>{qty:,}</code> | <b>Quality:</b> {quality}\n"
        f"⏱ <b>Client Hold:</b> <code>{client_ret}h</code> | <b>Priority Push:</b> <code>{priority_req}</code>\n"
        f"🧪 <b>Extra Filters:</b> <code>{escape(filters_str)}</code>"
        f"{progress_block}"
        f"</blockquote>\n\n"
        f"<b>💳 Payment Verification:</b>\n"
        f"<blockquote>"
        f"🏦 <b>Method:</b> {escape(method_label)}\n"
        f"💰 <b>Amount Paid:</b> <code>${final_price:.4f} USDT</code>\n"
        f"🧾 <b>TxHash / Ref:</b> {ref_html}"
        f"</blockquote>\n\n"
        f"<b>⚙️ Admin Publish Settings &amp; Profit Calculator:</b>\n"
        f"<blockquote>"
        f"💵 <b>Worker Reward:</b> <code>${worker_reward:.4f} / task</code> "
        f"(Total Cost: <code>${total_worker_cost:.4f}</code>)\n"
        f"📈 <b>Estimated Net Profit:</b> <b><code>${net_profit:.4f} USDT ({margin_pct:.1f}% Margin)</code></b>\n"
        f"🛡 <b>Audience Mode:</b> <code>{audience_str}</code>\n"
        f"⏳ <b>Hold / Retention:</b> <code>{admin_ret}h</code>\n"
        f"📣 <b>Send Private Push Alert:</b> <code>{'ON' if send_push else 'OFF'}</code>"
        f"</blockquote>"
    )

    rows = []
    if status == "pending_review":
        rows.append([
            btn(
                "Edit Worker Reward / Margin",
                callback_data=f"admin:order:edit_reward:{order_id}",
                style="primary",
                emoji_key="usdt",
            ),
            btn(
                f"Audience: {'All' if allow_dup else 'Organic'}",
                callback_data=f"admin:order:toggle_audience:{order_id}",
                style="primary",
                emoji_key="shield",
            ),
        ])
        rows.append([
            btn(
                f"Edit Hold ({admin_ret}h)",
                callback_data=f"admin:order:edit_hold:{order_id}",
                style="primary",
                emoji_key="clock",
            ),
            btn(
                f"Push Alert: {'ON' if send_push else 'OFF'}",
                callback_data=f"admin:order:toggle_push:{order_id}",
                style="success" if send_push else "danger",
                emoji_key="bell",
            ),
        ])
        rows.append([
            btn(
                "Confirm & Publish Live",
                callback_data=f"admin:order:publish:{order_id}",
                style="success",
                emoji_key="done",
            ),
            btn(
                "Reject Order",
                callback_data=f"admin:order:reject:{order_id}",
                style="danger",
                emoji_key="error",
            ),
        ])
    elif status == "live" and order.get("published_task_id"):
        rows.append([
            btn(
                f"View Live Task #{order['published_task_id']}",
                callback_data=f"admin:task:view:{order['published_task_id']}",
                style="primary",
                emoji_key="tasks",
            )
        ])

    rows.append([
        btn("Back to Orders Hub", callback_data="admin:orders", style="danger", emoji_key="back"),
    ])
    return text, InlineKeyboardMarkup(inline_keyboard=rows)


@admin_router.callback_query(StateFilter("*"), F.data == "admin:orders")
async def cb_admin_orders_hub(
    callback: CallbackQuery, db: Database, state: FSMContext
) -> None:
    await state.clear()
    if callback.message:
        text, kb = await _build_orders_hub_view(db)
        await _safe_edit(callback.message, text, kb)
    await callback.answer()


@admin_router.callback_query(F.data == "admin:orders:toggle_portal")
async def cb_admin_orders_toggle_portal(callback: CallbackQuery, db: Database) -> None:
    cur = (await db.get_setting("order_portal_enabled", "true")).lower() == "true"
    new_val = "false" if cur else "true"
    await db.set_setting("order_portal_enabled", new_val)
    if callback.message:
        text, kb = await _build_orders_hub_view(db)
        await _safe_edit(callback.message, text, kb)
    await callback.answer(f"Order Portal is now {'ON' if new_val == 'true' else 'OFF'}.")


@admin_router.callback_query(F.data.startswith("admin:orders:list:"))
async def cb_admin_orders_list(callback: CallbackQuery, db: Database) -> None:
    if not callback.message:
        return
    parts = callback.data.split(":")
    bucket = parts[3] if len(parts) > 3 else "pending"
    page = int(parts[4]) if len(parts) > 4 and parts[4].isdigit() else 0
    per_page = 8

    statuses = ["pending_review"] if bucket == "pending" else ["live", "completed"]
    orders = await db.list_client_orders_by_status(statuses, limit=per_page + 1, offset=page * per_page)
    has_next = len(orders) > per_page
    orders = orders[:per_page]

    heading = "Pending Review Orders" if bucket == "pending" else "Live & Completed Orders"
    lines = [f"{e('tasks')} <b>{heading} (Page {page + 1})</b>\n"]
    rows = []

    if not orders:
        lines.append("<blockquote>No orders found in this section.</blockquote>")
    else:
        for o in orders:
            oid = int(o["id"])
            code = o.get("order_code") or f"ORD-{1000 + oid}"
            paid = Decimal(o.get("final_price_usdt") or 0)
            qty = int(o.get("quantity") or 0)
            done = int(o.get("completed_count") or 0)
            if bucket == "pending":
                label = f"{code} • ${paid:.2f} • {qty:,} slots"
            else:
                icon = "✅" if o.get("status") == "completed" else "🟢"
                label = f"{icon} {code} • {done:,}/{qty:,} • ${paid:.2f}"
            rows.append([
                btn(
                    label,
                    callback_data=f"admin:order:view:{oid}",
                    style="success" if bucket == "pending" else "primary",
                )
            ])

    nav = []
    if page > 0:
        nav.append(btn("Prev", callback_data=f"admin:orders:list:{bucket}:{page - 1}", style="primary", emoji_key="prev"))
    if has_next:
        nav.append(btn("Next", callback_data=f"admin:orders:list:{bucket}:{page + 1}", style="primary", emoji_key="next"))
    if nav:
        rows.append(nav)
    rows.append([btn("Back to Orders Hub", callback_data="admin:orders", style="danger", emoji_key="back")])

    await _safe_edit(callback.message, "\n".join(lines), InlineKeyboardMarkup(inline_keyboard=rows))
    await callback.answer()


@admin_router.callback_query(StateFilter("*"), F.data.startswith("admin:order:view:"))
async def cb_admin_order_view(
    callback: CallbackQuery, db: Database, state: FSMContext
) -> None:
    await state.clear()
    if not callback.message:
        return
    raw_id = callback.data.split(":")[-1]
    if not raw_id.isdigit():
        await callback.answer("Invalid order ID.", show_alert=True)
        return
    order = await db.get_client_order(int(raw_id))
    if not order:
        await callback.answer("Order not found.", show_alert=True)
        return
    text, kb = _build_order_confirm_view(order)
    await _safe_edit(callback.message, text, kb)
    await callback.answer()


@admin_router.callback_query(F.data.startswith("admin:order:edit_reward:"))
async def cb_admin_order_edit_reward(callback: CallbackQuery, db: Database) -> None:
    if not callback.message:
        return
    order_id = int(callback.data.split(":")[-1])
    order = await db.get_client_order(order_id)
    if not order:
        await callback.answer("Order not found.", show_alert=True)
        return

    qty = int(order.get("quantity") or 0)
    paid = Decimal(order.get("final_price_usdt") or 0)
    cur_rw = Decimal(order.get("admin_worker_reward") or Decimal("0.0050"))

    text = (
        f"{e('usdt')} <b>Edit Worker Reward — {escape(str(order['order_code']))}</b>\n\n"
        f"<blockquote>"
        f"💰 <b>Client Paid:</b> <code>${paid:.4f} USDT</code>\n"
        f"🎯 <b>Locked Quantity:</b> <code>{qty:,}</code>\n"
        f"💵 <b>Current Reward:</b> <code>${cur_rw:.4f} / task</code>"
        f"</blockquote>\n\n"
        f"Choose a preset worker reward or enter a custom USDT amount:"
    )
    presets = ["0.0030", "0.0050", "0.0070", "0.0100", "0.0150"]
    preset_btns = [
        btn(f"${p}", callback_data=f"admin:order:set_reward:{order_id}:{p}", style="primary")
        for p in presets
    ]
    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            preset_btns[:3],
            preset_btns[3:],
            [btn("Enter Custom $ Reward", callback_data=f"admin:order:custom_reward:{order_id}", style="success", emoji_key="edit")],
            [btn("Back to Order", callback_data=f"admin:order:view:{order_id}", style="danger", emoji_key="back")],
        ]
    )
    await _safe_edit(callback.message, text, kb)
    await callback.answer()


@admin_router.callback_query(F.data.startswith("admin:order:set_reward:"))
async def cb_admin_order_set_reward(callback: CallbackQuery, db: Database) -> None:
    if not callback.message:
        return
    parts = callback.data.split(":")
    order_id = int(parts[3])
    val = Decimal(parts[4])
    order = await db.update_client_order_admin_settings(order_id, admin_worker_reward=val)
    if not order:
        await callback.answer("Order not found.", show_alert=True)
        return
    text, kb = _build_order_confirm_view(order)
    await _safe_edit(callback.message, text, kb)
    await callback.answer(f"Worker reward set to ${val:.4f}")


@admin_router.callback_query(F.data.startswith("admin:order:custom_reward:"))
async def cb_admin_order_custom_reward(
    callback: CallbackQuery, state: FSMContext
) -> None:
    if not callback.message:
        return
    order_id = int(callback.data.split(":")[-1])
    await state.set_state(AdminStates.order_worker_reward)
    await state.update_data(edit_order_id=order_id)
    await _safe_edit(
        callback.message,
        f"{e('usdt')} <b>Custom Worker Reward (USDT)</b>\n\n"
        f"Send the worker payout per completion (e.g. <code>0.0065</code>):",
        InlineKeyboardMarkup(
            inline_keyboard=[
                [btn("Cancel", callback_data=f"admin:order:view:{order_id}", style="danger", emoji_key="back")]
            ]
        ),
    )
    await callback.answer()


@admin_router.message(AdminStates.order_worker_reward)
async def msg_admin_order_worker_reward(
    message: Message, db: Database, state: FSMContext
) -> None:
    data = await state.get_data()
    order_id = int(data.get("edit_order_id", 0))
    raw = (message.text or "").strip().replace("$", "")
    try:
        val = Decimal(raw)
        if val <= 0 or val > Decimal("10"):
            raise ValueError()
    except (InvalidOperation, ValueError):
        await message.answer("⚠️ Enter a valid positive USDT amount (e.g. <code>0.0050</code>).")
        return

    await state.clear()
    order = await db.update_client_order_admin_settings(order_id, admin_worker_reward=val)
    if not order:
        await message.answer("Order not found.")
        return
    text, kb = _build_order_confirm_view(order)
    await message.answer(text, reply_markup=kb, disable_web_page_preview=True)


@admin_router.callback_query(F.data.startswith("admin:order:toggle_audience:"))
async def cb_admin_order_toggle_audience(callback: CallbackQuery, db: Database) -> None:
    if not callback.message:
        return
    order_id = int(callback.data.split(":")[-1])
    order = await db.get_client_order(order_id)
    if not order:
        await callback.answer("Order not found.", show_alert=True)
        return
    new_allow = not bool(order.get("admin_allow_duplicates", False))
    updated = await db.update_client_order_admin_settings(order_id, admin_allow_duplicates=new_allow)
    if updated:
        text, kb = _build_order_confirm_view(updated)
        await _safe_edit(callback.message, text, kb)
    await callback.answer(f"Audience set to {'All Users' if new_allow else 'Organic Only'}")


@admin_router.callback_query(F.data.startswith("admin:order:edit_hold:"))
async def cb_admin_order_edit_hold(callback: CallbackQuery, db: Database) -> None:
    if not callback.message:
        return
    order_id = int(callback.data.split(":")[-1])
    order = await db.get_client_order(order_id)
    if not order:
        await callback.answer("Order not found.", show_alert=True)
        return
    text = (
        f"{e('clock')} <b>Edit Hold / Retention Hours — {escape(str(order['order_code']))}</b>\n\n"
        f"Select retention hours before worker reward is permanently safe:"
    )
    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                btn("0h (Instant)", callback_data=f"admin:order:set_hold:{order_id}:0", style="primary"),
                btn("24h", callback_data=f"admin:order:set_hold:{order_id}:24", style="primary"),
                btn("48h", callback_data=f"admin:order:set_hold:{order_id}:48", style="primary"),
            ],
            [
                btn("72h", callback_data=f"admin:order:set_hold:{order_id}:72", style="primary"),
                btn("168h (7d)", callback_data=f"admin:order:set_hold:{order_id}:168", style="primary"),
                btn("Custom Hours", callback_data=f"admin:order:custom_hold:{order_id}", style="success"),
            ],
            [btn("Back to Order", callback_data=f"admin:order:view:{order_id}", style="danger", emoji_key="back")],
        ]
    )
    await _safe_edit(callback.message, text, kb)
    await callback.answer()


@admin_router.callback_query(F.data.startswith("admin:order:set_hold:"))
async def cb_admin_order_set_hold(callback: CallbackQuery, db: Database) -> None:
    if not callback.message:
        return
    parts = callback.data.split(":")
    order_id = int(parts[3])
    hours = int(parts[4])
    updated = await db.update_client_order_admin_settings(order_id, admin_retention_hours=hours)
    if updated:
        text, kb = _build_order_confirm_view(updated)
        await _safe_edit(callback.message, text, kb)
    await callback.answer(f"Hold set to {hours}h")


@admin_router.callback_query(F.data.startswith("admin:order:custom_hold:"))
async def cb_admin_order_custom_hold(callback: CallbackQuery, state: FSMContext) -> None:
    if not callback.message:
        return
    order_id = int(callback.data.split(":")[-1])
    await state.set_state(AdminStates.order_hold_hours)
    await state.update_data(edit_order_id=order_id)
    await _safe_edit(
        callback.message,
        f"{e('clock')} <b>Custom Hold Hours</b>\n\nEnter integer hours (0 to 720):",
        InlineKeyboardMarkup(
            inline_keyboard=[
                [btn("Cancel", callback_data=f"admin:order:view:{order_id}", style="danger", emoji_key="back")]
            ]
        ),
    )
    await callback.answer()


@admin_router.message(AdminStates.order_hold_hours)
async def msg_admin_order_hold_hours(
    message: Message, db: Database, state: FSMContext
) -> None:
    data = await state.get_data()
    order_id = int(data.get("edit_order_id", 0))
    raw = (message.text or "").strip()
    if not raw.isdigit() or int(raw) > 720:
        await message.answer("⚠️ Enter a valid integer between 0 and 720.")
        return
    await state.clear()
    updated = await db.update_client_order_admin_settings(order_id, admin_retention_hours=int(raw))
    if not updated:
        await message.answer("Order not found.")
        return
    text, kb = _build_order_confirm_view(updated)
    await message.answer(text, reply_markup=kb, disable_web_page_preview=True)


@admin_router.callback_query(F.data.startswith("admin:order:toggle_push:"))
async def cb_admin_order_toggle_push(callback: CallbackQuery, db: Database) -> None:
    if not callback.message:
        return
    order_id = int(callback.data.split(":")[-1])
    order = await db.get_client_order(order_id)
    if not order:
        await callback.answer("Order not found.", show_alert=True)
        return
    new_push = not bool(order.get("admin_send_push", False))
    updated = await db.update_client_order_admin_settings(order_id, admin_send_push=new_push)
    if updated:
        text, kb = _build_order_confirm_view(updated)
        await _safe_edit(callback.message, text, kb)
    await callback.answer(f"Private Push Alert: {'ON' if new_push else 'OFF'}")


@admin_router.callback_query(F.data.startswith("admin:order:publish:"))
async def cb_admin_order_publish(
    callback: CallbackQuery,
    db: Database,
    bot: Bot,
    order_bot: Optional[Bot] = None,
) -> None:
    if not callback.message or not callback.from_user:
        return
    order_id = int(callback.data.split(":")[-1])
    from order_service import OrderServiceError, publish_approved_order

    try:
        res = await publish_approved_order(
            db=db,
            main_bot=bot,
            order_bot=order_bot,
            order_id=order_id,
            admin_id=callback.from_user.id,
        )
    except OrderServiceError as exc:
        await callback.answer(exc.message, show_alert=True)
        return
    except Exception as exc:
        logger.exception("Failed to publish client order #%s: %s", order_id, exc)
        await callback.answer("Unexpected error while publishing order.", show_alert=True)
        return

    updated_order = res["order"]
    task = res["task"]
    text, kb = _build_order_confirm_view(updated_order)
    await _safe_edit(callback.message, text, kb)
    await callback.answer(
        f"Published live as Task #{task['id']}! Client notified.",
        show_alert=True,
    )


@admin_router.callback_query(F.data.startswith("admin:order:reject:"))
async def cb_admin_order_reject_prompt(
    callback: CallbackQuery, db: Database, state: FSMContext
) -> None:
    if not callback.message:
        return
    order_id = int(callback.data.split(":")[-1])
    order = await db.get_client_order(order_id)
    if not order:
        await callback.answer("Order not found.", show_alert=True)
        return
    await state.set_state(AdminStates.order_reject_reason)
    await state.update_data(reject_order_id=order_id)
    await _safe_edit(
        callback.message,
        f"{e('error')} <b>Reject Order {escape(str(order['order_code']))}</b>\n\n"
        f"Send the rejection reason (this will be DM'd to the client via @{escape(config.order_bot_username)}):",
        InlineKeyboardMarkup(
            inline_keyboard=[
                [btn("Cancel", callback_data=f"admin:order:view:{order_id}", style="danger", emoji_key="back")]
            ]
        ),
    )
    await callback.answer()


@admin_router.message(AdminStates.order_reject_reason)
async def msg_admin_order_reject_reason(
    message: Message,
    db: Database,
    state: FSMContext,
    order_bot: Optional[Bot] = None,
) -> None:
    if not message.from_user:
        return
    data = await state.get_data()
    order_id = int(data.get("reject_order_id", 0))
    reason = (message.text or "").strip() or "Payment could not be verified."
    await state.clear()

    rejected = await db.reject_client_order(order_id, message.from_user.id, reason)
    if not rejected:
        await message.answer("⚠️ Order not found or already processed.")
        return

    from order_service import notify_client_order_rejected

    await notify_client_order_rejected(order_bot, rejected, reason)
    text, kb = _build_order_confirm_view(rejected)
    refund_note = ""
    if rejected.get("refunded_to_balance"):
        ref_amt = Decimal(rejected.get("refund_amount_usdt") or 0)
        new_bal = Decimal(rejected.get("new_deposit_balance") or 0)
        refund_note = (
            f"\n{e('money_bag')} <b>Auto-Refunded:</b> <code>+${ref_amt:.2f} USDT</code> "
            f"returned to client's Deposit Balance (New bal: <code>${new_bal:.2f}</code>)."
        )
    await message.answer(
        f"{e('error')} <b>Order rejected and client notified.</b>{refund_note}\n\n{text}",
        reply_markup=kb,
        disable_web_page_preview=True,
    )


# ------------------------------------------------------------------
# Manage Packages & 1K Prices
# ------------------------------------------------------------------
async def _build_order_packages_view(db: Database) -> tuple[str, InlineKeyboardMarkup]:
    packages = await db.list_order_packages(active_only=False)
    lines = [
        f"{e('chart')} <b>Order Packages &amp; 1K Prices</b>\n",
        "Tap any package below to edit 1K rate, default worker reward, min/max qty, or status:",
    ]
    rows = []
    for p in packages:
        pid = int(p["id"])
        active = bool(p.get("is_active", True))
        rate = Decimal(p.get("price_per_1k") or 0)
        icon = "🟢" if active else "🔴"
        rows.append([
            btn(
                f"{icon} {p['title']} — ${rate:.2f}/1K",
                callback_data=f"admin:orders:pkg:{pid}",
                style="primary" if active else "danger",
            )
        ])
    rows.append([btn("Back to Orders Hub", callback_data="admin:orders", style="danger", emoji_key="back")])
    return "\n".join(lines), InlineKeyboardMarkup(inline_keyboard=rows)


def _build_single_package_view(pkg: dict[str, Any]) -> tuple[str, InlineKeyboardMarkup]:
    pid = int(pkg["id"])
    active = bool(pkg.get("is_active", True))
    rate = Decimal(pkg.get("price_per_1k") or 0)
    rw = Decimal(pkg.get("default_worker_reward") or 0)
    min_q = int(pkg.get("min_qty") or 50)
    max_q = int(pkg.get("max_qty") or 50000)

    text = (
        f"{e('chart')} <b>Package: {escape(str(pkg['title']))}</b>\n\n"
        f"<blockquote>"
        f"🏷 <b>Slug:</b> <code>{escape(str(pkg['slug']))}</code>\n"
        f"🌐 <b>Platform:</b> <code>{escape(str(pkg['platform']))}</code> | <b>Action:</b> <code>{escape(str(pkg['action_type']))}</code>\n"
        f"💰 <b>Price per 1K:</b> <code>${rate:.4f} USDT</code>\n"
        f"💵 <b>Default Worker Reward:</b> <code>${rw:.4f} USDT</code>\n"
        f"📦 <b>Min / Max Qty:</b> <code>{min_q:,}</code> – <code>{max_q:,}</code>\n"
        f"⚡ <b>Status:</b> <code>{'ACTIVE' if active else 'DISABLED'}</code>"
        f"</blockquote>"
    )
    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                btn("Edit Price / 1K", callback_data=f"admin:orders:pkgedit:{pid}:price_per_1k", style="primary", emoji_key="usdt"),
                btn("Edit Default Reward", callback_data=f"admin:orders:pkgedit:{pid}:default_worker_reward", style="primary", emoji_key="edit"),
            ],
            [
                btn("Edit Min Qty", callback_data=f"admin:orders:pkgedit:{pid}:min_qty", style="primary"),
                btn("Edit Max Qty", callback_data=f"admin:orders:pkgedit:{pid}:max_qty", style="primary"),
            ],
            [
                btn(
                    f"Status: {'ON' if active else 'OFF'}",
                    callback_data=f"admin:orders:pkgtoggle:{pid}",
                    style="success" if active else "danger",
                ),
            ],
            [btn("Back to Packages", callback_data="admin:orders:pkgs", style="danger", emoji_key="back")],
        ]
    )
    return text, kb


@admin_router.callback_query(StateFilter("*"), F.data == "admin:orders:pkgs")
async def cb_admin_order_pkgs(callback: CallbackQuery, db: Database, state: FSMContext) -> None:
    await state.clear()
    if callback.message:
        text, kb = await _build_order_packages_view(db)
        await _safe_edit(callback.message, text, kb)
    await callback.answer()


@admin_router.callback_query(StateFilter("*"), F.data.startswith("admin:orders:pkg:"))
async def cb_admin_order_pkg_detail(callback: CallbackQuery, db: Database, state: FSMContext) -> None:
    await state.clear()
    if not callback.message:
        return
    pid = int(callback.data.split(":")[-1])
    pkg = await db.get_order_package(pid)
    if not pkg:
        await callback.answer("Package not found.", show_alert=True)
        return
    text, kb = _build_single_package_view(pkg)
    await _safe_edit(callback.message, text, kb)
    await callback.answer()


@admin_router.callback_query(F.data.startswith("admin:orders:pkgtoggle:"))
async def cb_admin_order_pkg_toggle(callback: CallbackQuery, db: Database) -> None:
    if not callback.message:
        return
    pid = int(callback.data.split(":")[-1])
    new_state = await db.toggle_order_package(pid)
    pkg = await db.get_order_package(pid)
    if pkg:
        text, kb = _build_single_package_view(pkg)
        await _safe_edit(callback.message, text, kb)
    await callback.answer(f"Package is now {'ACTIVE' if new_state else 'DISABLED'}.")


@admin_router.callback_query(F.data.startswith("admin:orders:pkgedit:"))
async def cb_admin_order_pkg_edit(callback: CallbackQuery, state: FSMContext) -> None:
    if not callback.message:
        return
    parts = callback.data.split(":")
    pid = int(parts[3])
    field = parts[4]
    await state.set_state(AdminStates.order_pkg_edit_value)
    await state.update_data(pkg_id=pid, pkg_field=field)

    prompts = {
        "price_per_1k": "Enter new <b>Price per 1,000</b> in USDT (e.g. <code>18.50</code>):",
        "default_worker_reward": "Enter new <b>Default Worker Reward</b> in USDT (e.g. <code>0.0060</code>):",
        "min_qty": "Enter new <b>Minimum Quantity</b> integer (e.g. <code>50</code>):",
        "max_qty": "Enter new <b>Maximum Quantity</b> integer (e.g. <code>50000</code>):",
    }
    await _safe_edit(
        callback.message,
        f"{e('edit')} <b>Edit Package Field</b>\n\n{prompts.get(field, 'Enter new value:')}",
        InlineKeyboardMarkup(
            inline_keyboard=[[btn("Cancel", callback_data=f"admin:orders:pkg:{pid}", style="danger", emoji_key="back")]]
        ),
    )
    await callback.answer()


@admin_router.message(AdminStates.order_pkg_edit_value)
async def msg_admin_order_pkg_edit(message: Message, db: Database, state: FSMContext) -> None:
    data = await state.get_data()
    pid = int(data.get("pkg_id", 0))
    field = str(data.get("pkg_field", ""))
    raw = (message.text or "").strip().replace("$", "")

    kwargs: dict[str, Any] = {}
    try:
        if field in ("price_per_1k", "default_worker_reward"):
            val = Decimal(raw)
            if val <= 0:
                raise ValueError()
            kwargs[field] = val
        elif field in ("min_qty", "max_qty"):
            val_int = int(raw)
            if val_int < 1:
                raise ValueError()
            kwargs[field] = val_int
        else:
            await state.clear()
            await message.answer("Unknown package field.")
            return
    except (InvalidOperation, ValueError):
        await message.answer("⚠️ Invalid value. Please send a valid positive number.")
        return

    await state.clear()
    pkg = await db.update_order_package(pid, **kwargs)
    if not pkg:
        await message.answer("Package not found.")
        return
    text, kb = _build_single_package_view(pkg)
    await message.answer(text, reply_markup=kb, disable_web_page_preview=True)


# ------------------------------------------------------------------
# Add-on Surcharges & Receiving Payment Wallets
# ------------------------------------------------------------------
async def _build_order_addons_view(db: Database) -> tuple[str, InlineKeyboardMarkup]:
    settings = await db.get_all_settings()
    lines = [f"{e('sparkles')} <b>Order Add-on Surcharges &amp; Fees</b>\n", "<blockquote>"]
    rows = []
    for key, (label, kind, _hint) in ORDER_ADDON_SETTINGS_META.items():
        val = settings.get(key, "0")
        disp = f"${val} USDT" if kind == "usdt" else f"+{val}%"
        lines.append(f"• <b>{escape(label)}:</b> <code>{escape(disp)}</code>")
        rows.append([
            btn(f"{label}: {disp}", callback_data=f"admin:orders:setedit:{key}:addons", style="primary")
        ])
    lines.append("</blockquote>")
    rows.append([btn("Back to Orders Hub", callback_data="admin:orders", style="danger", emoji_key="back")])
    return "\n".join(lines), InlineKeyboardMarkup(inline_keyboard=rows)


async def _build_order_wallets_view(db: Database) -> tuple[str, InlineKeyboardMarkup]:
    settings = await db.get_all_settings()
    bep20 = settings.get("order_payment_bep20_address", "") or "Not set"
    uid = settings.get("order_payment_binance_uid", "") or "Not set"
    note = settings.get("order_payment_note", "") or "Not set"

    text = (
        f"{e('wallet')} <b>Receiving Payment Wallets (Client Checkout)</b>\n\n"
        f"<blockquote>"
        f"🌐 <b>USDT BEP-20 Wallet:</b>\n<code>{escape(bep20)}</code>\n\n"
        f"🟡 <b>Binance Pay UID:</b> <code>{escape(uid)}</code>\n\n"
        f"📝 <b>Checkout Note:</b>\n{escape(note)}"
        f"</blockquote>"
    )
    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [btn("Edit BEP-20 Wallet", callback_data="admin:orders:setedit:order_payment_bep20_address:wallets", style="primary", emoji_key="wallet")],
            [btn("Edit Binance Pay UID", callback_data="admin:orders:setedit:order_payment_binance_uid:wallets", style="primary", emoji_key="usdt")],
            [btn("Edit Payment Note", callback_data="admin:orders:setedit:order_payment_note:wallets", style="primary", emoji_key="edit")],
            [btn("Back to Orders Hub", callback_data="admin:orders", style="danger", emoji_key="back")],
        ]
    )
    return text, kb


@admin_router.callback_query(StateFilter("*"), F.data == "admin:orders:addons")
async def cb_admin_order_addons(callback: CallbackQuery, db: Database, state: FSMContext) -> None:
    await state.clear()
    if callback.message:
        text, kb = await _build_order_addons_view(db)
        await _safe_edit(callback.message, text, kb)
    await callback.answer()


@admin_router.callback_query(StateFilter("*"), F.data == "admin:orders:wallets")
async def cb_admin_order_wallets(callback: CallbackQuery, db: Database, state: FSMContext) -> None:
    await state.clear()
    if callback.message:
        text, kb = await _build_order_wallets_view(db)
        await _safe_edit(callback.message, text, kb)
    await callback.answer()


@admin_router.callback_query(F.data.startswith("admin:orders:setedit:"))
async def cb_admin_order_setting_edit(callback: CallbackQuery, state: FSMContext) -> None:
    if not callback.message:
        return
    parts = callback.data.split(":")
    key = parts[3]
    back_section = parts[4] if len(parts) > 4 else "addons"

    await state.set_state(AdminStates.order_setting_edit)
    await state.update_data(order_set_key=key, order_set_back=back_section)

    if key in ORDER_ADDON_SETTINGS_META:
        label, _kind, hint = ORDER_ADDON_SETTINGS_META[key]
        prompt = f"{e('edit')} <b>Edit {escape(label)}</b>\n\nSend a numeric value ({hint}):"
    elif key in ORDER_WALLET_SETTINGS_META:
        label, hint = ORDER_WALLET_SETTINGS_META[key]
        prompt = f"{e('edit')} <b>Edit {escape(label)}</b>\n\n{hint}"
    else:
        await callback.answer("Unknown setting.", show_alert=True)
        return

    back_cb = "admin:orders:wallets" if back_section == "wallets" else "admin:orders:addons"
    await _safe_edit(
        callback.message,
        prompt,
        InlineKeyboardMarkup(
            inline_keyboard=[[btn("Cancel", callback_data=back_cb, style="danger", emoji_key="back")]]
        ),
    )
    await callback.answer()


@admin_router.message(AdminStates.order_setting_edit)
async def msg_admin_order_setting_edit(
    message: Message, db: Database, state: FSMContext
) -> None:
    data = await state.get_data()
    key = str(data.get("order_set_key", ""))
    back_section = str(data.get("order_set_back", "addons"))
    raw = (message.text or "").strip()

    if key in ORDER_ADDON_SETTINGS_META:
        cleaned = raw.replace("%", "").replace("$", "").strip()
        try:
            val = Decimal(cleaned)
            if val < 0:
                raise ValueError()
        except (InvalidOperation, ValueError):
            await message.answer("⚠️ Please send a valid non-negative number.")
            return
        await db.set_setting(key, f"{val:g}" if ORDER_ADDON_SETTINGS_META[key][1] == "pct" else f"{val:.2f}")
    elif key in ORDER_WALLET_SETTINGS_META:
        new_val = "" if raw.lower() == "clear" else raw
        await db.set_setting(key, new_val)
    else:
        await state.clear()
        await message.answer("Unknown setting.")
        return

    await state.clear()
    if back_section == "wallets":
        text, kb = await _build_order_wallets_view(db)
    else:
        text, kb = await _build_order_addons_view(db)
    await message.answer(text, reply_markup=kb, disable_web_page_preview=True)


# ==================================================================
# Phase XR-1: xRocket Pay API Auto-Payout Hub & 1-Tap Payout Handler
# ==================================================================
def _xrocket_cancel_kb(back_cb: str = "admin:xrocket") -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [btn("Cancel", callback_data=back_cb, style="danger", emoji_key="back")]
        ]
    )


async def _build_xrocket_hub(
    db: Database,
    extra_banner: str = "",
) -> tuple[str, InlineKeyboardMarkup]:
    cfg = await get_xrocket_settings(db)
    enabled = cfg["enabled"] == "true"
    mode = cfg["payout_mode"]
    require_organic = cfg["require_organic"] == "true"
    api_key_masked = mask_secret_tail(cfg["api_key"])
    webhook_secret_label = "Custom Set" if cfg["webhook_secret"] else "Using API Key HMAC"
    base_host = (config.webhook_url or "").strip().rstrip("/") or "https://your-domain.onrender.com"
    webhook_url = f"{base_host}/webhook/xrocket"

    try:
        min_wd = Decimal(cfg["min_withdraw"])
    except Exception:
        min_wd = Decimal("0.10")
    try:
        max_cap = Decimal(cfg["max_auto_amount"])
    except Exception:
        max_cap = Decimal("2.00")
    try:
        fee_pct = Decimal(cfg["fee_pct"])
    except Exception:
        fee_pct = Decimal("0")
    try:
        fee_fixed = Decimal(cfg.get("fee_fixed", "0"))
    except Exception:
        fee_fixed = Decimal("0")

    mode_display = (
        f"Instant Auto (Organic ≤ ${max_cap:.2f})"
        if mode == "auto_guarded"
        else "1-Tap Admin Approve"
    )
    status_display = f"{e('status_on')} ON" if enabled else f"{e('status_off')} OFF"
    banner_block = f"{extra_banner}\n\n" if extra_banner else ""

    text = (
        f"{e('rocket')} <b>xRocket Auto-Payout Hub</b>\n\n"
        f"{banner_block}"
        f"<blockquote>"
        f"<b>Status:</b> <b>{status_display}</b>\n"
        f"<b>API Key:</b> <code>{escape(api_key_masked)}</code>\n"
        f"<b>Payout Mode:</b> <b>{escape(mode_display)}</b>\n"
        f"<b>Min Withdraw:</b> <code>${min_wd:.2f}</code> | "
        f"<b>Auto-Payout Max Cap:</b> <code>${max_cap:.2f}</code>\n"
        f"<b>xRocket Fee:</b> <code>{fee_pct:g}% + ${fee_fixed:.4f}</code>\n"
        f"<b>Organic-Only Auto Guard:</b> <b>{'ON' if require_organic else 'OFF'}</b>\n"
        f"<b>API Base URL:</b> <code>{escape(cfg['api_base_url'])}</code>\n"
        f"<b>Webhook URL:</b> <code>{escape(webhook_url)}</code>\n"
        f"<b>Webhook Secret:</b> <b>{webhook_secret_label}</b>"
        f"</blockquote>"
    )

    markup = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                btn(
                    f"xRocket: {'ON' if enabled else 'OFF'}",
                    callback_data="admin:xr:toggle_enabled",
                    style="success" if enabled else "danger",
                    emoji_key="status_on" if enabled else "status_off",
                ),
                btn(
                    f"Mode: {'Auto' if mode == 'auto_guarded' else 'Manual'}",
                    callback_data="admin:xr:toggle_mode",
                    style="primary",
                    emoji_key="refresh",
                ),
            ],
            [
                btn(
                    "Set API Key",
                    callback_data="admin:xr:set_api_key",
                    style="primary",
                    emoji_key="settings",
                ),
                btn(
                    "Test API & Balance",
                    callback_data="admin:xr:test_api",
                    style="success",
                    emoji_key="money_bag",
                ),
            ],
            [
                btn(
                    "Set Min Withdraw",
                    callback_data="admin:xr:set_min",
                    style="primary",
                    emoji_key="usdt",
                ),
                btn(
                    "Set Max Auto Cap",
                    callback_data="admin:xr:set_cap",
                    style="primary",
                    emoji_key="withdraw",
                ),
            ],
            [
                btn(
                    "Set xRocket Fee %",
                    callback_data="admin:xr:set_fee_pct",
                    style="primary",
                    emoji_key="settings",
                ),
                btn(
                    "Set xRocket Flat Fee ($)",
                    callback_data="admin:xr:set_fee_fixed",
                    style="primary",
                    emoji_key="usdt",
                ),
            ],
            [
                btn(
                    f"Organic Auto Guard: {'ON' if require_organic else 'OFF'}",
                    callback_data="admin:xr:toggle_organic",
                    style="success" if require_organic else "danger",
                    emoji_key="shield",
                ),
                btn(
                    "Set / Generate Webhook Secret",
                    callback_data="admin:xr:webhook_secret",
                    style="primary",
                    emoji_key="tx_hash",
                ),
            ],
            [
                btn(
                    "Set Stats Timezone 🌍",
                    callback_data="admin:payouts:tz",
                    style="primary",
                    emoji_key="clock",
                ),
                btn(
                    "Edit API Base URL",
                    callback_data="admin:xr:set_base_url",
                    style="primary",
                    emoji_key="settings",
                ),
            ],
            [
                btn(
                    "Payout Hub",
                    callback_data="admin:payouts",
                    style="primary",
                    emoji_key="withdraw",
                ),
                btn(
                    "Back to Admin",
                    callback_data="menu:admin",
                    style="danger",
                    emoji_key="back",
                ),
            ],
        ]
    )
    return text, markup


@admin_router.callback_query(StateFilter("*"), F.data == "admin:xrocket")
async def cb_admin_xrocket_hub(
    callback: CallbackQuery, db: Database, state: FSMContext
) -> None:
    await state.clear()
    if callback.message:
        text, kb = await _build_xrocket_hub(db)
        await _safe_edit(callback.message, text, kb)
    await callback.answer()


@admin_router.callback_query(F.data == "admin:xr:toggle_enabled")
async def cb_admin_xr_toggle_enabled(callback: CallbackQuery, db: Database) -> None:
    cfg = await get_xrocket_settings(db)
    cur = cfg["enabled"] == "true"
    if not cur and not cfg["api_key"]:
        await callback.answer("Please set the xRocket API Key first before turning ON!", show_alert=True)
        return
    nxt = "false" if cur else "true"
    await db.set_setting("xrocket_enabled", nxt)
    await db.invalidate_settings_cache()
    await publish_global_event("settings_updated", {"section": "payments"})
    if callback.message:
        text, kb = await _build_xrocket_hub(db)
        await _safe_edit(callback.message, text, kb)
    await callback.answer(f"xRocket Auto-Payout turned {'ON' if nxt == 'true' else 'OFF'}.")


@admin_router.callback_query(F.data == "admin:xr:toggle_mode")
async def cb_admin_xr_toggle_mode(callback: CallbackQuery, db: Database) -> None:
    cfg = await get_xrocket_settings(db)
    nxt = "manual_approve" if cfg["payout_mode"] == "auto_guarded" else "auto_guarded"
    await db.set_setting("xrocket_payout_mode", nxt)
    await db.invalidate_settings_cache()
    await publish_global_event("settings_updated", {"section": "payments"})
    if callback.message:
        text, kb = await _build_xrocket_hub(db)
        await _safe_edit(callback.message, text, kb)
    await callback.answer(
        "Mode switched to Instant Auto (Guarded)." if nxt == "auto_guarded" else "Mode switched to 1-Tap Admin Approve."
    )


@admin_router.callback_query(F.data == "admin:xr:toggle_organic")
async def cb_admin_xr_toggle_organic(callback: CallbackQuery, db: Database) -> None:
    cfg = await get_xrocket_settings(db)
    cur = cfg["require_organic"] == "true"
    nxt = "false" if cur else "true"
    await db.set_setting("xrocket_require_organic", nxt)
    await db.invalidate_settings_cache()
    if callback.message:
        text, kb = await _build_xrocket_hub(db)
        await _safe_edit(callback.message, text, kb)
    await callback.answer(f"Organic Auto Guard turned {'ON' if nxt == 'true' else 'OFF'}.")


@admin_router.callback_query(F.data == "admin:xr:test_api")
async def cb_admin_xr_test_api(callback: CallbackQuery, db: Database) -> None:
    await callback.answer("Checking xRocket Pay API & live wallet balance...")
    res = await check_xrocket_connection(db)
    if res.get("ok"):
        balances = res.get("balances") or {}
        usdt_bal = balances.get("USDT", 0.0)
        other_parts = [
            f"{k}: <code>{v:.4f}</code>"
            for k, v in balances.items()
            if k != "USDT" and v > 0
        ][:5]
        other_line = f"\n<b>Other Assets:</b> {' | '.join(other_parts)}" if other_parts else ""
        banner = (
            f"{e('success')} <b>xRocket API Connected!</b>\n"
            f"<blockquote>"
            f"<b>App:</b> <b>{escape(str(res.get('app_name') or 'xRocket'))}</b>\n"
            f"{e('usdt')} <b>Available USDT Balance:</b> <code>${usdt_bal:.4f} USDT</code>"
            f"{other_line}"
            f"</blockquote>"
        )
    else:
        banner = (
            f"{e('error')} <b>xRocket API Check Failed</b>\n"
            f"<blockquote><code>{escape(str(res.get('error') or 'Unknown error'))}</code></blockquote>"
        )
    if callback.message:
        text, kb = await _build_xrocket_hub(db, extra_banner=banner)
        await _safe_edit(callback.message, text, kb)


@admin_router.callback_query(F.data == "admin:xr:set_api_key")
async def cb_admin_xr_set_api_key(
    callback: CallbackQuery, state: FSMContext
) -> None:
    await state.set_state(AdminStates.xr_api_key)
    if callback.message:
        await _safe_edit(
            callback.message,
            (
                f"{e('settings')} <b>Set xRocket Pay API Key</b>\n\n"
                f"<blockquote>Paste your <b>Rocket-Pay-Key</b> from @xRocket Pay.\n"
                f"Your message will be <b>immediately deleted</b> from chat for security.\n"
                f"Send <code>clear</code> to remove the stored key.</blockquote>"
            ),
            _xrocket_cancel_kb("admin:xrocket"),
        )
    await callback.answer()


@admin_router.message(AdminStates.xr_api_key)
async def msg_admin_xr_api_key(
    message: Message, db: Database, state: FSMContext
) -> None:
    raw = (message.text or "").strip()
    # Immediately delete the message containing the API key for security
    try:
        await message.delete()
    except Exception:
        pass

    if not raw:
        await message.answer(
            f"{e('warning')} Please send a valid API key or tap Cancel.",
            reply_markup=_xrocket_cancel_kb("admin:xrocket"),
        )
        return

    if raw.lower() == "clear":
        await db.set_setting("xrocket_api_key", "")
        await db.set_setting("xrocket_enabled", "false")
        banner = f"{e('warning')} <b>API Key cleared</b> and xRocket Auto-Payout switched OFF."
    else:
        await db.set_setting("xrocket_api_key", raw)
        banner = f"{e('success')} <b>API Key saved securely</b> (<code>{escape(mask_secret_tail(raw))}</code>)."

    await db.invalidate_settings_cache()
    await publish_global_event("settings_updated", {"section": "payments"})
    await state.clear()
    text, kb = await _build_xrocket_hub(db, extra_banner=banner)
    await message.answer(text, reply_markup=kb, disable_web_page_preview=True)


@admin_router.callback_query(F.data == "admin:xr:set_min")
async def cb_admin_xr_set_min(callback: CallbackQuery, state: FSMContext) -> None:
    await state.set_state(AdminStates.xr_min_withdraw)
    if callback.message:
        await _safe_edit(
            callback.message,
            (
                f"{e('usdt')} <b>Set xRocket Minimum Withdrawal</b>\n\n"
                f"<blockquote>Enter the minimum USDT amount (e.g. <code>0.10</code>):</blockquote>"
            ),
            _xrocket_cancel_kb("admin:xrocket"),
        )
    await callback.answer()


@admin_router.message(AdminStates.xr_min_withdraw)
async def msg_admin_xr_min_withdraw(
    message: Message, db: Database, state: FSMContext
) -> None:
    raw = (message.text or "").replace("$", "").strip()
    try:
        val = Decimal(raw)
        if not val.is_finite() or val < Decimal("0.01"):
            raise ValueError()
    except (InvalidOperation, ValueError):
        await message.answer(
            f"{e('warning')} Please enter a valid amount ≥ 0.01 (e.g. <code>0.10</code>).",
            reply_markup=_xrocket_cancel_kb("admin:xrocket"),
        )
        return

    await db.set_setting("xrocket_min_withdraw", f"{val:.2f}")
    await db.invalidate_settings_cache()
    await publish_global_event("settings_updated", {"section": "payments"})
    await state.clear()
    text, kb = await _build_xrocket_hub(
        db, extra_banner=f"{e('success')} xRocket Min Withdraw updated to <code>${val:.2f}</code>."
    )
    await message.answer(text, reply_markup=kb, disable_web_page_preview=True)


@admin_router.callback_query(F.data == "admin:xr:set_cap")
async def cb_admin_xr_set_cap(callback: CallbackQuery, state: FSMContext) -> None:
    await state.set_state(AdminStates.xr_max_auto_amount)
    if callback.message:
        await _safe_edit(
            callback.message,
            (
                f"{e('withdraw')} <b>Set xRocket Auto-Payout Max Cap</b>\n\n"
                f"<blockquote>Withdrawals above this USDT cap will ALWAYS route to pending for 1-tap Admin approval.\n"
                f"Enter max auto-payout cap (e.g. <code>2.00</code>):</blockquote>"
            ),
            _xrocket_cancel_kb("admin:xrocket"),
        )
    await callback.answer()


@admin_router.message(AdminStates.xr_max_auto_amount)
async def msg_admin_xr_max_cap(
    message: Message, db: Database, state: FSMContext
) -> None:
    raw = (message.text or "").replace("$", "").strip()
    try:
        val = Decimal(raw)
        if not val.is_finite() or val < Decimal("0"):
            raise ValueError()
    except (InvalidOperation, ValueError):
        await message.answer(
            f"{e('warning')} Please enter a valid non-negative amount (e.g. <code>2.00</code>).",
            reply_markup=_xrocket_cancel_kb("admin:xrocket"),
        )
        return

    await db.set_setting("xrocket_max_auto_amount", f"{val:.2f}")
    await db.invalidate_settings_cache()
    await state.clear()
    text, kb = await _build_xrocket_hub(
        db, extra_banner=f"{e('success')} Auto-Payout Max Cap updated to <code>${val:.2f}</code>."
    )
    await message.answer(text, reply_markup=kb, disable_web_page_preview=True)


@admin_router.callback_query(F.data == "admin:xr:webhook_secret")
async def cb_admin_xr_webhook_secret_menu(
    callback: CallbackQuery, db: Database, state: FSMContext
) -> None:
    await state.clear()
    cfg = await get_xrocket_settings(db)
    has_custom = bool(cfg["webhook_secret"])
    text = (
        f"{e('tx_hash')} <b>xRocket Webhook Secret</b>\n\n"
        f"<blockquote>"
        f"<b>Current Mode:</b> <b>{'Custom Secret Set' if has_custom else 'Using API Key HMAC (xRocket Default)'}</b>\n\n"
        f"xRocket Pay signs webhooks using <code>HMAC-SHA256(body, SHA256(api_key))</code> by default. "
        f"You can optionally set or auto-generate a custom secret as an additional accepted signing key."
        f"</blockquote>"
    )
    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                btn(
                    "Auto-Generate Secret",
                    callback_data="admin:xr:ws_autogen",
                    style="success",
                    emoji_key="sparkles",
                ),
                btn(
                    "Enter Custom Secret",
                    callback_data="admin:xr:ws_custom",
                    style="primary",
                    emoji_key="settings",
                ),
            ],
            [
                btn(
                    "Clear Custom Secret",
                    callback_data="admin:xr:ws_clear",
                    style="danger",
                    emoji_key="error",
                ),
                btn("Back to xRocket Hub", callback_data="admin:xrocket", style="primary", emoji_key="back"),
            ],
        ]
    )
    if callback.message:
        await _safe_edit(callback.message, text, kb)
    await callback.answer()


@admin_router.callback_query(F.data == "admin:xr:ws_autogen")
async def cb_admin_xr_ws_autogen(callback: CallbackQuery, db: Database) -> None:
    new_secret = secrets.token_hex(24)
    await db.set_setting("xrocket_webhook_secret", new_secret)
    await db.invalidate_settings_cache()
    banner = (
        f"{e('success')} <b>Generated Custom Webhook Secret:</b>\n"
        f"<blockquote><code>{escape(new_secret)}</code></blockquote>"
    )
    if callback.message:
        text, kb = await _build_xrocket_hub(db, extra_banner=banner)
        await _safe_edit(callback.message, text, kb)
    await callback.answer("New webhook secret generated!")


@admin_router.callback_query(F.data == "admin:xr:ws_clear")
async def cb_admin_xr_ws_clear(callback: CallbackQuery, db: Database) -> None:
    await db.set_setting("xrocket_webhook_secret", "")
    await db.invalidate_settings_cache()
    if callback.message:
        text, kb = await _build_xrocket_hub(
            db, extra_banner=f"{e('success')} Custom webhook secret cleared (using API Key HMAC)."
        )
        await _safe_edit(callback.message, text, kb)
    await callback.answer("Custom secret cleared.")


@admin_router.callback_query(F.data == "admin:xr:ws_custom")
async def cb_admin_xr_ws_custom(callback: CallbackQuery, state: FSMContext) -> None:
    await state.set_state(AdminStates.xr_webhook_secret)
    if callback.message:
        await _safe_edit(
            callback.message,
            (
                f"{e('tx_hash')} <b>Enter Custom Webhook Secret</b>\n\n"
                f"<blockquote>Send your custom webhook secret string.\n"
                f"Your message will be immediately deleted from chat for security.</blockquote>"
            ),
            _xrocket_cancel_kb("admin:xrocket"),
        )
    await callback.answer()


@admin_router.message(AdminStates.xr_webhook_secret)
async def msg_admin_xr_webhook_secret(
    message: Message, db: Database, state: FSMContext
) -> None:
    raw = (message.text or "").strip()
    try:
        await message.delete()
    except Exception:
        pass
    if not raw:
        await message.answer(
            f"{e('warning')} Please send a non-empty secret or tap Cancel.",
            reply_markup=_xrocket_cancel_kb("admin:xrocket"),
        )
        return
    await db.set_setting("xrocket_webhook_secret", raw)
    await db.invalidate_settings_cache()
    await state.clear()
    text, kb = await _build_xrocket_hub(
        db, extra_banner=f"{e('success')} Custom Webhook Secret saved securely."
    )
    await message.answer(text, reply_markup=kb, disable_web_page_preview=True)


@admin_router.callback_query(F.data == "admin:xr:set_base_url")
async def cb_admin_xr_set_base_url(callback: CallbackQuery, state: FSMContext) -> None:
    await state.set_state(AdminStates.xr_api_base_url)
    if callback.message:
        await _safe_edit(
            callback.message,
            (
                f"{e('settings')} <b>Edit xRocket API Base URL</b>\n\n"
                f"<blockquote>Send the base URL (default: <code>{escape(DEFAULT_XROCKET_BASE_URL)}</code>).\n"
                f"Send <code>reset</code> to restore default.</blockquote>"
            ),
            _xrocket_cancel_kb("admin:xrocket"),
        )
    await callback.answer()


@admin_router.message(AdminStates.xr_api_base_url)
async def msg_admin_xr_base_url(
    message: Message, db: Database, state: FSMContext
) -> None:
    raw = (message.text or "").strip()
    if raw.lower() == "reset":
        url = DEFAULT_XROCKET_BASE_URL
    else:
        url = raw.rstrip("/")
        if not (url.startswith("https://") or url.startswith("http://")):
            await message.answer(
                f"{e('warning')} URL must start with <code>https://</code> (or send <code>reset</code>).",
                reply_markup=_xrocket_cancel_kb("admin:xrocket"),
            )
            return

    await db.set_setting("xrocket_api_base_url", url)
    await db.invalidate_settings_cache()
    await state.clear()
    text, kb = await _build_xrocket_hub(
        db, extra_banner=f"{e('success')} API Base URL updated to <code>{escape(url)}</code>."
    )
    await message.answer(text, reply_markup=kb, disable_web_page_preview=True)


@admin_router.callback_query(StateFilter("*"), F.data.startswith("wd_xrocket_pay:"))
async def cb_wd_xrocket_pay(
    callback: CallbackQuery, bot: Bot, db: Database, state: FSMContext
) -> None:
    raw_id = callback.data.split(":", 1)[1]
    if not raw_id.isdigit():
        await callback.answer("Invalid withdrawal ID.", show_alert=True)
        return
    wd_id = int(raw_id)
    await callback.answer("Sending payout via xRocket Pay API...")

    admin_id = callback.from_user.id if callback.from_user else None
    admin_name = _admin_label(callback.from_user)
    res = await execute_xrocket_payout(
        db,
        bot,
        wd_id,
        force_admin=True,
        admin_id=admin_id,
        admin_name=admin_name,
    )
    status = res.get("status")
    if res.get("ok") and status in ("paid", "approved"):
        ext_id = res.get("external_payout_id") or res.get("client_payout_id") or "N/A"
        banner = (
            f"{e('success')} <b>Withdrawal #{wd_id} Paid via xRocket!</b> "
            f"(Ref: <code>{escape(str(ext_id))}</code> • by <b>{escape(admin_name)}</b>)"
        )
    elif res.get("ok") and status == "processing":
        ext_id = res.get("external_payout_id") or res.get("client_payout_id") or "N/A"
        banner = (
            f"{e('clock')} <b>Withdrawal #{wd_id} Processing on xRocket</b> "
            f"(Ref: <code>{escape(str(ext_id))}</code>)"
        )
    else:
        err = str(res.get("error") or "Unknown error")
        banner = (
            f"{e('error')} <b>xRocket Payout #{wd_id} Failed</b> (kept pending): "
            f"<code>{escape(err[:160])}</code>"
        )

    if callback.message:
        pq = await _get_pq_filter(state)
        text, kb, pq_saved = await _render_pq_card(db, pq, extra_banner=banner)
        await _save_pq_filter(state, pq_saved)
        await _safe_edit(callback.message, text, kb)


# ==================================================================
# Phase F-1: TM Shop & Swap Hub + Promo Codes Dropper Hub
# ==================================================================
_TM_SHOP_EDIT_META: dict[str, tuple[str, str]] = {
    "tm_swap_rate_tm_per_usdt": ("Swap Rate (TM per $1 USDT)", "int"),
    "tm_swap_global_daily_cap_usdt": ("Global Daily Swap Cap ($ USDT)", "dec"),
    "tm_swap_user_daily_cap_usdt": ("User Daily Swap Cap ($ USDT)", "dec"),
    "tm_freeze_cost": ("Streak Freeze Shield Cost (TM)", "int"),
    "tm_booster_cost": ("24h Reward Booster Cost (TM)", "int"),
    "tm_booster_pct": ("Reward Booster Bonus (%)", "int"),
    "tm_crate_cost": ("Lucky Mystery Crate Cost (TM)", "int"),
}


async def _build_tm_shop_admin_hub(
    db: Database,
    banner: str = "",
) -> tuple[str, InlineKeyboardMarkup]:
    from streak_service import get_local_today
    from tm_shop_service import get_tm_shop_config

    settings = await db.get_all_settings()
    cfg = get_tm_shop_config(settings)
    today = get_local_today(cfg["timezone"])
    stats = await db.get_tm_shop_admin_stats(today)

    today_usdt = Decimal(stats.get("today_usdt_swapped") or 0)
    today_tm = Decimal(stats.get("today_tm_burned") or 0)
    global_cap = cfg["swap_global_daily_cap_usdt"]
    user_cap = cfg["swap_user_daily_cap_usdt"]
    active_boosters = int(stats.get("active_boosters") or 0)
    shields_sold = int(stats.get("shields_sold") or 0)
    crates_opened = int(stats.get("crates_opened") or 0)
    banner_block = f"{banner}\n\n" if banner else ""

    text = (
        f"{e('coin')} <b>TM Shop &amp; Exchange Vault Hub</b>\n\n"
        f"{banner_block}"
        f"<blockquote>"
        f"{e('usdt')} <b>Today's Swap Pool:</b> <code>${today_usdt:.4f} / ${global_cap:.2f}</code>\n"
        f"{e('fire')} <b>TM Burned Today:</b> <code>{today_tm:.0f} TM</code>\n"
        f"{e('bolt')} <b>Active Boosters:</b> <b>{active_boosters}</b> | "
        f"{e('shield')} <b>Shields Sold:</b> <b>{shields_sold}</b> | "
        f"{e('gift')} <b>Crates Opened:</b> <b>{crates_opened}</b>\n\n"
        f"<b>Swap Rate:</b> <code>{cfg['swap_rate_tm_per_usdt']:,} TM = $1.00</code> (Min: <code>{cfg['swap_min_tm']} TM</code>)\n"
        f"<b>User Daily Cap:</b> <code>${user_cap:.2f}</code> | <b>Organic-Only Swap:</b> <b>{'ON' if cfg['swap_organic_only'] else 'OFF'}</b>\n"
        f"<b>Costs:</b> Shield <code>{cfg['freeze_cost']} TM</code> | Booster (+{cfg['booster_pct']}%/{cfg['booster_hours']}h) <code>{cfg['booster_cost']} TM</code> | Crate <code>{cfg['crate_cost']} TM</code>"
        f"</blockquote>"
    )
    markup = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                btn(
                    f"TM Shop: {'ON' if cfg['enabled'] else 'OFF'}",
                    callback_data="admin:tmshop:toggle:tm_shop_enabled",
                    style="success" if cfg["enabled"] else "danger",
                    emoji_key="status_on" if cfg["enabled"] else "status_off",
                ),
                btn(
                    f"USDT Swap: {'ON' if cfg['swap_enabled'] else 'OFF'}",
                    callback_data="admin:tmshop:toggle:tm_swap_enabled",
                    style="success" if cfg["swap_enabled"] else "danger",
                    emoji_key="status_on" if cfg["swap_enabled"] else "status_off",
                ),
            ],
            [
                btn(
                    f"Mystery Crate: {'ON' if cfg['crate_enabled'] else 'OFF'}",
                    callback_data="admin:tmshop:toggle:tm_crate_enabled",
                    style="success" if cfg["crate_enabled"] else "danger",
                    emoji_key="gift",
                ),
                btn(
                    f"Swap Organic-Only: {'ON' if cfg['swap_organic_only'] else 'OFF'}",
                    callback_data="admin:tmshop:toggle:tm_swap_organic_only",
                    style="success" if cfg["swap_organic_only"] else "danger",
                    emoji_key="shield",
                ),
            ],
            [
                btn("Edit Swap Rate (TM/$1)", callback_data="admin:tmshop:edit:tm_swap_rate_tm_per_usdt", style="primary", emoji_key="usdt"),
                btn("Edit Global Daily Cap ($)", callback_data="admin:tmshop:edit:tm_swap_global_daily_cap_usdt", style="primary", emoji_key="money_bag"),
            ],
            [
                btn("Edit User Daily Cap ($)", callback_data="admin:tmshop:edit:tm_swap_user_daily_cap_usdt", style="primary", emoji_key="withdraw"),
                btn("Edit Shield / Booster / Crate", callback_data="admin:tmshop:costs", style="primary", emoji_key="settings"),
            ],
            [
                btn("Promo Codes Hub", callback_data="admin:promos", style="success", emoji_key="gift"),
                btn("Back to Admin", callback_data="menu:admin", style="danger", emoji_key="back"),
            ],
        ]
    )
    return text, markup


@admin_router.callback_query(StateFilter("*"), F.data == "admin:tmshop")
async def cb_admin_tmshop_hub(
    callback: CallbackQuery, db: Database, state: FSMContext
) -> None:
    await state.clear()
    if callback.message:
        text, kb = await _build_tm_shop_admin_hub(db)
        await _safe_edit(callback.message, text, kb)
    await callback.answer()


@admin_router.callback_query(F.data.startswith("admin:tmshop:toggle:"))
async def cb_admin_tmshop_toggle(callback: CallbackQuery, db: Database) -> None:
    key = (callback.data or "").split(":")[-1].strip()
    if key not in ("tm_shop_enabled", "tm_swap_enabled", "tm_crate_enabled", "tm_swap_organic_only"):
        await callback.answer("Unknown toggle.", show_alert=True)
        return
    cur = (await db.get_setting(key, "true")).lower() == "true"
    nxt = "false" if cur else "true"
    await db.set_setting(key, nxt)
    await db.invalidate_settings_cache()
    await publish_global_event("settings_updated", {"section": "tm_shop"})
    if callback.message:
        text, kb = await _build_tm_shop_admin_hub(db)
        await _safe_edit(callback.message, text, kb)
    await callback.answer(f"Updated to {'ON' if nxt == 'true' else 'OFF'}.")


@admin_router.callback_query(F.data == "admin:tmshop:costs")
async def cb_admin_tmshop_costs(callback: CallbackQuery, db: Database) -> None:
    from tm_shop_service import get_tm_shop_config

    cfg = get_tm_shop_config(await db.get_all_settings())
    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                btn(f"Shield Cost ({cfg['freeze_cost']} TM)", callback_data="admin:tmshop:edit:tm_freeze_cost", style="primary", emoji_key="shield"),
                btn(f"Crate Cost ({cfg['crate_cost']} TM)", callback_data="admin:tmshop:edit:tm_crate_cost", style="primary", emoji_key="gift"),
            ],
            [
                btn(f"Booster Cost ({cfg['booster_cost']} TM)", callback_data="admin:tmshop:edit:tm_booster_cost", style="primary", emoji_key="bolt"),
                btn(f"Booster Bonus (+{cfg['booster_pct']}%)", callback_data="admin:tmshop:edit:tm_booster_pct", style="primary", emoji_key="sparkles"),
            ],
            [btn("Back to TM Shop Hub", callback_data="admin:tmshop", style="danger", emoji_key="back")],
        ]
    )
    if callback.message:
        await _safe_edit(
            callback.message,
            f"{e('settings')} <b>Edit Shield / Booster / Crate Costs</b>\n\n"
            f"<blockquote>Select an item below to update its TM price or bonus %:</blockquote>",
            kb,
        )
    await callback.answer()


@admin_router.callback_query(F.data.startswith("admin:tmshop:edit:"))
async def cb_admin_tmshop_edit_start(
    callback: CallbackQuery, state: FSMContext
) -> None:
    key = (callback.data or "").split(":")[-1].strip()
    if key not in _TM_SHOP_EDIT_META:
        await callback.answer("Unknown setting.", show_alert=True)
        return
    label, _kind = _TM_SHOP_EDIT_META[key]
    await state.set_state(AdminStates.tm_shop_edit_setting)
    await state.update_data(tm_shop_edit_key=key)
    if callback.message:
        await _safe_edit(
            callback.message,
            f"{e('settings')} <b>Edit {escape(label)}</b>\n\n"
            f"<blockquote>Send the new numeric value:</blockquote>",
            InlineKeyboardMarkup(
                inline_keyboard=[[btn("Cancel", callback_data="admin:tmshop", style="danger", emoji_key="back")]]
            ),
        )
    await callback.answer()


@admin_router.message(AdminStates.tm_shop_edit_setting)
async def msg_admin_tmshop_edit_save(
    message: Message, db: Database, state: FSMContext
) -> None:
    data = await state.get_data()
    key = str(data.get("tm_shop_edit_key") or "")
    if key not in _TM_SHOP_EDIT_META:
        await state.clear()
        await message.answer("Setting session expired.")
        return
    label, kind = _TM_SHOP_EDIT_META[key]
    raw = (message.text or "").replace("$", "").replace("%", "").replace(",", "").strip()
    try:
        val = Decimal(raw)
        if not val.is_finite() or val <= 0:
            raise ValueError()
    except (InvalidOperation, ValueError):
        await message.answer(f"{e('warning')} Please send a valid positive number.")
        return

    formatted = str(int(val)) if kind == "int" else f"{val:.2f}"
    await db.set_setting(key, formatted)
    await db.invalidate_settings_cache()
    await publish_global_event("settings_updated", {"section": "tm_shop"})
    await state.clear()
    text, kb = await _build_tm_shop_admin_hub(
        db, banner=f"{e('check')} Updated <b>{escape(label)}</b> to <code>{formatted}</code>."
    )
    await message.answer(text, reply_markup=kb, disable_web_page_preview=True)


# ------------------------------------------------------------------
# Promo & Voucher Codes Hub (`admin:promos`)
# ------------------------------------------------------------------
async def _build_promos_hub(db: Database, banner: str = "") -> tuple[str, InlineKeyboardMarkup]:
    promos = await db.list_promo_codes(limit=15)
    rows = [
        [btn("Create New Promo Code ➕", callback_data="admin:promo:new", style="success", emoji_key="gift")]
    ]
    if not promos:
        body = "No promo codes created yet. Tap <b>Create New Promo Code</b> to drop your first voucher!"
    else:
        lines = []
        for p in promos:
            pid = int(p["id"])
            code = str(p["code"])
            rtype = str(p["reward_type"]).lower()
            ramt = Decimal(p["reward_amount"])
            r_lbl = f"+${ramt:.4f} USDT" if rtype == "usdt" else f"+{int(ramt)} TM"
            claimed = int(p["claimed_count"] or 0)
            max_c = int(p["max_claims"] or 0)
            active = bool(p["is_active"])
            exp = p.get("expires_at")
            exp_txt = (
                exp.astimezone(timezone.utc).strftime("%m-%d %H:%M UTC")
                if isinstance(exp, datetime)
                else "No Expiry"
            )
            st_icon = e("status_on") if active else e("status_off")
            lines.append(
                f"{st_icon} <code>{escape(code)}</code> — <b>{r_lbl}</b> | <code>{claimed}/{max_c}</code> | <i>{exp_txt}</i>"
            )
            rows.append(
                [
                    btn(
                        f"{code} ({claimed}/{max_c})",
                        callback_data=f"admin:promo:view:{pid}",
                        style="primary" if active else "danger",
                        emoji_key="status_on" if active else "status_off",
                    )
                ]
            )
        body = "\n".join(lines)

    rows.append(
        [
            btn("TM Shop Hub", callback_data="admin:tmshop", style="primary", emoji_key="coin"),
            btn("Back to Admin", callback_data="menu:admin", style="danger", emoji_key="back"),
        ]
    )
    banner_block = f"{banner}\n\n" if banner else ""
    text = (
        f"{e('gift')} <b>Promo &amp; Voucher Codes Hub</b>\n\n"
        f"{banner_block}"
        f"<blockquote>{body}</blockquote>"
    )
    return text, InlineKeyboardMarkup(inline_keyboard=rows)


@admin_router.callback_query(StateFilter("*"), F.data == "admin:promos")
async def cb_admin_promos_hub(
    callback: CallbackQuery, db: Database, state: FSMContext
) -> None:
    await state.clear()
    if callback.message:
        text, kb = await _build_promos_hub(db)
        await _safe_edit(callback.message, text, kb)
    await callback.answer()


@admin_router.callback_query(F.data.startswith("admin:promo:view:"))
async def cb_admin_promo_view(callback: CallbackQuery, db: Database) -> None:
    raw_id = (callback.data or "").split(":")[-1]
    if not raw_id.isdigit():
        await callback.answer("Invalid promo.", show_alert=True)
        return
    p = await db.get_promo_code_by_id(int(raw_id))
    if not p:
        await callback.answer("Promo code not found.", show_alert=True)
        return
    pid = int(p["id"])
    code = str(p["code"])
    rtype = str(p["reward_type"]).lower()
    ramt = Decimal(p["reward_amount"])
    r_lbl = f"+${ramt:.4f} USDT" if rtype == "usdt" else f"+{int(ramt)} TM"
    active = bool(p["is_active"])
    exp = p.get("expires_at")
    exp_txt = (
        exp.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
        if isinstance(exp, datetime)
        else "No Expiry"
    )
    req_lbl = {
        "none": "None",
        "min_tasks_today": f"{p.get('requirement_count', 1)} Task Today",
        "min_ads_today": f"{p.get('requirement_count', 1)} Ad Today",
    }.get(str(p.get("requirement_type") or "none"), "None")

    text = (
        f"{e('gift')} <b>Promo Code: <code>{escape(code)}</code></b>\n\n"
        f"<blockquote>"
        f"<b>Status:</b> {'Active' if active else 'Paused'}\n"
        f"<b>Reward:</b> <b>{r_lbl}</b>\n"
        f"<b>Claims:</b> <code>{int(p['claimed_count'] or 0)} / {int(p['max_claims'] or 0)}</code>\n"
        f"<b>Organic Only:</b> <b>{'ON' if p.get('organic_only') else 'OFF'}</b>\n"
        f"<b>Requirement:</b> <b>{req_lbl}</b>\n"
        f"<b>Expires:</b> <code>{exp_txt}</code>"
        f"</blockquote>"
    )
    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [btn("Copy Code", copy_text=code, style="primary", emoji_key="copy")],
            [
                btn(
                    "Pause" if active else "Resume",
                    callback_data=f"admin:promo:toggle:{pid}",
                    style="primary",
                    emoji_key="pause" if active else "play",
                ),
                btn("Delete / Expire", callback_data=f"admin:promo:del:{pid}", style="danger", emoji_key="stop"),
            ],
            [btn("Back to Promo Codes", callback_data="admin:promos", style="danger", emoji_key="back")],
        ]
    )
    if callback.message:
        await _safe_edit(callback.message, text, kb)
    await callback.answer()


@admin_router.callback_query(F.data.startswith("admin:promo:toggle:"))
async def cb_admin_promo_toggle(callback: CallbackQuery, db: Database) -> None:
    raw_id = (callback.data or "").split(":")[-1]
    if raw_id.isdigit():
        await db.toggle_promo_code_active(int(raw_id))
    await callback.answer("Promo status toggled.")
    await cb_admin_promo_view(callback, db)


@admin_router.callback_query(F.data.startswith("admin:promo:del:"))
async def cb_admin_promo_delete(callback: CallbackQuery, db: Database) -> None:
    raw_id = (callback.data or "").split(":")[-1]
    if raw_id.isdigit():
        await db.delete_promo_code(int(raw_id))
    await callback.answer("Promo code deleted.")
    if callback.message:
        text, kb = await _build_promos_hub(db, banner=f"{e('check')} Promo code deleted.")
        await _safe_edit(callback.message, text, kb)


# --- Create Promo Code FSM Wizard ---
@admin_router.callback_query(F.data == "admin:promo:new")
async def cb_admin_promo_new_start(callback: CallbackQuery, state: FSMContext) -> None:
    await state.set_state(AdminStates.promo_code_input)
    await state.update_data(
        promo_draft={
            "reward_type": "tm",
            "max_claims": 100,
            "organic_only": True,
            "requirement_type": "none",
            "requirement_count": 1,
            "expiry_hours": 24,
        }
    )
    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [btn("Auto-Generate Random Code", callback_data="admin:promo:autogen", style="success", emoji_key="sparkles")],
            [btn("Cancel", callback_data="admin:promos", style="danger", emoji_key="back")],
        ]
    )
    if callback.message:
        await _safe_edit(
            callback.message,
            f"{e('gift')} <b>Create Promo Code (Step 1/5)</b>\n\n"
            f"<blockquote>Send the promo code string (e.g. <code>WEEKEND50</code>) or tap <b>Auto-Generate Random Code</b>:</blockquote>",
            kb,
        )
    await callback.answer()


async def _show_promo_step2_reward_type(target_msg: Message, code: str, edit: bool = True) -> None:
    text = (
        f"{e('gift')} <b>Create Promo Code (Step 2/5)</b>\n\n"
        f"<blockquote><b>Code:</b> <code>{escape(code)}</code>\n"
        f"Choose the reward type for this voucher:</blockquote>"
    )
    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                btn("TM Token", callback_data="admin:promo:rtype:tm", style="success", emoji_key="coin"),
                btn("USDT Cash", callback_data="admin:promo:rtype:usdt", style="primary", emoji_key="usdt"),
            ],
            [btn("Cancel", callback_data="admin:promos", style="danger", emoji_key="back")],
        ]
    )
    if edit:
        await _safe_edit(target_msg, text, kb)
    else:
        await target_msg.answer(text, reply_markup=kb, disable_web_page_preview=True)


@admin_router.callback_query(F.data == "admin:promo:autogen")
async def cb_admin_promo_autogen(callback: CallbackQuery, state: FSMContext) -> None:
    from promo_service import generate_random_promo_code

    code = generate_random_promo_code()
    data = await state.get_data()
    draft = dict(data.get("promo_draft") or {})
    draft["code"] = code
    await state.update_data(promo_draft=draft)
    await state.set_state(None)
    if callback.message:
        await _show_promo_step2_reward_type(callback.message, code, edit=True)
    await callback.answer(f"Generated: {code}")


@admin_router.message(AdminStates.promo_code_input)
async def msg_admin_promo_code(message: Message, state: FSMContext) -> None:
    raw = (message.text or "").strip().upper().replace(" ", "")
    if not raw or len(raw) < 3 or len(raw) > 32:
        await message.answer(f"{e('warning')} Code must be 3–32 characters (letters/numbers).")
        return
    data = await state.get_data()
    draft = dict(data.get("promo_draft") or {})
    draft["code"] = raw
    await state.update_data(promo_draft=draft)
    await state.set_state(None)
    await _show_promo_step2_reward_type(message, raw, edit=False)


@admin_router.callback_query(F.data.startswith("admin:promo:rtype:"))
async def cb_admin_promo_rtype(callback: CallbackQuery, state: FSMContext) -> None:
    rtype = (callback.data or "").split(":")[-1].strip().lower()
    if rtype not in ("tm", "usdt"):
        rtype = "tm"
    data = await state.get_data()
    draft = dict(data.get("promo_draft") or {})
    draft["reward_type"] = rtype
    await state.update_data(promo_draft=draft)
    await state.set_state(AdminStates.promo_amount_input)
    example = "50" if rtype == "tm" else "0.01"
    if callback.message:
        await _safe_edit(
            callback.message,
            f"{e('usdt' if rtype == 'usdt' else 'coin')} <b>Create Promo Code (Step 2/5 — Amount)</b>\n\n"
            f"<blockquote><b>Code:</b> <code>{escape(str(draft.get('code', '')))}</code>\n"
            f"Send the <b>{'USDT' if rtype == 'usdt' else 'TM'}</b> reward amount per user (e.g. <code>{example}</code>):</blockquote>",
            InlineKeyboardMarkup(
                inline_keyboard=[[btn("Cancel", callback_data="admin:promos", style="danger", emoji_key="back")]]
            ),
        )
    await callback.answer()


async def _show_promo_step3_max_claims(target_msg: Message, draft: dict[str, Any], edit: bool = False) -> None:
    text = (
        f"{e('users')} <b>Create Promo Code (Step 3/5 — Max Global Claims)</b>\n\n"
        f"<blockquote><b>Code:</b> <code>{escape(str(draft.get('code', '')))}</code>\n"
        f"Pick max total claims across all users:</blockquote>"
    )
    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                btn("50", callback_data="admin:promo:max:50", style="primary"),
                btn("100", callback_data="admin:promo:max:100", style="primary"),
                btn("250", callback_data="admin:promo:max:250", style="primary"),
                btn("500", callback_data="admin:promo:max:500", style="primary"),
            ],
            [btn("Custom Number", callback_data="admin:promo:max:custom", style="success", emoji_key="settings")],
            [btn("Cancel", callback_data="admin:promos", style="danger", emoji_key="back")],
        ]
    )
    if edit:
        await _safe_edit(target_msg, text, kb)
    else:
        await target_msg.answer(text, reply_markup=kb, disable_web_page_preview=True)


@admin_router.message(AdminStates.promo_amount_input)
async def msg_admin_promo_amount(message: Message, state: FSMContext) -> None:
    raw = (message.text or "").replace("$", "").strip()
    try:
        val = Decimal(raw)
        if not val.is_finite() or val <= 0:
            raise ValueError()
    except (InvalidOperation, ValueError):
        await message.answer(f"{e('warning')} Please send a valid positive reward amount.")
        return
    data = await state.get_data()
    draft = dict(data.get("promo_draft") or {})
    draft["reward_amount"] = str(val)
    await state.update_data(promo_draft=draft)
    await state.set_state(None)
    await _show_promo_step3_max_claims(message, draft, edit=False)


async def _show_promo_step4_rules(target_msg: Message, draft: dict[str, Any], edit: bool = True) -> None:
    org = bool(draft.get("organic_only", True))
    req = str(draft.get("requirement_type") or "none")
    req_lbl = {"none": "None", "min_tasks_today": "1 Task Today", "min_ads_today": "1 Ad Today"}.get(req, "None")
    text = (
        f"{e('shield')} <b>Create Promo Code (Step 4/5 — Audience &amp; Requirement)</b>\n\n"
        f"<blockquote>"
        f"<b>Code:</b> <code>{escape(str(draft.get('code', '')))}</code> | <b>Max Claims:</b> <code>{draft.get('max_claims', 100)}</code>\n"
        f"<b>Organic Only:</b> <b>{'ON' if org else 'OFF'}</b>\n"
        f"<b>Daily Requirement:</b> <b>{req_lbl}</b>"
        f"</blockquote>"
    )
    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                btn(
                    f"Organic Only: {'ON' if org else 'OFF'}",
                    callback_data="admin:promo:rule:toggle_org",
                    style="success" if org else "danger",
                    emoji_key="shield",
                ),
            ],
            [
                btn("Req: None", callback_data="admin:promo:rule:req:none", style="success" if req == "none" else "primary"),
                btn("1 Task Today", callback_data="admin:promo:rule:req:min_tasks_today", style="success" if req == "min_tasks_today" else "primary"),
                btn("1 Ad Today", callback_data="admin:promo:rule:req:min_ads_today", style="success" if req == "min_ads_today" else "primary"),
            ],
            [
                btn("Next: Expiry ->", callback_data="admin:promo:step5", style="success", emoji_key="next"),
                btn("Cancel", callback_data="admin:promos", style="danger", emoji_key="back"),
            ],
        ]
    )
    if edit:
        await _safe_edit(target_msg, text, kb)
    else:
        await target_msg.answer(text, reply_markup=kb, disable_web_page_preview=True)


@admin_router.callback_query(F.data.startswith("admin:promo:max:"))
async def cb_admin_promo_max(callback: CallbackQuery, state: FSMContext) -> None:
    val = (callback.data or "").split(":")[-1].strip()
    if val == "custom":
        await state.set_state(AdminStates.promo_max_claims_input)
        if callback.message:
            await _safe_edit(
                callback.message,
                f"{e('users')} <b>Enter Max Global Claims</b>\n\n<blockquote>Send a positive integer (e.g. <code>200</code>):</blockquote>",
                InlineKeyboardMarkup(
                    inline_keyboard=[[btn("Cancel", callback_data="admin:promos", style="danger", emoji_key="back")]]
                ),
            )
        await callback.answer()
        return

    data = await state.get_data()
    draft = dict(data.get("promo_draft") or {})
    draft["max_claims"] = int(val) if val.isdigit() else 100
    await state.update_data(promo_draft=draft)
    if callback.message:
        await _show_promo_step4_rules(callback.message, draft, edit=True)
    await callback.answer()


@admin_router.message(AdminStates.promo_max_claims_input)
async def msg_admin_promo_max_custom(message: Message, state: FSMContext) -> None:
    raw = (message.text or "").strip()
    if not raw.isdigit() or int(raw) <= 0:
        await message.answer(f"{e('warning')} Please send a positive whole number.")
        return
    data = await state.get_data()
    draft = dict(data.get("promo_draft") or {})
    draft["max_claims"] = int(raw)
    await state.update_data(promo_draft=draft)
    await state.set_state(None)
    await _show_promo_step4_rules(message, draft, edit=False)


@admin_router.callback_query(F.data == "admin:promo:rule:toggle_org")
async def cb_admin_promo_rule_org(callback: CallbackQuery, state: FSMContext) -> None:
    data = await state.get_data()
    draft = dict(data.get("promo_draft") or {})
    draft["organic_only"] = not bool(draft.get("organic_only", True))
    await state.update_data(promo_draft=draft)
    if callback.message:
        await _show_promo_step4_rules(callback.message, draft, edit=True)
    await callback.answer()


@admin_router.callback_query(F.data.startswith("admin:promo:rule:req:"))
async def cb_admin_promo_rule_req(callback: CallbackQuery, state: FSMContext) -> None:
    req = (callback.data or "").split(":")[-1].strip()
    data = await state.get_data()
    draft = dict(data.get("promo_draft") or {})
    draft["requirement_type"] = req if req in ("none", "min_tasks_today", "min_ads_today") else "none"
    draft["requirement_count"] = 1
    await state.update_data(promo_draft=draft)
    if callback.message:
        await _show_promo_step4_rules(callback.message, draft, edit=True)
    await callback.answer()


@admin_router.callback_query(F.data == "admin:promo:step5")
async def cb_admin_promo_step5_expiry(callback: CallbackQuery, state: FSMContext) -> None:
    data = await state.get_data()
    draft = dict(data.get("promo_draft") or {})
    if not draft.get("code"):
        await callback.answer("Session expired.", show_alert=True)
        return
    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                btn("24 Hours", callback_data="admin:promo:exp:24", style="primary", emoji_key="schedule"),
                btn("72 Hours", callback_data="admin:promo:exp:72", style="primary", emoji_key="schedule"),
            ],
            [
                btn("7 Days", callback_data="admin:promo:exp:168", style="primary", emoji_key="schedule"),
                btn("No Expiry", callback_data="admin:promo:exp:0", style="success", emoji_key="check"),
            ],
            [btn("Cancel", callback_data="admin:promos", style="danger", emoji_key="back")],
        ]
    )
    if callback.message:
        await _safe_edit(
            callback.message,
            f"{e('schedule')} <b>Create Promo Code (Step 5/5 — Expiry)</b>\n\n"
            f"<blockquote>Select when <code>{escape(str(draft.get('code', '')))}</code> should expire:</blockquote>",
            kb,
        )
    await callback.answer()


@admin_router.callback_query(F.data.startswith("admin:promo:exp:"))
async def cb_admin_promo_finish(
    callback: CallbackQuery, bot: Bot, db: Database, state: FSMContext
) -> None:
    from datetime import timedelta

    raw_h = (callback.data or "").split(":")[-1].strip()
    hours = int(raw_h) if raw_h.isdigit() else 0
    data = await state.get_data()
    draft = dict(data.get("promo_draft") or {})
    if not draft.get("code") or not draft.get("reward_amount"):
        await callback.answer("Promo draft expired.", show_alert=True)
        return

    expires_at = (datetime.now(timezone.utc) + timedelta(hours=hours)) if hours > 0 else None
    try:
        promo = await db.create_promo_code(
            code=str(draft["code"]),
            reward_type=str(draft.get("reward_type") or "tm"),
            reward_amount=Decimal(str(draft["reward_amount"])),
            max_claims=int(draft.get("max_claims") or 100),
            organic_only=bool(draft.get("organic_only", True)),
            requirement_type=str(draft.get("requirement_type") or "none"),
            requirement_count=int(draft.get("requirement_count") or 1),
            expires_at=expires_at,
            created_by=callback.from_user.id if callback.from_user else None,
        )
    except Exception as exc:
        await callback.answer(f"Failed: {str(exc)[:140]}", show_alert=True)
        return

    await state.clear()
    await callback.answer("Promo code created!")

    code = str(promo["code"])
    rtype = str(promo["reward_type"]).lower()
    ramt = Decimal(promo["reward_amount"])
    r_lbl = f"+${ramt:.4f} USDT" if rtype == "usdt" else f"+{int(ramt)} TM"
    try:
        me = await bot.get_me()
        deep_link = f"https://t.me/{me.username}?start=promo_{code}" if me.username else ""
    except Exception:
        deep_link = ""

    snippet = (
        f"🎁 NEW PROMO CODE DROP!\n"
        f"Code: {code}\n"
        f"Reward: {r_lbl} (First {promo['max_claims']} users!)\n"
        + (f"Claim instantly: {deep_link}" if deep_link else "Redeem inside Task Mine Mini App -> Rewards!")
    )
    text = (
        f"{e('check')} <b>Promo Code Created!</b>\n\n"
        f"<blockquote>"
        f"<b>Code:</b> <code>{escape(code)}</code>\n"
        f"<b>Reward:</b> <b>{r_lbl}</b> | <b>Max Claims:</b> <code>{promo['max_claims']}</code>\n"
        f"<b>Organic Only:</b> <b>{'ON' if promo['organic_only'] else 'OFF'}</b>"
        f"</blockquote>\n\n"
        f"<b>Channel Announcement Snippet:</b>\n"
        f"<code>{escape(snippet)}</code>"
    )
    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [btn("Copy Announcement", copy_text=snippet, style="success", emoji_key="copy")],
            [
                btn("Promo Codes Hub", callback_data="admin:promos", style="primary", emoji_key="gift"),
                btn("Back to Admin", callback_data="menu:admin", style="danger", emoji_key="back"),
            ],
        ]
    )
    if callback.message:
        await _safe_edit(callback.message, text, kb)


# =============================================================================
# Phase F-2: Client Deposits & Wallets Admin Hub
# =============================================================================
async def _build_order_deposits_hub_view(db: Database) -> tuple[str, InlineKeyboardMarkup]:
    settings = await db.get_all_settings()
    stats = await db.get_order_deposits_admin_stats()

    enabled = str(settings.get("order_xrocket_deposit_enabled", "true")).strip().lower() == "true"
    min_dep = settings.get("order_min_deposit_usdt", "2.00")
    max_dep = settings.get("order_max_deposit_usdt", "500.00")
    bonus_pct = settings.get("order_deposit_bonus_pct", "0")
    presets_csv = settings.get("order_deposit_presets_csv", "5,10,25,50,100")

    text = (
        f"{e('rocket')} <b>Client Deposits &amp; Wallets Hub</b>\n\n"
        f"<blockquote>"
        f"{e('usdt')} <b>Total Deposited (xRocket):</b> <code>${stats['total_xrocket_usdt']:.2f} USDT</code> "
        f"(<code>{stats['paid_count']}</code> paid)\n"
        f"{e('money_bag')} <b>Active Client Balances:</b> <code>${stats['active_client_balances']:.2f} USDT</code> "
        f"(<code>{stats['funded_clients']}</code> clients)\n"
        f"{e('spark')} <b>Bonuses Credited:</b> <code>${stats['total_bonus_usdt']:.2f} USDT</code>\n"
        f"⏳ <b>Active Unpaid Invoices:</b> <code>{stats['active_count']}</code>\n"
        f"────────────────────\n"
        f"⚡ <b>xRocket Deposits:</b> <b>{'ON' if enabled else 'OFF'}</b>\n"
        f"📏 <b>Min / Max Deposit:</b> <code>${escape(str(min_dep))} – ${escape(str(max_dep))} USDT</code>\n"
        f"🎁 <b>Deposit Bonus:</b> <code>{escape(str(bonus_pct))}%</code>\n"
        f"🔢 <b>Presets:</b> <code>{escape(str(presets_csv))}</code>"
        f"</blockquote>\n\n"
        f"Manage instant xRocket client top-ups, bonus promotions, and manual client balance adjustments:"
    )

    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                btn(
                    f"xRocket Deposits: {'ON' if enabled else 'OFF'}",
                    callback_data="admin:orders:dep:toggle",
                    style="success" if enabled else "danger",
                    emoji_key="rocket",
                ),
            ],
            [
                btn(
                    "Edit Min/Max Deposit",
                    callback_data="admin:orders:dep:edit:minmax",
                    style="primary",
                    emoji_key="edit",
                ),
                btn(
                    "Set Deposit Bonus %",
                    callback_data="admin:orders:dep:edit:bonus",
                    style="primary",
                    emoji_key="gift",
                ),
            ],
            [
                btn(
                    "Recent Deposits",
                    callback_data="admin:orders:dep:recent",
                    style="primary",
                    emoji_key="chart",
                ),
                btn(
                    "Adjust Client Balance (+/-)",
                    callback_data="admin:orders:dep:adjust",
                    style="success",
                    emoji_key="wallet",
                ),
            ],
            [
                btn(
                    "Back to Orders Hub",
                    callback_data="admin:orders",
                    style="danger",
                    emoji_key="back",
                ),
            ],
        ]
    )
    return text, kb


@admin_router.callback_query(StateFilter("*"), F.data == "admin:orders:deposits")
async def cb_admin_order_deposits_hub(
    callback: CallbackQuery, db: Database, state: FSMContext
) -> None:
    await state.clear()
    if callback.message:
        text, kb = await _build_order_deposits_hub_view(db)
        await _safe_edit(callback.message, text, kb)
    await callback.answer()


@admin_router.callback_query(F.data == "admin:orders:dep:toggle")
async def cb_admin_order_dep_toggle(callback: CallbackQuery, db: Database) -> None:
    cur = (await db.get_setting("order_xrocket_deposit_enabled", "true")).strip().lower() == "true"
    new_val = "false" if cur else "true"
    await db.set_setting("order_xrocket_deposit_enabled", new_val)
    if callback.message:
        text, kb = await _build_order_deposits_hub_view(db)
        await _safe_edit(callback.message, text, kb)
    await callback.answer(f"Client xRocket Deposits: {'ON' if new_val == 'true' else 'OFF'}")


@admin_router.callback_query(F.data.startswith("admin:orders:dep:edit:"))
async def cb_admin_order_dep_edit(
    callback: CallbackQuery, state: FSMContext
) -> None:
    field = callback.data.split(":")[-1]
    await state.set_state(AdminStates.order_dep_edit_setting)
    await state.update_data(dep_edit_field=field)

    if field == "minmax":
        prompt = (
            f"{e('edit')} <b>Edit Min / Max Client Deposit (USDT)</b>\n\n"
            f"Send two numbers separated by space: <code>MIN MAX</code>\n"
            f"Example: <code>2 500</code>"
        )
    else:
        prompt = (
            f"{e('gift')} <b>Set Client Deposit Bonus (%)</b>\n\n"
            f"Send a percentage between <code>0</code> and <code>50</code>.\n"
            f"Example: <code>5</code> for +5% bonus on every xRocket top-up, or <code>0</code> to disable."
        )

    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [btn("Cancel", callback_data="admin:orders:deposits", style="danger", emoji_key="back")]
        ]
    )
    if callback.message:
        await _safe_edit(callback.message, prompt, kb)
    await callback.answer()


@admin_router.message(AdminStates.order_dep_edit_setting)
async def msg_admin_order_dep_edit_setting(
    message: Message, db: Database, state: FSMContext
) -> None:
    data = await state.get_data()
    field = str(data.get("dep_edit_field") or "")
    raw = (message.text or "").strip()

    if field == "minmax":
        parts = raw.replace(",", " ").split()
        if len(parts) != 2:
            await message.answer("⚠️ Please send two numbers: <code>MIN MAX</code> (e.g. <code>2 500</code>).")
            return
        try:
            mn = Decimal(parts[0])
            mx = Decimal(parts[1])
            if mn <= 0 or mx < mn:
                raise ValueError
        except Exception:
            await message.answer("⚠️ Invalid range. Make sure <code>0 &lt; MIN &lt;= MAX</code>.")
            return
        await db.set_setting("order_min_deposit_usdt", f"{mn:.2f}")
        await db.set_setting("order_max_deposit_usdt", f"{mx:.2f}")
    elif field == "bonus":
        try:
            pct = Decimal(raw.rstrip("%").strip())
            if pct < 0 or pct > 50:
                raise ValueError
        except Exception:
            await message.answer("⚠️ Please send a valid bonus percentage between <code>0</code> and <code>50</code>.")
            return
        await db.set_setting("order_deposit_bonus_pct", f"{pct:g}")
    else:
        await state.clear()
        return

    await state.clear()
    text, kb = await _build_order_deposits_hub_view(db)
    await message.answer(
        f"{e('check')} <b>Deposit settings updated!</b>\n\n{text}",
        reply_markup=kb,
        disable_web_page_preview=True,
    )


@admin_router.callback_query(F.data == "admin:orders:dep:recent")
async def cb_admin_order_dep_recent(callback: CallbackQuery, db: Database) -> None:
    if not callback.message:
        return
    invs = await db.list_recent_order_deposits_admin(limit=15)
    lines = [f"{e('chart')} <b>Recent Client xRocket Deposits (Last 15)</b>\n"]
    if not invs:
        lines.append("<blockquote>No deposit invoices created yet.</blockquote>")
    else:
        items = []
        for inv in invs:
            st = str(inv.get("status") or "active").lower()
            icon = "✅" if st == "paid" else ("⏳" if st == "active" else "⌛")
            uname = (inv.get("client_username") or "").strip().lstrip("@")
            who = f"@{escape(uname)}" if uname else f"<code>{inv['client_user_id']}</code>"
            amt = Decimal(inv.get("amount_usdt") or 0)
            bonus = Decimal(inv.get("bonus_usdt") or 0)
            bonus_str = f" (+${bonus:.2f})" if bonus > 0 and st == "paid" else ""
            items.append(
                f"{icon} <b>${amt:.2f}</b>{bonus_str} • {who} • <code>{escape(st.upper())}</code>"
            )
        lines.append("<blockquote>" + "\n".join(items) + "</blockquote>")

    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                btn("Refresh", callback_data="admin:orders:dep:recent", style="primary", emoji_key="refresh"),
                btn("Back", callback_data="admin:orders:deposits", style="danger", emoji_key="back"),
            ]
        ]
    )
    await _safe_edit(callback.message, "\n".join(lines), kb)
    await callback.answer()


@admin_router.callback_query(F.data == "admin:orders:dep:adjust")
async def cb_admin_order_dep_adjust(
    callback: CallbackQuery, state: FSMContext
) -> None:
    await state.set_state(AdminStates.order_dep_adjust_balance)
    prompt = (
        f"{e('wallet')} <b>Adjust Client Deposit Balance (+/-)</b>\n\n"
        f"Send in one line:\n"
        f"<code>USER_ID AMOUNT [OPTIONAL NOTE]</code>\n\n"
        f"Examples:\n"
        f"• Credit $25: <code>123456789 +25 Manual USDT transfer</code>\n"
        f"• Debit $5: <code>123456789 -5 Adjustment</code>"
    )
    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [btn("Cancel", callback_data="admin:orders:deposits", style="danger", emoji_key="back")]
        ]
    )
    if callback.message:
        await _safe_edit(callback.message, prompt, kb)
    await callback.answer()


@admin_router.message(AdminStates.order_dep_adjust_balance)
async def msg_admin_order_dep_adjust_balance(
    message: Message,
    db: Database,
    state: FSMContext,
    order_bot: Optional[Bot] = None,
) -> None:
    if not message.from_user:
        return
    raw = (message.text or "").strip()
    parts = raw.split(maxsplit=2)
    if len(parts) < 2:
        await message.answer(
            "⚠️ Format: <code>USER_ID AMOUNT [NOTE]</code> (e.g. <code>123456789 +10 Bonus</code>)."
        )
        return

    try:
        target_uid = int(parts[0])
        delta = Decimal(parts[1])
        if delta == 0:
            raise ValueError
    except Exception:
        await message.answer("⚠️ Invalid USER_ID or AMOUNT. Example: <code>123456789 +10.00</code>")
        return

    note = parts[2].strip() if len(parts) > 2 else "Admin balance adjustment"
    res = await db.admin_adjust_order_client_balance(
        client_user_id=target_uid,
        delta_usdt=delta,
        note=note,
        admin_id=message.from_user.id,
    )
    if not res.get("ok"):
        await message.answer(f"⚠️ {escape(str(res.get('error') or 'Adjustment failed.'))}")
        return

    await state.clear()
    sign = "+" if delta > 0 else ""
    new_bal = float(res["new_balance"])
    if order_bot:
        try:
            await order_bot.send_message(
                chat_id=target_uid,
                text=(
                    f"{e('wallet')} <b>Deposit Balance Updated</b>\n\n"
                    f"<blockquote>"
                    f"💰 <b>Adjustment:</b> <code>{sign}${delta:.2f} USDT</code>\n"
                    f"💳 <b>New Balance:</b> <code>${new_bal:.2f} USDT</code>\n"
                    f"📝 <b>Note:</b> {escape(note)}"
                    f"</blockquote>"
                ),
                disable_web_page_preview=True,
            )
        except Exception:
            pass

    text, kb = await _build_order_deposits_hub_view(db)
    await message.answer(
        f"{e('check')} <b>Balance updated for client <code>{target_uid}</code>!</b>\n"
        f"Change: <code>{sign}${delta:.2f} USDT</code> → New Balance: <code>${new_bal:.2f} USDT</code>\n\n"
        f"{text}",
        reply_markup=kb,
        disable_web_page_preview=True,
    )


# =============================================================================
# Phase F-3A: Anti-Leave & Account Health Admin Hub (`admin:antileave`)
# =============================================================================
async def _build_antileave_hub_view(db: Database) -> tuple[str, InlineKeyboardMarkup]:
    from retention_watcher_service import get_antileave_admin_stats

    settings = await db.get_all_settings()
    stats = await get_antileave_admin_stats(db)

    enabled = str(settings.get("antileave_enabled", "true")).strip().lower() == "true"
    reopen = str(settings.get("antileave_reopen_slot", "true")).strip().lower() == "true"
    restrict = str(settings.get("antileave_restrict_on_max", "true")).strip().lower() == "true"
    max_w = stats["max_warnings"]

    text = (
        f"{e('shield')} <b>Anti-Leave &amp; Account Health Hub</b>\n\n"
        f"<blockquote>"
        f"👁 <b>Active Retention Watches:</b> <code>{stats['active_watches']:,}</code>\n"
        f"✅ <b>Passed (Last 24h):</b> <code>{stats['passed_24h']:,}</code>\n"
        f"💸 <b>Early Leaves Clawed Back:</b> <code>{stats['clawed_back_total']:,}</code> "
        f"(<code>${stats['clawed_back_usdt']:.4f} USDT</code>)\n"
        f"🚫 <b>Restricted Users ({max_w}/{max_w} Warnings):</b> <code>{stats['restricted_users']:,}</code>\n"
        f"🛡 <b>Bot-Removed Skipped (Safe):</b> <code>{stats['skipped_bot_removed']:,}</code>\n"
        f"────────────────────\n"
        f"⚡ <b>Watcher:</b> <b>{'ON' if enabled else 'OFF'}</b> | "
        f"<b>Reopen Slot:</b> <b>{'ON' if reopen else 'OFF'}</b>\n"
        f"🔒 <b>Restrict at Max:</b> <b>{'ON' if restrict else 'OFF'}</b> | "
        f"<b>Max Warnings:</b> <code>{max_w}</code>"
        f"</blockquote>\n\n"
        f"Monitor Telegram channel hold timers, claw back early leavers, and pardon warned accounts:"
    )

    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                btn(
                    f"Anti-Leave Watcher: {'ON' if enabled else 'OFF'}",
                    callback_data="admin:al:toggle:antileave_enabled",
                    style="success" if enabled else "danger",
                    emoji_key="shield",
                ),
                btn(
                    f"Reopen Slot: {'ON' if reopen else 'OFF'}",
                    callback_data="admin:al:toggle:antileave_reopen_slot",
                    style="success" if reopen else "danger",
                    emoji_key="refresh",
                ),
            ],
            [
                btn(
                    f"Restrict at Max: {'ON' if restrict else 'OFF'}",
                    callback_data="admin:al:toggle:antileave_restrict_on_max",
                    style="success" if restrict else "danger",
                    emoji_key="ban",
                ),
                btn(
                    f"Max Warnings ({max_w})",
                    callback_data="admin:al:max_warnings",
                    style="primary",
                    emoji_key="edit",
                ),
            ],
            [
                btn(
                    "Run Watcher Scan Now ⚡",
                    callback_data="admin:al:scan_now",
                    style="primary",
                    emoji_key="rocket",
                ),
                btn(
                    "Warned Users & Pardon",
                    callback_data="admin:al:warned",
                    style="primary",
                    emoji_key="users",
                ),
            ],
            [
                btn("Back to Anti-Fraud", callback_data="admin:af", style="danger", emoji_key="back"),
            ],
        ]
    )
    return text, kb


@admin_router.callback_query(StateFilter("*"), F.data == "admin:antileave")
async def cb_admin_antileave_hub(
    callback: CallbackQuery, db: Database, state: FSMContext
) -> None:
    await state.clear()
    if callback.message:
        text, kb = await _build_antileave_hub_view(db)
        await _safe_edit(callback.message, text, kb)
    await callback.answer()


@admin_router.callback_query(F.data.startswith("admin:al:toggle:"))
async def cb_admin_al_toggle(callback: CallbackQuery, db: Database) -> None:
    key = callback.data.split(":", 3)[-1]
    if key not in ("antileave_enabled", "antileave_reopen_slot", "antileave_restrict_on_max"):
        await callback.answer("Invalid setting.", show_alert=True)
        return
    cur = (await db.get_setting(key, "true")).strip().lower() == "true"
    new_val = "false" if cur else "true"
    await db.set_setting(key, new_val)
    if callback.message:
        text, kb = await _build_antileave_hub_view(db)
        await _safe_edit(callback.message, text, kb)
    await callback.answer(f"Updated to {'ON' if new_val == 'true' else 'OFF'}.")


@admin_router.callback_query(F.data == "admin:al:max_warnings")
async def cb_admin_al_max_warnings(
    callback: CallbackQuery, state: FSMContext
) -> None:
    await state.set_state(AdminStates.antileave_max_warnings_input)
    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                btn("Set 3", callback_data="admin:al:setmax:3", style="primary"),
                btn("Set 5", callback_data="admin:al:setmax:5", style="success"),
                btn("Set 7", callback_data="admin:al:setmax:7", style="primary"),
            ],
            [btn("Cancel", callback_data="admin:antileave", style="danger", emoji_key="back")],
        ]
    )
    if callback.message:
        await _safe_edit(
            callback.message,
            f"{e('edit')} <b>Set Max Early-Leave Warnings</b>\n\n"
            f"Tap a quick preset below or send any number from <code>1</code> to <code>20</code>:",
            kb,
        )
    await callback.answer()


@admin_router.callback_query(F.data.startswith("admin:al:setmax:"))
async def cb_admin_al_setmax_preset(
    callback: CallbackQuery, db: Database, state: FSMContext
) -> None:
    val = callback.data.split(":")[-1]
    if val.isdigit() and 1 <= int(val) <= 20:
        await db.set_setting("antileave_max_warnings", val)
    await state.clear()
    if callback.message:
        text, kb = await _build_antileave_hub_view(db)
        await _safe_edit(callback.message, text, kb)
    await callback.answer(f"Max warnings set to {val}.")


@admin_router.message(AdminStates.antileave_max_warnings_input)
async def msg_admin_al_max_warnings(
    message: Message, db: Database, state: FSMContext
) -> None:
    raw = (message.text or "").strip()
    if not raw.isdigit() or not (1 <= int(raw) <= 20):
        await message.answer("⚠️ Please send a whole number between <code>1</code> and <code>20</code>.")
        return
    await db.set_setting("antileave_max_warnings", raw)
    await state.clear()
    text, kb = await _build_antileave_hub_view(db)
    await message.answer(
        f"{e('check')} <b>Max warnings set to <code>{raw}</code>.</b>\n\n{text}",
        reply_markup=kb,
        disable_web_page_preview=True,
    )


@admin_router.callback_query(F.data == "admin:al:scan_now")
async def cb_admin_al_scan_now(
    callback: CallbackQuery, db: Database, bot: Bot
) -> None:
    from retention_watcher_service import run_antileave_watcher_tick

    await callback.answer("Running Anti-Leave watcher scan...", show_alert=False)
    res = await run_antileave_watcher_tick(db, bot)
    if callback.message:
        text, kb = await _build_antileave_hub_view(db)
        summary = (
            f"⚡ <b>Scan Complete:</b> Checked <code>{res['checked']}</code> | "
            f"Passed <code>{res['passed']}</code> | Clawed Back <code>{res['clawed_back']}</code> | "
            f"Skipped <code>{res['skipped_bot_removed']}</code>\n\n"
        )
        await _safe_edit(callback.message, summary + text, kb)


@admin_router.callback_query(F.data == "admin:al:warned")
async def cb_admin_al_warned_list(callback: CallbackQuery, db: Database) -> None:
    from retention_watcher_service import list_warned_users

    if not callback.message:
        return
    users = await list_warned_users(db, limit=12)
    max_w = int((await db.get_setting("antileave_max_warnings", "5")) or 5)
    lines = [f"{e('users')} <b>Warned Users &amp; 1-Tap Pardon</b>\n"]
    rows = []
    if not users:
        lines.append("<blockquote>No users currently have early-leave warnings.</blockquote>")
    else:
        for u in users:
            uid = int(u["user_id"])
            uname = (u.get("username") or "").strip().lstrip("@")
            who = f"@{uname}" if uname else f"ID {uid}"
            wc = int(u.get("warning_count") or 0)
            cb_usdt = Decimal(u.get("clawback_total_usdt") or 0)
            lines.append(
                f"• <b>{escape(who)}</b> (<code>{uid}</code>) — "
                f"<code>{wc}/{max_w}</code> warnings • Clawback: <code>${cb_usdt:.4f}</code>"
            )
            rows.append([
                btn(
                    f"Pardon {who} ({wc}/{max_w} → 0/{max_w})",
                    callback_data=f"admin:al:pardon:{uid}",
                    style="success",
                    emoji_key="check",
                )
            ])
    rows.append([btn("Back to Anti-Leave Hub", callback_data="admin:antileave", style="danger", emoji_key="back")])
    await _safe_edit(callback.message, "\n".join(lines), InlineKeyboardMarkup(inline_keyboard=rows))
    await callback.answer()


@admin_router.callback_query(F.data.startswith("admin:al:pardon:"))
async def cb_admin_al_pardon(
    callback: CallbackQuery, db: Database, bot: Bot
) -> None:
    from retention_watcher_service import pardon_user_warnings

    if not callback.from_user:
        return
    uid_str = callback.data.split(":")[-1]
    if not uid_str.isdigit():
        await callback.answer("Invalid user.", show_alert=True)
        return
    uid = int(uid_str)
    pardoned = await pardon_user_warnings(db, uid, callback.from_user.id)
    if not pardoned:
        await callback.answer("User not found.", show_alert=True)
        return
    try:
        await bot.send_message(
            chat_id=uid,
            text=(
                f"{e('check')} <b>Account Health Restored!</b>\n\n"
                f"An administrator has pardoned your account warnings (<code>0/5</code>). "
                f"Please stay subscribed to task channels for the full hold period going forward."
            ),
        )
    except Exception:
        pass
    await callback.answer("User pardoned & warnings reset to 0!")
    await cb_admin_al_warned_list(callback, db)


# =============================================================================
# Phase F-3B: Weekly Referral & Miner Sprint Admin Hub (`admin:sprint`)
# =============================================================================
def _fmt_countdown(seconds: int) -> str:
    sec = max(0, int(seconds))
    days, rem = divmod(sec, 86400)
    hours, rem = divmod(rem, 3600)
    mins, _ = divmod(rem, 60)
    return f"{days}d {hours}h {mins}m"


async def _build_sprint_hub_view(db: Database) -> tuple[str, InlineKeyboardMarkup]:
    from sprint_service import get_sprint_leaderboard

    settings = await db.get_all_settings()
    board = await get_sprint_leaderboard(db)

    enabled = str(settings.get("sprint_enabled", "true")).strip().lower() == "true"
    auto_xr = str(settings.get("sprint_auto_xrocket_payout", "true")).strip().lower() == "true"
    cd = _fmt_countdown(board["seconds_remaining"])

    top_ref_lines = (
        "\n".join(
            f"  #{r['rank']} {escape(r['display_name'])} — <code>{r['score']}</code> refs"
            for r in board["referrers"][:3]
        )
        or "  <i>No organic referrals yet this week</i>"
    )
    top_miner_lines = (
        "\n".join(
            f"  #{m['rank']} {escape(m['display_name'])} — <code>{m['score']}</code> tasks"
            for m in board["miners"][:3]
        )
        or "  <i>No task completions yet this week</i>"
    )

    text = (
        f"🏆 <b>Weekly Referral &amp; Miner Sprint Hub</b>\n\n"
        f"<blockquote>"
        f"📅 <b>Active Week:</b> <code>{escape(board['week_key'])}</code>\n"
        f"⏳ <b>Ends In:</b> <code>{cd}</code>\n"
        f"🎁 <b>Weekly Prize Pool:</b> <code>${board['total_usdt_pool']:.2f} USDT</code> + "
        f"<code>{board['total_tm_pool']:,} TM</code>\n"
        f"⚡ <b>Sprint Status:</b> <b>{'ON' if enabled else 'OFF'}</b> | "
        f"<b>Auto xRocket Pay:</b> <b>{'ON' if auto_xr else 'OFF'}</b>\n"
        f"📏 <b>Min Qualifying:</b> <code>{board['min_ref_score']}</code> refs | "
        f"<code>{board['min_miner_score']}</code> tasks\n"
        f"────────────────────\n"
        f"👥 <b>Top 3 Referrers:</b>\n{top_ref_lines}\n"
        f"⛏️ <b>Top 3 Miners:</b>\n{top_miner_lines}"
        f"</blockquote>"
    )

    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                btn(
                    f"Weekly Sprint: {'ON' if enabled else 'OFF'}",
                    callback_data="admin:sp:toggle:sprint_enabled",
                    style="success" if enabled else "danger",
                    emoji_key="trophy",
                ),
                btn(
                    f"Auto xRocket Pay: {'ON' if auto_xr else 'OFF'}",
                    callback_data="admin:sp:toggle:sprint_auto_xrocket_payout",
                    style="success" if auto_xr else "danger",
                    emoji_key="rocket",
                ),
            ],
            [
                btn(
                    "Edit Referrer Prizes",
                    callback_data="admin:sp:prizes:ref",
                    style="primary",
                    emoji_key="edit",
                ),
                btn(
                    "Edit Miner Prizes",
                    callback_data="admin:sp:prizes:miner",
                    style="primary",
                    emoji_key="edit",
                ),
            ],
            [
                btn(
                    "Set Min Qualifying Scores",
                    callback_data="admin:sp:minscores",
                    style="primary",
                    emoji_key="settings",
                ),
                btn(
                    "View Past Sprint Winners",
                    callback_data="admin:sp:past",
                    style="primary",
                    emoji_key="chart",
                ),
            ],
            [
                btn("Refresh", callback_data="admin:sprint", style="primary", emoji_key="refresh"),
                btn("Back to Admin", callback_data="menu:admin", style="danger", emoji_key="back"),
            ],
        ]
    )
    return text, kb


@admin_router.callback_query(StateFilter("*"), F.data == "admin:sprint")
async def cb_admin_sprint_hub(
    callback: CallbackQuery, db: Database, state: FSMContext
) -> None:
    await state.clear()
    if callback.message:
        text, kb = await _build_sprint_hub_view(db)
        await _safe_edit(callback.message, text, kb)
    await callback.answer()


@admin_router.callback_query(F.data.startswith("admin:sp:toggle:"))
async def cb_admin_sp_toggle(callback: CallbackQuery, db: Database) -> None:
    key = callback.data.split(":", 3)[-1]
    if key not in ("sprint_enabled", "sprint_auto_xrocket_payout"):
        await callback.answer("Invalid setting.", show_alert=True)
        return
    cur = (await db.get_setting(key, "true")).strip().lower() == "true"
    new_val = "false" if cur else "true"
    await db.set_setting(key, new_val)
    if callback.message:
        text, kb = await _build_sprint_hub_view(db)
        await _safe_edit(callback.message, text, kb)
    await callback.answer(f"Updated to {'ON' if new_val == 'true' else 'OFF'}.")


@admin_router.callback_query(F.data.startswith("admin:sp:prizes:"))
async def cb_admin_sp_edit_prizes(
    callback: CallbackQuery, state: FSMContext
) -> None:
    cat = callback.data.split(":")[-1]
    await state.set_state(AdminStates.sprint_edit_prizes)
    await state.update_data(sprint_prize_cat=cat)

    label = "Referrer Sprint" if cat == "ref" else "Miner Sprint"
    prompt = (
        f"{e('edit')} <b>Edit {label} Prizes (Ranks 1–10)</b>\n\n"
        f"Send compact format:\n"
        f"<code>1:3.0u,2:2.0u,3:1.0u,4-10:150tm</code>\n\n"
        f"Use <code>u</code> for USDT and <code>tm</code> for TM Tokens."
    )
    kb = InlineKeyboardMarkup(
        inline_keyboard=[[btn("Cancel", callback_data="admin:sprint", style="danger", emoji_key="back")]]
    )
    if callback.message:
        await _safe_edit(callback.message, prompt, kb)
    await callback.answer()


@admin_router.message(AdminStates.sprint_edit_prizes)
async def msg_admin_sp_edit_prizes(
    message: Message, db: Database, state: FSMContext
) -> None:
    from sprint_service import parse_admin_prize_shortcut

    try:
        data = await state.get_data()
        cat = str(data.get("sprint_prize_cat") or "ref")
        parsed = parse_admin_prize_shortcut(message.text or "")
        if not parsed:
            await message.answer(
                "⚠️ Invalid format. Example:\n<code>1:3.0u,2:2.0u,3:1.0u,4-10:150tm</code>"
            )
            return

        setting_key = "sprint_ref_prizes_json" if cat == "ref" else "sprint_miner_prizes_json"
        await db.set_setting(setting_key, json.dumps(parsed, separators=(",", ":")))
        await db.invalidate_settings_cache()
        await state.clear()

        label = "Referrer Sprint" if cat == "ref" else "Miner Sprint"
        kb = InlineKeyboardMarkup(
            inline_keyboard=[
                [btn("Back to Weekly Sprint Hub", callback_data="admin:sprint", style="primary", emoji_key="trophy")]
            ]
        )
        await message.answer(
            f"{e('check')} <b>{label} prizes updated!</b>\n\n"
            f"Saved <code>{len(parsed)}</code> rank prize(s) to <code>{setting_key}</code>.",
            reply_markup=kb,
            disable_web_page_preview=True,
        )
    except Exception as exc:
        logger.exception("Failed to save sprint prizes: %s", exc)
        await message.answer(
            f"⚠️ Could not save sprint prizes: <code>{escape(str(exc)[:180])}</code>"
        )


@admin_router.callback_query(F.data == "admin:sp:minscores")
async def cb_admin_sp_minscores(
    callback: CallbackQuery, state: FSMContext
) -> None:
    await state.set_state(AdminStates.sprint_edit_min_scores)
    kb = InlineKeyboardMarkup(
        inline_keyboard=[[btn("Cancel", callback_data="admin:sprint", style="danger", emoji_key="back")]]
    )
    if callback.message:
        await _safe_edit(
            callback.message,
            f"{e('settings')} <b>Set Min Qualifying Scores</b>\n\n"
            f"Send two integers separated by space: <code>MIN_REFS MIN_TASKS</code>\n"
            f"Example: <code>3 5</code>",
            kb,
        )
    await callback.answer()


@admin_router.message(AdminStates.sprint_edit_min_scores)
async def msg_admin_sp_minscores(
    message: Message, db: Database, state: FSMContext
) -> None:
    parts = (message.text or "").replace(",", " ").split()
    if len(parts) != 2 or not parts[0].isdigit() or not parts[1].isdigit():
        await message.answer("⚠️ Send two integers: <code>MIN_REFS MIN_TASKS</code> (e.g. <code>3 5</code>).")
        return
    r_min, m_min = max(1, int(parts[0])), max(1, int(parts[1]))
    await db.set_setting("sprint_min_ref_score", str(r_min))
    await db.set_setting("sprint_min_miner_score", str(m_min))
    await state.clear()
    text, kb = await _build_sprint_hub_view(db)
    await message.answer(
        f"{e('check')} <b>Min qualifying scores updated (<code>{r_min}</code> refs, <code>{m_min}</code> tasks).</b>\n\n{text}",
        reply_markup=kb,
        disable_web_page_preview=True,
    )


@admin_router.callback_query(F.data == "admin:sp:past")
async def cb_admin_sp_past(callback: CallbackQuery, db: Database) -> None:
    from sprint_service import list_past_sprints

    if not callback.message:
        return
    sprints = await list_past_sprints(db, limit=6)
    lines = [f"🏆 <b>Past Completed Weekly Sprints</b>\n"]
    if not sprints:
        lines.append("<blockquote>No completed sprints yet. The current sprint will auto-settle Sunday 23:59 UTC.</blockquote>")
    else:
        blocks = []
        for s in sprints:
            blocks.append(
                f"• <b>{escape(str(s['week_key']))}</b> — "
                f"<code>{int(s.get('winner_count') or 0)}</code> winners • "
                f"<code>${Decimal(s.get('total_usdt_paid') or 0):.2f} USDT</code> + "
                f"<code>{int(Decimal(s.get('total_tm_paid') or 0)):,} TM</code>"
            )
        lines.append("<blockquote>" + "\n".join(blocks) + "</blockquote>")
    kb = InlineKeyboardMarkup(
        inline_keyboard=[[btn("Back to Sprint Hub", callback_data="admin:sprint", style="danger", emoji_key="back")]]
    )
    await _safe_edit(callback.message, "\n".join(lines), kb)
    await callback.answer()


# =============================================================================
# Community & Social Links Admin Hub (`admin:links`)
# =============================================================================
COMMUNITY_LINK_SPECS: list[tuple[str, str, bool]] = [
    ("link_official_channel", "Official Channel", True),
    ("link_task_channel", "Task Notice Channel", True),
    ("link_payouts_channel", "Live Payouts Channel", True),
    ("link_community_group", "Community Group", True),
    ("link_support", "Support Contact", True),
    ("link_youtube", "YouTube", False),
    ("link_twitter", "X (Twitter)", False),
    ("link_tiktok", "TikTok", False),
    ("link_instagram", "Instagram", False),
]
COMMUNITY_LINK_MAP: dict[str, tuple[str, bool]] = {
    k: (label, is_tg) for k, label, is_tg in COMMUNITY_LINK_SPECS
}


def _normalize_community_link(raw: str, is_telegram: bool) -> Optional[str]:
    """Normalize @username -> https://t.me/username for Telegram links; validate https:// for social links."""
    val = (raw or "").strip()
    if not val or val.lower() in ("-", "clear", "none", "off", "remove"):
        return ""
    if is_telegram:
        if val.startswith("@") and len(val) > 1 and " " not in val:
            return f"https://t.me/{val.lstrip('@')}"
        if val.lower().startswith("t.me/"):
            return f"https://{val}"
        if val.lower().startswith("https://t.me/") or val.lower().startswith("http://t.me/"):
            return val.replace("http://", "https://", 1)
        if val.lower().startswith("https://"):
            return val
        return None
    # Social links: require https://
    if val.lower().startswith("http://"):
        val = "https://" + val[7:]
    if val.lower().startswith("https://") and "." in val[8:] and " " not in val:
        return val
    return None


async def _build_community_links_hub_view(db: Database) -> tuple[str, InlineKeyboardMarkup]:
    settings = await db.get_all_settings()
    lines = [f"🌐 <b>Community &amp; Social Links Hub</b>\n"]
    preview_rows = []
    for key, label, _is_tg in COMMUNITY_LINK_SPECS:
        val = (settings.get(key) or "").strip()
        if val:
            short = val if len(val) <= 38 else val[:35] + "..."
            preview_rows.append(f"✅ <b>{escape(label)}:</b> <code>{escape(short)}</code>")
        else:
            preview_rows.append(f"▫️ <b>{escape(label)}:</b> <i>Hidden (Not Set)</i>")

    lines.append("<blockquote>" + "\n".join(preview_rows) + "</blockquote>\n")
    lines.append("Tap any item below to set or clear its link in the Mini App Profile:")

    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                btn("Official Channel", callback_data="admin:links:edit:link_official_channel", style="primary"),
                btn("Task Notice Channel", callback_data="admin:links:edit:link_task_channel", style="primary"),
            ],
            [
                btn("Live Payouts Channel", callback_data="admin:links:edit:link_payouts_channel", style="primary"),
                btn("Community Group", callback_data="admin:links:edit:link_community_group", style="primary"),
            ],
            [
                btn("Support Contact", callback_data="admin:links:edit:link_support", style="primary"),
                btn("YouTube", callback_data="admin:links:edit:link_youtube", style="primary"),
            ],
            [
                btn("X (Twitter)", callback_data="admin:links:edit:link_twitter", style="primary"),
                btn("TikTok", callback_data="admin:links:edit:link_tiktok", style="primary"),
            ],
            [
                btn("Instagram", callback_data="admin:links:edit:link_instagram", style="primary"),
                btn("Back to Admin", callback_data="menu:admin", style="danger", emoji_key="back"),
            ],
        ]
    )
    return "\n".join(lines), kb


@admin_router.callback_query(StateFilter("*"), F.data == "admin:links")
async def cb_admin_community_links_hub(
    callback: CallbackQuery, db: Database, state: FSMContext
) -> None:
    await state.clear()
    if callback.message:
        text, kb = await _build_community_links_hub_view(db)
        await _safe_edit(callback.message, text, kb)
    await callback.answer()


@admin_router.callback_query(F.data.startswith("admin:links:edit:"))
async def cb_admin_community_link_edit(
    callback: CallbackQuery, db: Database, state: FSMContext
) -> None:
    key = callback.data.split(":", 3)[-1]
    spec = COMMUNITY_LINK_MAP.get(key)
    if not spec:
        await callback.answer("Unknown link setting.", show_alert=True)
        return
    label, is_tg = spec
    cur_val = (await db.get_setting(key, "")).strip()

    await state.set_state(AdminStates.community_link_input)
    await state.update_data(edit_link_key=key)

    hint = (
        "Send a Telegram <code>@username</code> or <code>https://t.me/...</code> link."
        if is_tg
        else "Send a full <code>https://...</code> URL."
    )
    prompt = (
        f"🌐 <b>Edit {escape(label)}</b>\n\n"
        f"Current: <code>{escape(cur_val or 'Hidden (Not Set)')}</code>\n\n"
        f"{hint}\n"
        f"Send <code>-</code> or <code>clear</code> to hide this link from the Mini App."
    )
    kb = InlineKeyboardMarkup(
        inline_keyboard=[[btn("Cancel", callback_data="admin:links", style="danger", emoji_key="back")]]
    )
    if callback.message:
        await _safe_edit(callback.message, prompt, kb)
    await callback.answer()


@admin_router.message(AdminStates.community_link_input)
async def msg_admin_community_link_input(
    message: Message, db: Database, state: FSMContext
) -> None:
    try:
        data = await state.get_data()
        key = str(data.get("edit_link_key") or "")
        spec = COMMUNITY_LINK_MAP.get(key)
        if not spec:
            await state.clear()
            return
        label, is_tg = spec
        normalized = _normalize_community_link(message.text or "", is_telegram=is_tg)
        if normalized is None:
            err_hint = (
                "Use <code>@username</code> or <code>https://t.me/...</code> (or <code>clear</code>)."
                if is_tg
                else "Use a valid <code>https://...</code> URL (or <code>clear</code>)."
            )
            await message.answer(f"⚠️ Invalid URL format. {err_hint}")
            return

        await db.set_setting(key, normalized)
        await db.invalidate_settings_cache()
        await state.clear()

        status_line = (
            f"{e('check')} <b>{escape(label)} cleared (hidden).</b>"
            if not normalized
            else f"{e('check')} <b>{escape(label)} saved:</b> <code>{escape(normalized)}</code>"
        )
        kb = InlineKeyboardMarkup(
            inline_keyboard=[
                [btn("Back to Community Links", callback_data="admin:links", style="primary", emoji_key="channel")]
            ]
        )
        await message.answer(status_line, reply_markup=kb, disable_web_page_preview=True)
    except Exception as exc:
        logger.exception("Failed saving community link: %s", exc)
        await message.answer(f"⚠️ Could not save link: <code>{escape(str(exc)[:180])}</code>")


# ==================================================================
# Phase G-1: Instagram (HikerAPI) Hub, Rate Limits & Timers, IG Tasks
# ==================================================================
async def _build_ig_hub(
    db: Database, extra_banner: Optional[str] = None
) -> tuple[str, InlineKeyboardMarkup]:
    settings = await db.get_all_settings()
    enabled = str(settings.get("instagram_enabled", "false")).strip().lower() == "true"
    api_key = (settings.get("hikerapi_api_key") or "").strip()
    min_fol = int(settings.get("instagram_min_followers", "0") or 0)
    min_posts = int(settings.get("instagram_min_posts", "0") or 0)
    linked_cnt = await db.count_instagram_accounts()

    status_disp = f"{e('status_on')} ON" if enabled else f"{e('status_off')} OFF"
    key_disp = f"Set ✓ (<code>{escape(api_key[-4:])}</code>)" if api_key else "Not Set"
    banner_block = f"{extra_banner}\n\n" if extra_banner else ""

    text = (
        f"📸 <b>Instagram (HikerAPI) Hub</b>\n\n"
        f"{banner_block}"
        f"<blockquote>"
        f"<b>Status:</b> <b>{status_disp}</b>\n"
        f"<b>HikerAPI Key:</b> {key_disp}\n"
        f"<b>Min Followers:</b> <code>{min_fol}</code> | <b>Min Posts:</b> <code>{min_posts}</code>\n"
        f"<b>Linked IG Accounts:</b> <b>{linked_cnt}</b>"
        f"</blockquote>"
    )
    markup = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                btn(
                    f"Instagram: {'ON' if enabled else 'OFF'}",
                    callback_data="admin:ig:toggle",
                    style="success" if enabled else "danger",
                ),
                btn("Set HikerAPI Key 🔑", callback_data="admin:ig:set_key", style="primary"),
            ],
            [
                btn("Min Followers", callback_data="admin:ig:set_min_fol", style="primary"),
                btn("Min Posts", callback_data="admin:ig:set_min_posts", style="primary"),
            ],
            [
                btn("Create IG Follow 📸", callback_data="admin:igtask:new:ig_follow", style="success"),
                btn("Create IG Comment 💬", callback_data="admin:igtask:new:ig_comment", style="success"),
            ],
            [
                btn("Test HikerAPI Connection ⚡", callback_data="admin:ig:test", style="success"),
                btn("Back to Admin", callback_data="menu:admin", style="danger", emoji_key="back"),
            ],
        ]
    )
    return text, markup


@admin_router.callback_query(StateFilter("*"), F.data == "admin:ig")
async def cb_admin_ig_hub(callback: CallbackQuery, db: Database, state: FSMContext) -> None:
    await state.set_state(None)
    if callback.message:
        text, kb = await _build_ig_hub(db)
        await _safe_edit(callback.message, text, kb)
    await callback.answer()


@admin_router.callback_query(StateFilter("*"), F.data == "admin:ig:toggle")
async def cb_admin_ig_toggle(callback: CallbackQuery, db: Database) -> None:
    cur = (await db.get_setting("instagram_enabled", "false")).lower() == "true"
    api_key = (await db.get_setting("hikerapi_api_key", "") or "").strip()
    if not cur and not api_key:
        await callback.answer("Set your HikerAPI Key first before enabling Instagram!", show_alert=True)
        return
    nxt = "false" if cur else "true"
    await db.set_setting("instagram_enabled", nxt)
    await db.invalidate_settings_cache()
    await publish_global_event("settings_updated", {"section": "instagram"})
    if callback.message:
        text, kb = await _build_ig_hub(db)
        await _safe_edit(callback.message, text, kb)
    await callback.answer(f"Instagram turned {'ON' if nxt == 'true' else 'OFF'}.")


@admin_router.callback_query(StateFilter("*"), F.data == "admin:ig:test")
async def cb_admin_ig_test(callback: CallbackQuery, db: Database) -> None:
    await callback.answer("Testing HikerAPI connection...")
    from instagram_service import test_hikerapi_connection

    api_key = (await db.get_setting("hikerapi_api_key", "") or "").strip()
    res = await test_hikerapi_connection(api_key)
    if res.get("ok"):
        banner = f"{e('success')} <b>HikerAPI Connected!</b> ({res['latency_ms']}ms • @{res['sample_username']})"
    else:
        banner = f"{e('error')} <b>HikerAPI Test Failed:</b> <code>{escape(str(res.get('error')))}</code>"
    if callback.message:
        text, kb = await _build_ig_hub(db, extra_banner=banner)
        await _safe_edit(callback.message, text, kb)


@admin_router.callback_query(StateFilter("*"), F.data == "admin:ig:set_key")
async def cb_admin_ig_set_key(callback: CallbackQuery, state: FSMContext) -> None:
    await state.set_state(AdminStates.ig_api_key)
    if callback.message:
        await _safe_edit(
            callback.message,
            "🔑 <b>Set HikerAPI Key</b>\n\n<blockquote>Paste your HikerAPI <code>x-access-key</code> below. Your message will be deleted for security.</blockquote>",
            _cancel_kb("admin:ig"),
        )
    await callback.answer()


@admin_router.message(AdminStates.ig_api_key)
async def msg_admin_ig_key(message: Message, db: Database, state: FSMContext) -> None:
    raw = (message.text or "").strip()
    try:
        await message.delete()
    except Exception:
        pass
    if not raw:
        await message.answer("Please send a valid HikerAPI key.", reply_markup=_cancel_kb("admin:ig"))
        return
    await db.set_setting("hikerapi_api_key", "" if raw.lower() == "clear" else raw)
    await db.invalidate_settings_cache()
    await state.set_state(None)
    text, kb = await _build_ig_hub(db, extra_banner=f"{e('success')} HikerAPI Key updated.")
    await message.answer(text, reply_markup=kb, disable_web_page_preview=True)


@admin_router.callback_query(StateFilter("*"), F.data == "admin:ig:set_min_fol")
async def cb_admin_ig_min_fol(callback: CallbackQuery, state: FSMContext) -> None:
    await state.set_state(AdminStates.ig_min_followers)
    if callback.message:
        await _safe_edit(callback.message, "👥 <b>Set Instagram Min Followers</b>\n\n<blockquote>Enter minimum followers (e.g. <code>0</code> or <code>50</code>):</blockquote>", _cancel_kb("admin:ig"))
    await callback.answer()


@admin_router.message(AdminStates.ig_min_followers)
async def msg_admin_ig_min_fol(message: Message, db: Database, state: FSMContext) -> None:
    raw = (message.text or "").strip()
    if not raw.isdigit():
        await message.answer("Enter a valid non-negative integer.", reply_markup=_cancel_kb("admin:ig"))
        return
    await db.set_setting("instagram_min_followers", raw)
    await db.invalidate_settings_cache()
    await state.set_state(None)
    text, kb = await _build_ig_hub(db, extra_banner=f"{e('success')} Min Followers set to <code>{raw}</code>.")
    await message.answer(text, reply_markup=kb, disable_web_page_preview=True)


@admin_router.callback_query(StateFilter("*"), F.data == "admin:ig:set_min_posts")
async def cb_admin_ig_min_posts(callback: CallbackQuery, state: FSMContext) -> None:
    await state.set_state(AdminStates.ig_min_posts)
    if callback.message:
        await _safe_edit(callback.message, "🖼 <b>Set Instagram Min Posts</b>\n\n<blockquote>Enter minimum posts (e.g. <code>0</code> or <code>3</code>):</blockquote>", _cancel_kb("admin:ig"))
    await callback.answer()


@admin_router.message(AdminStates.ig_min_posts)
async def msg_admin_ig_min_posts(message: Message, db: Database, state: FSMContext) -> None:
    raw = (message.text or "").strip()
    if not raw.isdigit():
        await message.answer("Enter a valid non-negative integer.", reply_markup=_cancel_kb("admin:ig"))
        return
    await db.set_setting("instagram_min_posts", raw)
    await db.invalidate_settings_cache()
    await state.set_state(None)
    text, kb = await _build_ig_hub(db, extra_banner=f"{e('success')} Min Posts set to <code>{raw}</code>.")
    await message.answer(text, reply_markup=kb, disable_web_page_preview=True)


# --- B. Rate Limits & Task Timers Hub ---
async def _build_ratelimits_hub(
    db: Database, extra_banner: Optional[str] = None
) -> tuple[str, InlineKeyboardMarkup]:
    s = await db.get_all_settings()
    bind_ttl = int(s.get("social_bind_ttl_seconds", "900") or 900)
    bind_cd = int(s.get("social_bind_verify_cooldown_seconds", "60") or 60)
    task_cd = int(s.get("task_submit_countdown_seconds", "30") or 30)
    fail_cd = int(s.get("task_fail_cooldown_seconds", "120") or 120)
    banner_block = f"{extra_banner}\n\n" if extra_banner else ""

    text = (
        f"⏱ <b>Rate Limits &amp; Task Timers Hub</b>\n\n"
        f"{banner_block}"
        f"<blockquote>"
        f"🔑 <b>Bind Code TTL:</b> <code>{bind_ttl}s</code> ({bind_ttl // 60}m)\n"
        f"🛡 <b>Bind Verify Cooldown:</b> <code>{bind_cd}s</code>\n"
        f"⏳ <b>Task Start Countdown:</b> <code>{task_cd}s</code>\n"
        f"🔒 <b>Task Fail Retry Cooldown:</b> <code>{fail_cd}s</code> ({fail_cd // 60}m)"
        f"</blockquote>"
    )
    markup = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                btn("Bind TTL: 15m", callback_data="admin:rl:set:social_bind_ttl_seconds:900", style="success" if bind_ttl == 900 else "primary"),
                btn("30m", callback_data="admin:rl:set:social_bind_ttl_seconds:1800", style="success" if bind_ttl == 1800 else "primary"),
                btn("Custom", callback_data="admin:rl:custom:social_bind_ttl_seconds", style="primary"),
            ],
            [
                btn("Bind CD: 60s", callback_data="admin:rl:set:social_bind_verify_cooldown_seconds:60", style="success" if bind_cd == 60 else "primary"),
                btn("120s", callback_data="admin:rl:set:social_bind_verify_cooldown_seconds:120", style="success" if bind_cd == 120 else "primary"),
                btn("Custom", callback_data="admin:rl:custom:social_bind_verify_cooldown_seconds", style="primary"),
            ],
            [
                btn("Start Timer: 30s", callback_data="admin:rl:set:task_submit_countdown_seconds:30", style="success" if task_cd == 30 else "primary"),
                btn("60s", callback_data="admin:rl:set:task_submit_countdown_seconds:60", style="success" if task_cd == 60 else "primary"),
                btn("120s", callback_data="admin:rl:set:task_submit_countdown_seconds:120", style="success" if task_cd == 120 else "primary"),
            ],
            [
                btn("Fail CD: 2m", callback_data="admin:rl:set:task_fail_cooldown_seconds:120", style="success" if fail_cd == 120 else "primary"),
                btn("5m (300s)", callback_data="admin:rl:set:task_fail_cooldown_seconds:300", style="success" if fail_cd == 300 else "primary"),
                btn("Custom", callback_data="admin:rl:custom:task_fail_cooldown_seconds", style="primary"),
            ],
            [
                btn("Back to Admin", callback_data="menu:admin", style="danger", emoji_key="back"),
            ],
        ]
    )
    return text, markup


@admin_router.callback_query(StateFilter("*"), F.data == "admin:ratelimits")
async def cb_admin_ratelimits(callback: CallbackQuery, db: Database, state: FSMContext) -> None:
    await state.set_state(None)
    if callback.message:
        text, kb = await _build_ratelimits_hub(db)
        await _safe_edit(callback.message, text, kb)
    await callback.answer()


@admin_router.callback_query(StateFilter("*"), F.data.startswith("admin:rl:set:"))
async def cb_admin_rl_preset(callback: CallbackQuery, db: Database) -> None:
    parts = callback.data.split(":")
    if len(parts) < 5:
        return
    key, val = parts[3], parts[4]
    await db.set_setting(key, val)
    await db.invalidate_settings_cache()
    await publish_global_event("settings_updated", {"section": "tasks"})
    if callback.message:
        text, kb = await _build_ratelimits_hub(db, extra_banner=f"{e('success')} Updated <code>{key}</code> to <code>{val}s</code>.")
        await _safe_edit(callback.message, text, kb)
    await callback.answer("Updated!")


@admin_router.callback_query(StateFilter("*"), F.data.startswith("admin:rl:custom:"))
async def cb_admin_rl_custom(callback: CallbackQuery, state: FSMContext) -> None:
    key = callback.data.split(":")[-1]
    await state.set_state(AdminStates.rl_custom_value)
    await state.update_data(rl_key=key)
    if callback.message:
        await _safe_edit(callback.message, f"⏱ <b>Set Custom Seconds for</b> <code>{escape(key)}</code>\n\n<blockquote>Enter integer seconds (e.g. <code>45</code>):</blockquote>", _cancel_kb("admin:ratelimits"))
    await callback.answer()


@admin_router.message(AdminStates.rl_custom_value)
async def msg_admin_rl_custom(message: Message, db: Database, state: FSMContext) -> None:
    raw = (message.text or "").strip()
    data = await state.get_data()
    key = data.get("rl_key")
    if not raw.isdigit() or not key:
        await message.answer("Enter a valid positive integer.", reply_markup=_cancel_kb("admin:ratelimits"))
        return
    await db.set_setting(key, raw)
    await db.invalidate_settings_cache()
    await publish_global_event("settings_updated", {"section": "tasks"})
    await state.set_state(None)
    text, kb = await _build_ratelimits_hub(db, extra_banner=f"{e('success')} Updated <code>{key}</code> to <code>{raw}s</code>.")
    await message.answer(text, reply_markup=kb, disable_web_page_preview=True)


# --- C. Instagram Follow / Comment Task Creation ---
@admin_router.callback_query(StateFilter("*"), F.data.startswith("admin:igtask:new:"))
async def cb_admin_igtask_new(callback: CallbackQuery, state: FSMContext) -> None:
    ttype = callback.data.split(":")[-1]
    await state.set_state(AdminStates.ig_task_target)
    await state.update_data(ig_task_type=ttype)
    prompt = (
        "📸 <b>New Instagram Follow Task</b>\n\n<blockquote>Send the target Instagram <code>@username</code> or profile URL:</blockquote>"
        if ttype == "ig_follow"
        else "💬 <b>New Instagram Comment Task</b>\n\n<blockquote>Send the target Instagram Post/Reel URL:</blockquote>"
    )
    if callback.message:
        await _safe_edit(callback.message, prompt, _cancel_kb("admin:ig"))
    await callback.answer()


@admin_router.message(AdminStates.ig_task_target)
async def msg_admin_igtask_target(message: Message, db: Database, state: FSMContext) -> None:
    raw = (message.text or "").strip()
    if not raw:
        await message.answer("Please send a valid target.", reply_markup=_cancel_kb("admin:ig"))
        return
    data = await state.get_data()
    ttype = data.get("ig_task_type", "ig_follow")
    media_pk = None
    if ttype == "ig_comment":
        from instagram_service import resolve_ig_media_pk
        api_key = (await db.get_setting("hikerapi_api_key", "") or "").strip()
        if api_key:
            media_pk = await resolve_ig_media_pk(api_key, raw)
    await state.update_data(ig_target=raw, ig_media_pk=media_pk)
    await state.set_state(AdminStates.ig_task_title)
    await message.answer("📝 Send the <b>Task Title</b> (e.g. <code>Follow @taskmine on Instagram</code>):", reply_markup=_cancel_kb("admin:ig"))


@admin_router.message(AdminStates.ig_task_title)
async def msg_admin_igtask_title(message: Message, state: FSMContext) -> None:
    title = (message.text or "").strip()
    if not title:
        await message.answer("Please send a valid title.", reply_markup=_cancel_kb("admin:ig"))
        return
    await state.update_data(ig_title=title)
    await state.set_state(AdminStates.ig_task_reward)
    await message.answer("💰 Send the <b>Reward in USDT</b> (e.g. <code>0.02</code>):", reply_markup=_cancel_kb("admin:ig"))


@admin_router.message(AdminStates.ig_task_reward)
async def msg_admin_igtask_reward(message: Message, state: FSMContext) -> None:
    raw = (message.text or "").replace("$", "").strip()
    try:
        reward = Decimal(raw)
        if not reward.is_finite() or reward <= 0:
            raise ValueError()
    except Exception:
        await message.answer("Enter a valid positive USDT amount.", reply_markup=_cancel_kb("admin:ig"))
        return
    await state.update_data(ig_reward=str(reward))
    await state.set_state(AdminStates.ig_task_max_users)
    await message.answer("👥 Send <b>Max Users</b> (<code>0</code> for unlimited):", reply_markup=_cancel_kb("admin:ig"))


@admin_router.message(AdminStates.ig_task_max_users)
async def msg_admin_igtask_max_users(message: Message, db: Database, state: FSMContext) -> None:
    raw = (message.text or "").strip()
    if not raw.isdigit():
        await message.answer("Enter a valid integer (0 for unlimited).", reply_markup=_cancel_kb("admin:ig"))
        return
    data = await state.get_data()
    ttype = data.get("ig_task_type", "ig_follow")
    target = str(data.get("ig_target") or "")
    invite_link = target if target.startswith("http") else f"https://instagram.com/{target.lstrip('@')}"
    assert db.pool is not None
    row = await db.pool.fetchrow(
        """
        INSERT INTO tasks (
            chat_id, title, invite_link, reward, stay_hours, max_users,
            platform, task_type, ig_media_pk, is_active
        )
        VALUES ($1, $2, $3, $4, 0, $5, 'instagram', $6, $7, TRUE)
        RETURNING id
        """,
        target.lstrip("@"),
        str(data.get("ig_title") or "Instagram Task"),
        invite_link,
        Decimal(str(data.get("ig_reward") or "0.01")),
        int(raw),
        ttype,
        data.get("ig_media_pk"),
    )
    await state.set_state(None)
    text, kb = await _build_ig_hub(
        db, extra_banner=f"{e('success')} Created Instagram task <b>#{row['id']}</b>!"
    )
    await message.answer(text, reply_markup=kb, disable_web_page_preview=True)


# ==================================================================
# Phase TT-2: TikTok Settings Hub (ScrapeCreators)
# ==================================================================
async def _build_tiktok_hub(
    db: Database,
    extra_banner: Optional[str] = None,
    credits_display: Optional[str] = None,
) -> tuple[str, InlineKeyboardMarkup]:
    settings = await db.get_all_settings()
    enabled = str(settings.get("tt_tasks_enabled", "true")).strip().lower() == "true"
    api_key = (settings.get("scrapecreators_api_key") or "").strip() or os.getenv("SCRAPECREATORS_API_KEY", "").strip()
    min_fol = int(settings.get("tiktok_min_followers", "0") or 0)
    linked_cnt = await db.count_tiktok_accounts()

    status_disp = f"{e('status_on')} ON" if enabled else f"{e('status_off')} OFF"
    key_disp = f"Set ✓ (<code>...{escape(api_key[-4:])}</code>)" if api_key else "Not Set"
    credits_line = (
        f"<b>ScrapeCreators Credits:</b> <code>{escape(credits_display)}</code>\n"
        if credits_display is not None
        else "<b>ScrapeCreators Credits:</b> <i>Tap Check Credits below (0 credits)</i>\n"
    )
    banner_block = f"{extra_banner}\n\n" if extra_banner else ""

    text = (
        f"🎵 <b>TikTok Settings Hub (ScrapeCreators)</b>\n\n"
        f"{banner_block}"
        f"<blockquote>"
        f"<b>Status:</b> <b>{status_disp}</b>\n"
        f"<b>Provider:</b> <code>ScrapeCreators</code>\n"
        f"<b>API Key:</b> {key_disp}\n"
        f"{credits_line}"
        f"<b>Min Followers:</b> <code>{min_fol}</code> | "
        f"<b>Linked TikTok Accounts:</b> <b>{linked_cnt}</b>"
        f"</blockquote>"
    )
    markup = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                btn(
                    f"TikTok: {'ON' if enabled else 'OFF'}",
                    callback_data="admin:tt:toggle",
                    style="success" if enabled else "danger",
                ),
                btn("Set ScrapeCreators Key 🔑", callback_data="admin:tt:set_key", style="primary"),
            ],
            [
                btn("Check Credits & Test API ⚡", callback_data="admin:tt:check_credits", style="success"),
                btn("Min Followers", callback_data="admin:tt:set_min_fol", style="primary"),
            ],
            [
                btn("Back", callback_data="admin:settings", style="danger", emoji_key="back"),
            ],
        ]
    )
    return text, markup


@admin_router.callback_query(StateFilter("*"), F.data == "admin:tt")
async def cb_admin_tt_hub(callback: CallbackQuery, db: Database, state: FSMContext) -> None:
    await state.set_state(None)
    if callback.message:
        text, kb = await _build_tiktok_hub(db)
        await _safe_edit(callback.message, text, kb)
    await callback.answer()


@admin_router.callback_query(StateFilter("*"), F.data == "admin:tt:toggle")
async def cb_admin_tt_toggle(callback: CallbackQuery, db: Database) -> None:
    cur = (await db.get_setting("tt_tasks_enabled", "true")).lower() == "true"
    nxt = "false" if cur else "true"
    await db.set_setting("tt_tasks_enabled", nxt)
    await db.invalidate_settings_cache()
    await publish_global_event("settings_updated", {"section": "tiktok"})
    if callback.message:
        text, kb = await _build_tiktok_hub(db)
        await _safe_edit(callback.message, text, kb)
    await callback.answer(f"TikTok turned {'ON' if nxt == 'true' else 'OFF'}.")


@admin_router.callback_query(StateFilter("*"), F.data == "admin:tt:check_credits")
async def cb_admin_tt_check_credits(callback: CallbackQuery, db: Database) -> None:
    await callback.answer("Checking ScrapeCreators credit balance...")
    from tiktok_service import get_scrapecreators_credit_balance

    api_key = (await db.get_setting("scrapecreators_api_key", "") or "").strip() or os.getenv("SCRAPECREATORS_API_KEY", "").strip()
    res = await get_scrapecreators_credit_balance(api_key)
    if res.get("ok"):
        credits_str = f"{int(res['credits']):,} credits"
        banner = f"{e('success')} <b>ScrapeCreators Connected!</b> Balance: <code>{credits_str}</code>"
    else:
        credits_str = "Error"
        banner = f"{e('error')} <b>ScrapeCreators Check Failed:</b> <code>{escape(str(res.get('error')))}</code>"
    if callback.message:
        text, kb = await _build_tiktok_hub(db, extra_banner=banner, credits_display=credits_str)
        await _safe_edit(callback.message, text, kb)


@admin_router.callback_query(StateFilter("*"), F.data == "admin:tt:set_key")
async def cb_admin_tt_set_key(callback: CallbackQuery, state: FSMContext) -> None:
    await state.set_state(AdminStates.tt_api_key)
    if callback.message:
        await _safe_edit(
            callback.message,
            "🔑 <b>Set ScrapeCreators API Key</b>\n\n<blockquote>Paste your ScrapeCreators <code>x-api-key</code> below. Your message will be immediately deleted for security.</blockquote>",
            _cancel_kb("admin:tt"),
        )
    await callback.answer()


@admin_router.message(AdminStates.tt_api_key)
async def msg_admin_tt_key(message: Message, db: Database, state: FSMContext) -> None:
    raw = (message.text or "").strip()
    try:
        await message.delete()
    except Exception:
        pass
    if not raw:
        await message.answer("Please send a valid ScrapeCreators API key.", reply_markup=_cancel_kb("admin:tt"))
        return
    await db.set_setting("scrapecreators_api_key", "" if raw.lower() == "clear" else raw)
    await db.set_setting("tiktok_provider", "scrapecreators")
    await db.invalidate_settings_cache()
    await state.set_state(None)
    text, kb = await _build_tiktok_hub(db, extra_banner=f"{e('success')} ScrapeCreators API Key saved securely.")
    await message.answer(text, reply_markup=kb, disable_web_page_preview=True)


@admin_router.callback_query(StateFilter("*"), F.data == "admin:tt:set_min_fol")
async def cb_admin_tt_min_fol(callback: CallbackQuery, state: FSMContext) -> None:
    await state.set_state(AdminStates.tt_min_followers)
    if callback.message:
        await _safe_edit(
            callback.message,
            "👥 <b>Set TikTok Min Followers</b>\n\n<blockquote>Enter minimum followers required to bind TikTok (e.g. <code>0</code> or <code>50</code>):</blockquote>",
            _cancel_kb("admin:tt"),
        )
    await callback.answer()


@admin_router.message(AdminStates.tt_min_followers)
async def msg_admin_tt_min_fol(message: Message, db: Database, state: FSMContext) -> None:
    raw = (message.text or "").strip()
    if not raw.isdigit():
        await message.answer("Enter a valid non-negative integer.", reply_markup=_cancel_kb("admin:tt"))
        return
    await db.set_setting("tiktok_min_followers", raw)
    await db.invalidate_settings_cache()
    await state.set_state(None)
    text, kb = await _build_tiktok_hub(db, extra_banner=f"{e('success')} TikTok Min Followers set to <code>{raw}</code>.")
    await message.answer(text, reply_markup=kb, disable_web_page_preview=True)









