import logging
import re
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from html import escape
from typing import Any, Optional
from urllib.parse import quote

from aiogram import Bot, F, Router
from aiogram.enums import ChatMemberStatus
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import Command, CommandObject, CommandStart, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, InlineKeyboardMarkup, Message, WebAppInfo

from channels import close_task_channel_post, parse_chat_id, resolve_channel_url
from config import config
from db import Database
from emojis import btn, e
from payments_service import (
    calculate_payout_breakdown,
    format_fee_summary,
    format_method_title,
    get_payment_methods_config,
    normalize_payment_method,
    validate_destination,
)
from realtime import publish_global_event, publish_user_event
from rewards_service import (
    credit_task_commission,
    evaluate_adv_referral_qualification,
    get_qualified_referral_count,
    get_user_active_commission_percent,
)
from x_service import (
    X_TASK_TYPE_LABELS,
    XServiceError,
    check_x_task_eligibility,
    ensure_fresh_x_profile,
    verify_x_task_action,
)
from tiktok_service import (
    TT_TASK_TYPE_LABELS,
    TikTokServiceError,
    check_tiktok_task_eligibility,
    ensure_fresh_tiktok_profile,
    verify_tiktok_task_action,
)

logger = logging.getLogger(__name__)
priority_router = Router(name="priority")
user_router = Router(name="user")

JOINED_STATUSES = {
    ChatMemberStatus.MEMBER,
    ChatMemberStatus.ADMINISTRATOR,
    ChatMemberStatus.CREATOR,
}

CONDITION_EXPLANATIONS: dict[str, str] = {
    "JOIN_ONLY": "Your friend joins all required channels and passes verification.",
    "TASK_ONLY": "Your friend completes at least 1 earning task.",
    "BOTH": "Your friend joins all required channels AND completes at least 1 task.",
}

BEP20_ADDRESS_RE = re.compile(r"^0x[a-fA-F0-9]{40}$")


class WithdrawStates(StatesGroup):
    waiting_wallet = State()
    waiting_amount = State()


# ------------------------------------------------------------------
# Core Helpers & Upgraded SaaS Views
# ------------------------------------------------------------------
async def needs_ip_verification(user: dict[str, Any], db: Database) -> bool:
    enabled = (await db.get_setting("ip_verify_enabled", "true")).lower() == "true"
    return enabled and not bool(user.get("ip_verified"))


def build_ip_verify_view() -> tuple[str, InlineKeyboardMarkup]:
    base_url = config.webhook_url.rstrip("/")
    if base_url.startswith("https://"):
        text = (
            f"{e('shield')} <b>1-Tap Account Verification</b>\n\n"
            f"<blockquote>"
            f"{e('sparkles')} To keep rewards fair and prevent fake accounts, please complete a quick "
            f"<b>1-tap security check</b> on your first start.\n"
            f"{e('clock')} Takes less than <b>1 second</b> and returns you automatically."
            f"</blockquote>"
        )
        markup = InlineKeyboardMarkup(
            inline_keyboard=[
                [
                    btn(
                        text="Verify Account",
                        web_app=WebAppInfo(url=f"{base_url}/verify"),
                        style="success",
                        emoji_key="shield",
                    )
                ]
            ]
        )
        return text, markup

    logger.warning(
        "Cannot build Mini App WebApp button: WEBHOOK_URL ('%s') is missing or not HTTPS.",
        config.webhook_url,
    )
    text = (
        f"{e('shield')} <b>Verification Server Unavailable</b>\n\n"
        f"<blockquote>The Mini App URL is not configured with HTTPS yet. "
        f"Please try again shortly or contact support.</blockquote>"
    )
    markup = InlineKeyboardMarkup(
        inline_keyboard=[
            [btn("Retry", callback_data="menu:dashboard", style="primary", emoji_key="refresh")]
        ]
    )
    return text, markup


async def get_unjoined_channels(
    bot: Bot, user_id: int, channels: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """Return all active force-join channels the user has not yet joined."""
    unjoined: list[dict[str, Any]] = []
    for ch in channels:
        chat_id = parse_chat_id(ch["chat_id"])
        try:
            member = await bot.get_chat_member(chat_id=chat_id, user_id=user_id)
            is_member = member.status in JOINED_STATUSES or (
                member.status == ChatMemberStatus.RESTRICTED and getattr(member, "is_member", False)
            )
            if not is_member:
                unjoined.append(ch)
        except Exception as exc:
            logger.warning("Failed to check membership for channel %s: %s", ch["chat_id"], exc)
            unjoined.append(ch)
    return unjoined


async def safe_edit(
    message: Message, text: str, reply_markup: InlineKeyboardMarkup
) -> None:
    """Smooth single-message navigation with graceful fallback."""
    try:
        await message.edit_text(
            text=text,
            reply_markup=reply_markup,
            disable_web_page_preview=True,
        )
    except TelegramBadRequest as exc:
        if "message is not modified" in str(exc).lower():
            return
        await message.answer(
            text=text,
            reply_markup=reply_markup,
            disable_web_page_preview=True,
        )


def build_force_join_view(
    unjoined: list[dict[str, Any]],
) -> tuple[str, InlineKeyboardMarkup]:
    text = (
        f"{e('lock')} <b>Channel Membership Required</b>\n\n"
        f"<blockquote>"
        f"Join all required partner channels below to unlock earning tasks and USDT payouts.\n"
        f"{e('pending')} Remaining: <b>{len(unjoined)} channel(s)</b>"
        f"</blockquote>"
    )
    rows = [
        [
            btn(
                text=f"Join {ch['title']}",
                url=ch["invite_link"],
                style="primary",
                emoji_key="channel",
            )
        ]
        for ch in unjoined
    ]
    rows.append(
        [
            btn(
                text="I Joined / Verify",
                callback_data="verify_join",
                style="success",
                emoji_key="verified",
            )
        ]
    )
    return text, InlineKeyboardMarkup(inline_keyboard=rows)


def build_dashboard_view(
    user: dict[str, Any],
    ref_stats: dict[str, int],
    max_warnings: int,
    is_admin: bool,
    task_channel_url: Optional[str] = None,
    payout_channel_url: Optional[str] = None,
) -> tuple[str, InlineKeyboardMarkup]:
    name = escape(user.get("full_name") or "User")
    balance = Decimal(user["balance"])
    text = (
        f"{e('dashboard')} <b>Dashboard — {name}</b>\n\n"
        f"<blockquote>"
        f"{e('usdt')} <b>Balance:</b> <code>${balance:.4f} USDT</code>\n"
        f"{e('refer')} <b>Referrals:</b> <b>{ref_stats['total_referrals']}</b> "
        f"(Credited: <b>{ref_stats['credited_referrals']}</b>)\n"
        f"{e('tasks')} <b>Completed Tasks:</b> <b>{user['tasks_completed_count']}</b>\n"
        f"{e('warning')} <b>Warnings:</b> <b>{user['warnings_count']} / {max_warnings}</b>"
        f"</blockquote>\n\n"
        f"Select an action below:"
    )

    rows = []
    base_url = config.webhook_url.rstrip("/")
    if base_url.startswith("https://"):
        rows.append(
            [
                btn(
                    "Launch Task Mine App",
                    web_app=WebAppInfo(url=f"{base_url}/app"),
                    style="success",
                    emoji_key="rocket",
                ),
            ]
        )

    rows.extend(
        [
            [
                btn("Earn USDT Tasks", callback_data="menu:tasks", style="success", emoji_key="rocket"),
            ],
            [
                btn("Refer & Earn", callback_data="menu:refer", style="primary", emoji_key="refer"),
                btn("Wallet", callback_data="menu:wallet", style="primary", emoji_key="wallet"),
            ],
            [
                btn("Profile", callback_data="menu:profile", style="primary", emoji_key="profile"),
                btn("Monitored Tasks", callback_data="profile:monitored", style="primary", emoji_key="clock"),
            ],
        ]
    )

    channel_row = []
    if task_channel_url:
        channel_row.append(btn("Task Channel", url=task_channel_url, style="primary", emoji_key="channel"))
    if payout_channel_url:
        channel_row.append(btn("Live Payouts", url=payout_channel_url, style="primary", emoji_key="trophy"))
    if channel_row:
        rows.append(channel_row)

    if is_admin:
        rows.append(
            [
                btn("Admin Panel", callback_data="menu:admin", style="danger", emoji_key="admin"),
            ]
        )

    return text, InlineKeyboardMarkup(inline_keyboard=rows)


async def build_dashboard_view_with_channels(
    user: dict[str, Any],
    ref_stats: dict[str, int],
    max_warnings: int,
    is_admin: bool,
    db: Database,
    bot: Bot,
) -> tuple[str, InlineKeyboardMarkup]:
    settings = await db.get_all_settings()
    task_ch_url = await resolve_channel_url(bot, settings.get("task_channel", ""))
    payout_ch_url = await resolve_channel_url(bot, settings.get("payout_channel_id", ""))
    return build_dashboard_view(
        user=user,
        ref_stats=ref_stats,
        max_warnings=max_warnings,
        is_admin=is_admin,
        task_channel_url=task_ch_url,
        payout_channel_url=payout_ch_url,
    )


def _format_remaining(expires_at: datetime) -> str:
    now = datetime.now(timezone.utc)
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=timezone.utc)
    delta = expires_at - now
    total_seconds = max(0, int(delta.total_seconds()))
    hours, rem = divmod(total_seconds, 3600)
    minutes = rem // 60
    if hours > 0:
        return f"{hours}h {minutes}m"
    return f"{minutes}m"


def build_task_card_view(
    tasks: list[dict[str, Any]], index: int
) -> tuple[str, InlineKeyboardMarkup]:
    total = len(tasks)
    index = index % total
    task = tasks[index]

    title = escape(task["title"])
    reward = Decimal(task["reward"])
    stay_hours = int(task["stay_hours"])
    platform = (task.get("platform") or "telegram").lower()
    task_type = (task.get("task_type") or "tg_join").lower()

    if platform == "twitter":
        action_label = X_TASK_TYPE_LABELS.get(task_type, "X Action")
        min_followers = int(task.get("min_followers") or 0)
        min_age = int(task.get("min_account_age_days") or 0)
        reqs = []
        if min_followers > 0:
            reqs.append(f"{min_followers}+ Followers")
        if min_age > 0:
            reqs.append(f"{min_age}d+ Age")
        req_line = f"\n{e('shield')} <b>Requirements:</b> <b>{', '.join(reqs)}</b>" if reqs else ""
        stay_line = "Instant Safe" if stay_hours <= 0 else f"{stay_hours} Hours"
        rule_line = (
            f"{e('verified')} <b>Instant Safe:</b> Reward is locked immediately after verification."
            if stay_hours <= 0
            else f"{e('warning')} <b>Rule:</b> Undoing this action before <b>{stay_hours} hours</b> "
                 f"deducts your reward and adds a warning."
        )
        text = (
            f"{e('fire')} <b>X (Twitter) Task #{task['id']}</b>\n\n"
            f"<blockquote>"
            f"{e('link')} <b>Action:</b> <b>{action_label}</b>\n"
            f"{e('channel')} <b>Task:</b> {title}\n"
            f"{e('usdt')} <b>Reward:</b> <code>+${reward:.4f} USDT</code>"
            f"{req_line}\n"
            f"{e('clock')} <b>Hold Duration:</b> <b>{stay_line}</b>\n"
            f"{e('live')} <b>Status:</b> <b>Active</b>"
            f"</blockquote>\n\n"
            f"{rule_line}"
        )
        open_btn = btn(
            text="Open on X",
            url=task["invite_link"],
            style="primary",
            emoji_key="link",
        )
    elif platform == "tiktok":
        action_label = TT_TASK_TYPE_LABELS.get(task_type, "TikTok Action")
        min_followers = int(task.get("min_followers") or 0)
        min_likes = int(task.get("min_likes") or 0)
        min_videos = int(task.get("min_videos") or 0)
        reqs = []
        if min_followers > 0:
            reqs.append(f"{min_followers}+ Followers")
        if min_likes > 0:
            reqs.append(f"{min_likes}+ Likes")
        if min_videos > 0:
            reqs.append(f"{min_videos}+ Videos")
        req_line = f"\n{e('shield')} <b>Requirements:</b> <b>{', '.join(reqs)}</b>" if reqs else ""
        stay_line = "Instant Safe" if stay_hours <= 0 else f"{stay_hours} Hours"
        rule_line = (
            f"{e('verified')} <b>Instant Safe:</b> Reward is locked immediately after verification."
            if stay_hours <= 0
            else f"{e('warning')} <b>Rule:</b> Undoing this action before <b>{stay_hours} hours</b> "
                 f"deducts your reward and adds a warning."
        )
        text = (
            f"{e('fire')} <b>TikTok Task #{task['id']}</b>\n\n"
            f"<blockquote>"
            f"{e('link')} <b>Action:</b> <b>{action_label}</b>\n"
            f"{e('channel')} <b>Task:</b> {title}\n"
            f"{e('usdt')} <b>Reward:</b> <code>+${reward:.4f} USDT</code>"
            f"{req_line}\n"
            f"{e('clock')} <b>Hold Duration:</b> <b>{stay_line}</b>\n"
            f"{e('live')} <b>Status:</b> <b>Active</b>"
            f"</blockquote>\n\n"
            f"{rule_line}"
        )
        open_btn = btn(
            text="Open on TikTok",
            url=task["invite_link"],
            style="primary",
            emoji_key="link",
        )
    else:
        text = (
            f"{e('fire')} <b>Earning Task #{task['id']}</b>\n\n"
            f"<blockquote>"
            f"{e('channel')} <b>Channel:</b> {title}\n"
            f"{e('usdt')} <b>Reward:</b> <code>+${reward:.4f} USDT</code>\n"
            f"{e('clock')} <b>Stay Duration:</b> <b>{stay_hours} Hours</b>\n"
            f"{e('live')} <b>Status:</b> <b>Active</b>"
            f"</blockquote>\n\n"
            f"{e('warning')} <b>Rule:</b> Leaving before <b>{stay_hours} hours</b> "
            f"automatically deducts your reward and adds a warning."
        )
        open_btn = btn(
            text="Join Channel",
            url=task["invite_link"],
            style="primary",
            emoji_key="channel",
        )

    rows = [
        [open_btn],
        [
            btn(
                text="Done / Verify",
                callback_data=f"task_verify:{task['id']}",
                style="success",
                emoji_key="done",
            ),
        ],
    ]

    if total > 1:
        prev_idx = (index - 1) % total
        next_idx = (index + 1) % total
        rows.append(
            [
                btn("Prev", callback_data=f"tasks:page:{prev_idx}", style="primary", emoji_key="prev"),
                btn(f"Page {index + 1}/{total}", callback_data="noop", style="primary"),
                btn("Next", callback_data=f"tasks:page:{next_idx}", style="primary", emoji_key="next"),
            ]
        )

    rows.append(
        [
            btn("Back to Menu", callback_data="menu:dashboard", style="danger", emoji_key="back"),
        ]
    )
    return text, InlineKeyboardMarkup(inline_keyboard=rows)


# ------------------------------------------------------------------
# No-op Pagination Indicator Callback
# ------------------------------------------------------------------
@user_router.callback_query(F.data == "noop")
async def cb_noop(callback: CallbackQuery) -> None:
    await callback.answer()


# ------------------------------------------------------------------
# Highest-Priority /cancel & /start (Match ANY FSM State)
# ------------------------------------------------------------------
@priority_router.message(StateFilter("*"), Command("cancel"))
async def cmd_cancel(message: Message, state: FSMContext) -> None:
    await state.clear()
    is_admin = bool(message.from_user and message.from_user.id in config.admin_ids)
    rows = [[btn("Main Menu", callback_data="menu:dashboard", style="primary", emoji_key="home")]]
    if is_admin:
        rows.append([btn("Admin Panel", callback_data="menu:admin", style="danger", emoji_key="admin")])
    await message.answer(
        f"{e('success')} <b>Action cancelled.</b> All active prompts have been cleared.",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=rows),
    )


@priority_router.message(StateFilter("*"), CommandStart())
async def cmd_start(
    message: Message, command: CommandObject, db: Database, bot: Bot, state: FSMContext
) -> None:
    await state.clear()
    if not message.from_user:
        return

    tg_user = message.from_user
    referrer_id: Optional[int] = None
    target_task_id: Optional[int] = None
    deep_promo_code: Optional[str] = None

    if command.args:
        arg = command.args.strip()
        if arg.startswith("ref_"):
            raw_ref = arg[4:].strip()
            if raw_ref.isdigit():
                referrer_id = int(raw_ref)
        elif arg.startswith("task_"):
            raw_tid = arg[5:].strip()
            if raw_tid.isdigit():
                target_task_id = int(raw_tid)
        elif arg.lower().startswith("promo_"):
            raw_code = arg[6:].strip().upper()
            if raw_code:
                deep_promo_code = raw_code

    user, _ = await db.register_or_update_user(
        user_id=tg_user.id,
        username=tg_user.username,
        full_name=tg_user.full_name,
        referrer_id=referrer_id,
    )

    if user["is_banned"]:
        await message.answer(
            f"{e('banned')} <b>Account Suspended</b>\n\n"
            "<blockquote>Your account has been banned for violating the rules.</blockquote>"
        )
        return

    # Save pending deep-link task if user must pass IP verification or Force-Join first
    if await needs_ip_verification(user, db):
        if target_task_id:
            await db.set_pending_task_target(tg_user.id, target_task_id, ttl=600)
        text, markup = build_ip_verify_view()
        await message.answer(text, reply_markup=markup, disable_web_page_preview=True)
        return

    channels = await db.get_active_force_channels()
    unjoined = await get_unjoined_channels(bot, tg_user.id, channels)

    if unjoined:
        if target_task_id:
            await db.set_pending_task_target(tg_user.id, target_task_id, ttl=600)
        text, markup = build_force_join_view(unjoined)
        await message.answer(text, reply_markup=markup, disable_web_page_preview=True)
        return

    if not user["force_join_passed"]:
        await db.set_force_join_passed(tg_user.id, True)
        user["force_join_passed"] = True

    await db.try_credit_referral(tg_user.id, bot)
    await evaluate_adv_referral_qualification(db, tg_user.id, bot)

    # Auto-redeem deep-link promo code (/start promo_CODE)
    if deep_promo_code:
        try:
            from promo_service import PromoRedeemError, redeem_promo_code

            p_res = await redeem_promo_code(
                db, tg_user.id, deep_promo_code, user.get("primary_device_id")
            )
            r_txt = (
                f"+${p_res['reward_amount']:.4f} USDT"
                if p_res["reward_type"] == "usdt"
                else f"+{int(p_res['reward_amount'])} TM"
            )
            await message.answer(
                f"{e('gift')} <b>Promo Code Redeemed!</b>\n\n"
                f"<blockquote>"
                f"<b>Code:</b> <code>{escape(deep_promo_code)}</code>\n"
                f"<b>Reward:</b> <b>{r_txt}</b>"
                f"</blockquote>",
                disable_web_page_preview=True,
            )
        except PromoRedeemError as exc:
            await message.answer(
                f"{e('warning')} <b>Promo Code <code>{escape(deep_promo_code)}</code></b>\n\n"
                f"<blockquote>{escape(exc.message)}</blockquote>",
                disable_web_page_preview=True,
            )
        except Exception as exc:
            logger.debug("Deep-link promo redeem error for %s: %s", tg_user.id, exc)

    # Jump directly to deep-linked task if available
    if not target_task_id:
        target_task_id = await db.pop_pending_task_target(tg_user.id)

    if target_task_id:
        tasks = await db.get_available_tasks_for_user(tg_user.id)
        match_idx = next((i for i, t in enumerate(tasks) if t["id"] == target_task_id), None)
        if match_idx is not None:
            text, markup = build_task_card_view(tasks, match_idx)
            await message.answer(text, reply_markup=markup, disable_web_page_preview=True)
            return

    user = await db.get_user(tg_user.id) or user
    ref_stats = await db.get_referral_stats(tg_user.id)
    max_warnings = int(await db.get_setting("max_warnings_ban", "3"))
    text, markup = await build_dashboard_view_with_channels(
        user=user,
        ref_stats=ref_stats,
        max_warnings=max_warnings,
        is_admin=tg_user.id in config.admin_ids,
        db=db,
        bot=bot,
    )
    await message.answer(text, reply_markup=markup, disable_web_page_preview=True)


# ------------------------------------------------------------------
# Force-Join Verification Callback
# ------------------------------------------------------------------
@user_router.callback_query(F.data == "verify_join")
async def cb_verify_join(callback: CallbackQuery, db: Database, bot: Bot) -> None:
    if not callback.from_user or not callback.message:
        return

    user_id = callback.from_user.id
    user = await db.get_user(user_id)
    if not user or user["is_banned"]:
        await callback.answer("Account unavailable.", show_alert=True)
        return

    if await needs_ip_verification(user, db):
        text, markup = build_ip_verify_view()
        await safe_edit(callback.message, text, markup)
        await callback.answer("Please complete 1-tap account verification first.", show_alert=True)
        return

    channels = await db.get_active_force_channels()
    unjoined = await get_unjoined_channels(bot, user_id, channels)

    if unjoined:
        text, markup = build_force_join_view(unjoined)
        await safe_edit(callback.message, text, markup)
        await callback.answer(
            f"Please join the remaining {len(unjoined)} channel(s) first.",
            show_alert=True,
        )
        return

    await db.set_force_join_passed(user_id, True)
    await db.try_credit_referral(user_id, bot)
    await evaluate_adv_referral_qualification(db, user_id, bot)

    # Check if user arrived via /start task_{id}
    pending_task_id = await db.pop_pending_task_target(user_id)
    if pending_task_id:
        tasks = await db.get_available_tasks_for_user(user_id)
        match_idx = next((i for i, t in enumerate(tasks) if t["id"] == pending_task_id), None)
        if match_idx is not None:
            text, markup = build_task_card_view(tasks, match_idx)
            await safe_edit(callback.message, text, markup)
            await callback.answer("Verified! Opening your task.")
            return

    user = await db.get_user(user_id) or user
    ref_stats = await db.get_referral_stats(user_id)
    max_warnings = int(await db.get_setting("max_warnings_ban", "3"))
    text, markup = await build_dashboard_view_with_channels(
        user=user,
        ref_stats=ref_stats,
        max_warnings=max_warnings,
        is_admin=user_id in config.admin_ids,
        db=db,
        bot=bot,
    )
    await safe_edit(callback.message, text, markup)
    await callback.answer("Verified! Welcome aboard.")


# ------------------------------------------------------------------
# Dashboard Navigation
# ------------------------------------------------------------------
@user_router.callback_query(F.data == "menu:dashboard")
async def cb_dashboard(
    callback: CallbackQuery, db: Database, bot: Bot, state: FSMContext
) -> None:
    await state.clear()
    if not callback.from_user or not callback.message:
        return

    user_id = callback.from_user.id
    user = await db.get_user(user_id)
    if not user or user["is_banned"]:
        await callback.answer("Account unavailable.", show_alert=True)
        return

    if await needs_ip_verification(user, db):
        text, markup = build_ip_verify_view()
        await safe_edit(callback.message, text, markup)
        await callback.answer("Please complete 1-tap account verification first.", show_alert=True)
        return

    if not user["force_join_passed"]:
        channels = await db.get_active_force_channels()
        unjoined = await get_unjoined_channels(bot, user_id, channels)
        if unjoined:
            text, markup = build_force_join_view(unjoined)
            await safe_edit(callback.message, text, markup)
            await callback.answer()
            return
        await db.set_force_join_passed(user_id, True)
        await db.try_credit_referral(user_id, bot)
        await evaluate_adv_referral_qualification(db, user_id, bot)
        user = await db.get_user(user_id) or user

    ref_stats = await db.get_referral_stats(user_id)
    max_warnings = int(await db.get_setting("max_warnings_ban", "3"))
    text, markup = await build_dashboard_view_with_channels(
        user=user,
        ref_stats=ref_stats,
        max_warnings=max_warnings,
        is_admin=user_id in config.admin_ids,
        db=db,
        bot=bot,
    )
    await safe_edit(callback.message, text, markup)
    await callback.answer()


# ------------------------------------------------------------------
# Refer & Earn Screen
# ------------------------------------------------------------------
@user_router.callback_query(F.data == "menu:refer")
async def cb_refer(callback: CallbackQuery, db: Database, bot: Bot) -> None:
    if not callback.from_user or not callback.message:
        return

    user_id = callback.from_user.id
    me = await bot.get_me()
    ref_link = f"https://t.me/{me.username}?start=ref_{user_id}"

    settings = await db.get_all_settings()
    ref_stats = await db.get_referral_stats(user_id)
    user = await db.get_user(user_id) or {}
    qualified_refs = await get_qualified_referral_count(db, user_id)
    active_comm_pct = await get_user_active_commission_percent(
        db, user_id, settings=settings, qualified_ref_count=qualified_refs
    )

    simple_enabled = settings.get("simple_ref_enabled", "true").lower() == "true"
    adv_enabled = settings.get("adv_ref_enabled", "true").lower() == "true"
    comm_mode = (settings.get("commission_mode", "QUALIFIED_REFERRAL") or "OFF").upper()
    comm_earned = Decimal(str(user.get("commission_earned") or 0))

    lines: list[str] = [
        f"{e('gift')} <b>Total Invited:</b> <b>{ref_stats['total_referrals']}</b>"
        + (f" (Credited: <b>{ref_stats['credited_referrals']}</b>)" if simple_enabled else "")
        + (f" | Qualified: <b>{qualified_refs}</b>" if adv_enabled else ""),
    ]

    if simple_enabled:
        ref_reward = Decimal(settings.get("ref_reward", "0.05"))
        ref_condition = settings.get("ref_condition", "BOTH").upper()
        condition_desc = CONDITION_EXPLANATIONS.get(ref_condition, CONDITION_EXPLANATIONS["BOTH"])
        lines.append(
            f"\n{e('usdt')} <b>Simple Bonus:</b> <code>+${ref_reward:.4f} USDT</code> / referral\n"
            f"<i>Rule: {condition_desc}</i>"
        )

    if adv_enabled:
        req_fj = settings.get("adv_ref_require_force_join", "true").lower() == "true"
        req_x = settings.get("adv_ref_require_x_connect", "true").lower() == "true"
        req_tt = settings.get("adv_ref_require_tt_connect", "false").lower() == "true"
        min_tasks = max(0, int(settings.get("adv_ref_min_tasks", "1") or 0))
        plat = (settings.get("adv_ref_task_platform", "twitter") or "any").lower()
        plat_label = {
            "twitter": "X (Twitter)",
            "telegram": "Telegram",
            "tiktok": "TikTok",
        }.get(plat, "Any")
        checklist: list[str] = []
        if req_fj:
            checklist.append("Join required channels")
        if req_x:
            checklist.append("Connect X account")
        if req_tt:
            checklist.append("Connect TikTok account")
        if min_tasks > 0:
            checklist.append(f"Complete {min_tasks}+ {plat_label} task(s)")
        rules_str = " + ".join(checklist) if checklist else "No extra requirements"
        lines.append(
            f"\n{e('trophy')} <b>Advanced Tiers:</b> Unlock milestone USDT bonuses\n"
            f"<i>Qualification: {rules_str}</i>"
        )

    if comm_mode != "OFF":
        mode_hint = {
            "IMMEDIATE": "instant on every referral's tasks",
            "QUALIFIED_REFERRAL": "once referral qualifies",
            "TIER_ONLY": "unlocked via Referral Tiers",
        }.get(comm_mode, comm_mode)
        lines.append(
            f"\n{e('sparkles')} <b>Lifetime Commission:</b> <code>{active_comm_pct:.2f}%</code> ({mode_hint})\n"
            f"<i>Commission Earned:</i> <code>${comm_earned:.4f} USDT</code>"
        )

    share_text = quote("Earn free USDT by completing simple tasks! Join using my link:")
    share_url = f"https://t.me/share/url?url={quote(ref_link)}&text={share_text}"

    text = (
        f"{e('refer')} <b>Refer &amp; Earn Program</b>\n\n"
        f"<blockquote>"
        + "\n".join(lines)
        + f"</blockquote>\n\n"
        f"{e('link')} <b>Your Referral Link:</b>\n"
        f"<code>{ref_link}</code>"
    )

    kb_rows = []
    base_url = config.webhook_url.rstrip("/")
    if base_url.startswith("https://"):
        kb_rows.append(
            [
                btn(
                    "Open Rewards & Rank",
                    web_app=WebAppInfo(url=f"{base_url}/app"),
                    style="success",
                    emoji_key="trophy",
                ),
            ]
        )
    kb_rows.extend(
        [
            [
                btn("Copy Link", copy_text=ref_link, style="success", emoji_key="copy"),
                btn("Share Link", url=share_url, style="primary", emoji_key="share"),
            ],
            [btn("Back to Menu", callback_data="menu:dashboard", style="danger", emoji_key="back")],
        ]
    )
    markup = InlineKeyboardMarkup(inline_keyboard=kb_rows)
    await safe_edit(callback.message, text, markup)
    await callback.answer()


# ------------------------------------------------------------------
# Profile & Active Monitored Tasks
# ------------------------------------------------------------------
@user_router.callback_query(F.data == "menu:profile")
async def cb_profile(callback: CallbackQuery, db: Database) -> None:
    if not callback.from_user or not callback.message:
        return

    user = await db.get_user(callback.from_user.id)
    if not user:
        await callback.answer("User not found.", show_alert=True)
        return

    ref_stats = await db.get_referral_stats(callback.from_user.id)
    monitored = await db.get_active_monitored_tasks(callback.from_user.id)
    max_warnings = int(await db.get_setting("max_warnings_ban", "3"))
    wallet = escape(user["wallet_bep20"]) if user["wallet_bep20"] else "Not set"
    joined = user["created_at"].strftime("%Y-%m-%d")

    x_row = None
    tt_row = None
    try:
        x_row = await db.get_user_x_account(callback.from_user.id)
    except Exception:
        pass
    try:
        tt_row = await db.get_user_tiktok_account(callback.from_user.id)
    except Exception:
        pass

    x_summary = (
        f"<code>@{escape(str(x_row['x_username']))}</code> "
        f"({int(x_row.get('followers_count') or 0):,} followers)"
        if x_row
        else "Not linked"
    )
    tt_summary = (
        f"<code>@{escape(str(tt_row['tt_username']))}</code> "
        f"({int(tt_row.get('followers_count') or 0):,} followers · "
        f"{int(tt_row.get('likes_count') or 0):,} likes)"
        if tt_row
        else "Not linked"
    )

    text = (
        f"{e('profile')} <b>Profile &amp; Account Summary</b>\n\n"
        f"<blockquote>"
        f"{e('user')} <b>User ID:</b> <code>{user['user_id']}</code>\n"
        f"{e('usdt')} <b>Balance:</b> <code>${Decimal(user['balance']):.4f} USDT</code>\n"
        f"{e('trophy')} <b>Total Earned:</b> <code>${Decimal(user['total_earned']):.4f} USDT</code>\n"
        f"{e('withdraw')} <b>BEP-20 Wallet:</b> <code>{wallet}</code>\n"
        f"{e('link')} <b>X Account:</b> {x_summary}\n"
        f"{e('link')} <b>TikTok Account:</b> {tt_summary}\n"
        f"{e('refer')} <b>Referrals:</b> <b>{ref_stats['total_referrals']}</b> "
        f"(Credited: <b>{ref_stats['credited_referrals']}</b>)\n"
        f"{e('tasks')} <b>Completed Tasks:</b> <b>{user['tasks_completed_count']}</b>\n"
        f"{e('clock')} <b>Active Monitored:</b> <b>{len(monitored)}</b>\n"
        f"{e('warning')} <b>Warnings:</b> <b>{user['warnings_count']} / {max_warnings}</b>\n"
        f"<b>Member Since:</b> <code>{joined}</code>"
        f"</blockquote>"
    )
    markup = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                btn("X (Twitter) Account", callback_data="profile:x", style="primary", emoji_key="link"),
                btn("TikTok Account", callback_data="profile:tiktok", style="primary", emoji_key="link"),
            ],
            [
                btn(f"Monitored ({len(monitored)})", callback_data="profile:monitored", style="primary", emoji_key="clock"),
                btn("Wallet", callback_data="menu:wallet", style="success", emoji_key="wallet"),
            ],
            [btn("Back to Menu", callback_data="menu:dashboard", style="danger", emoji_key="back")],
        ]
    )
    await safe_edit(callback.message, text, markup)
    await callback.answer()


@user_router.callback_query(F.data == "profile:x")
async def cb_profile_x(callback: CallbackQuery, db: Database) -> None:
    if not callback.from_user or not callback.message:
        return

    user_id = callback.from_user.id
    x_row = None
    try:
        x_row = await db.get_user_x_account(user_id)
    except Exception as exc:
        logger.warning("Could not load X account for user %s: %s", user_id, exc)

    base_url = config.webhook_url.rstrip("/")
    rows = []

    if x_row:
        username = escape(str(x_row["x_username"]))
        display_name = escape(str(x_row.get("display_name") or x_row["x_username"]))
        followers = int(x_row.get("followers_count", 0))
        following = int(x_row.get("following_count", 0))
        created_at = x_row.get("account_created_at")
        age_days = 0
        if isinstance(created_at, datetime):
            dt_utc = created_at if created_at.tzinfo else created_at.replace(tzinfo=timezone.utc)
            age_days = max(0, int((datetime.now(timezone.utc) - dt_utc).total_seconds() // 86400))
        synced_at = x_row.get("last_synced_at")
        synced_str = (
            synced_at.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
            if isinstance(synced_at, datetime)
            else "N/A"
        )
        text = (
            f"{e('verified')} <b>X (Twitter) Account Linked</b>\n\n"
            f"<blockquote>"
            f"{e('user')} <b>Handle:</b> <code>@{username}</code> ({display_name})\n"
            f"{e('users')} <b>Followers:</b> <b>{followers:,}</b> | <b>Following:</b> <b>{following:,}</b>\n"
            f"{e('clock')} <b>Account Age:</b> <b>{age_days} days</b>\n"
            f"<b>Last Synced:</b> <code>{synced_str}</code>"
            f"</blockquote>\n\n"
            "Open the Task Mine Mini App to sync your X stats (once every 7 days) or complete X tasks!"
        )
        if base_url.startswith("https://"):
            rows.append(
                [
                    btn(
                        "Sync / Manage in Mini App",
                        web_app=WebAppInfo(url=f"{base_url}/app"),
                        style="success",
                        emoji_key="rocket",
                    )
                ]
            )
    else:
        text = (
            f"{e('link')} <b>Connect X (Twitter) Account</b>\n\n"
            f"<blockquote>"
            "Link your X account using our 1-tap Bio-Code verification in the Task Mine Mini App "
            "to unlock high-paying X Follow, Retweet, Reply, and Quote tasks!\n\n"
            f"{e('shield')} <b>Limit:</b> 1 X account per Telegram user (permanently bound by X ID)."
            f"</blockquote>"
        )
        if base_url.startswith("https://"):
            rows.append(
                [
                    btn(
                        "Connect X in Task Mine App",
                        web_app=WebAppInfo(url=f"{base_url}/app"),
                        style="success",
                        emoji_key="rocket",
                    )
                ]
            )

    rows.append([btn("Back to Profile", callback_data="menu:profile", style="danger", emoji_key="back")])
    await safe_edit(callback.message, text, InlineKeyboardMarkup(inline_keyboard=rows))
    await callback.answer()


@user_router.callback_query(F.data == "profile:tiktok")
async def cb_profile_tiktok(callback: CallbackQuery, db: Database) -> None:
    if not callback.from_user or not callback.message:
        return

    user_id = callback.from_user.id
    tt_row = None
    try:
        tt_row = await db.get_user_tiktok_account(user_id)
    except Exception as exc:
        logger.warning("Could not load TikTok account for user %s: %s", user_id, exc)

    base_url = config.webhook_url.rstrip("/")
    rows = []

    if tt_row:
        username = escape(str(tt_row["tt_username"]))
        display_name = escape(str(tt_row.get("display_name") or tt_row["tt_username"]))
        followers = int(tt_row.get("followers_count") or 0)
        following = int(tt_row.get("following_count") or 0)
        likes = int(tt_row.get("likes_count") or 0)
        videos = int(tt_row.get("video_count") or 0)
        privacy_label = "Private" if tt_row.get("is_private") else "Public"
        synced_at = tt_row.get("last_synced_at")
        synced_str = (
            synced_at.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
            if isinstance(synced_at, datetime)
            else "N/A"
        )
        text = (
            f"{e('verified')} <b>TikTok Account Linked</b>\n\n"
            f"<blockquote>"
            f"{e('user')} <b>Handle:</b> <code>@{username}</code> ({display_name})\n"
            f"{e('users')} <b>Followers:</b> <b>{followers:,}</b> | <b>Following:</b> <b>{following:,}</b>\n"
            f"{e('fire')} <b>Likes:</b> <b>{likes:,}</b> | <b>Videos:</b> <b>{videos:,}</b>\n"
            f"{e('shield')} <b>Privacy:</b> <b>{privacy_label}</b>\n"
            f"<b>Last Synced:</b> <code>{synced_str}</code>"
            f"</blockquote>\n\n"
            "Open the Task Mine Mini App to sync your TikTok stats (once every 7 days) or complete TikTok tasks!"
        )
        if base_url.startswith("https://"):
            rows.append(
                [
                    btn(
                        "Sync / Manage in Mini App",
                        web_app=WebAppInfo(url=f"{base_url}/app"),
                        style="success",
                        emoji_key="rocket",
                    )
                ]
            )
    else:
        text = (
            f"{e('link')} <b>Connect TikTok Account</b>\n\n"
            f"<blockquote>"
            "Link your TikTok account using our 1-tap Bio-Code verification in the Task Mine Mini App "
            "to unlock high-paying TikTok Follow, Comment, and Like tasks!\n\n"
            f"{e('shield')} <b>Limit:</b> 1 TikTok account per Telegram user (permanently bound by TikTok ID)."
            f"</blockquote>"
        )
        if base_url.startswith("https://"):
            rows.append(
                [
                    btn(
                        "Connect TikTok in Task Mine App",
                        web_app=WebAppInfo(url=f"{base_url}/app"),
                        style="success",
                        emoji_key="rocket",
                    )
                ]
            )

    rows.append([btn("Back to Profile", callback_data="menu:profile", style="danger", emoji_key="back")])
    await safe_edit(callback.message, text, InlineKeyboardMarkup(inline_keyboard=rows))
    await callback.answer()


@user_router.callback_query(F.data == "profile:monitored")
async def cb_profile_monitored(callback: CallbackQuery, db: Database) -> None:
    if not callback.from_user or not callback.message:
        return

    monitored = await db.get_active_monitored_tasks(callback.from_user.id)
    if not monitored:
        text = (
            f"{e('clock')} <b>Active Monitored Tasks</b>\n\n"
            f"<blockquote>{e('verified')} No channels are currently under stay monitoring. "
            f"All completed task rewards are safe!</blockquote>"
        )
    else:
        items = []
        for idx, item in enumerate(monitored, start=1):
            title = escape(item["title"])
            reward = Decimal(item["reward_paid"])
            expires_at: datetime = item["expires_at"]
            if expires_at.tzinfo is None:
                expires_at = expires_at.replace(tzinfo=timezone.utc)
            utc_str = expires_at.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
            remaining = _format_remaining(expires_at)
            items.append(
                f"<b>{idx}. {title}</b>\n"
                f"   {e('usdt')} <code>+${reward:.4f} USDT</code> | {e('clock')} <b>{remaining} left</b>\n"
                f"   Safe after: <code>{utc_str}</code>"
            )
        text = (
            f"{e('clock')} <b>Active Monitored Tasks ({len(monitored)})</b>\n\n"
            f"Do <b>not</b> leave these channels until their timer expires:\n\n"
            f"<blockquote>" + "\n\n".join(items) + "</blockquote>"
        )

    markup = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                btn("Refresh", callback_data="profile:monitored", style="primary", emoji_key="refresh"),
                btn("Profile", callback_data="menu:profile", style="primary", emoji_key="profile"),
            ],
            [btn("Back to Menu", callback_data="menu:dashboard", style="danger", emoji_key="back")],
        ]
    )
    await safe_edit(callback.message, text, markup)
    await callback.answer()


# ------------------------------------------------------------------
# Tasks Flow (Browse, Paginate, Verify + Auto-Close Channel Post)
# ------------------------------------------------------------------
async def _render_tasks_screen(
    callback: CallbackQuery, db: Database, bot: Bot, page: int = 0
) -> None:
    if not callback.from_user or not callback.message:
        return

    user_id = callback.from_user.id
    user = await db.get_user(user_id)
    if not user or user["is_banned"]:
        await callback.answer("Account unavailable.", show_alert=True)
        return

    if await needs_ip_verification(user, db):
        text, markup = build_ip_verify_view()
        await safe_edit(callback.message, text, markup)
        await callback.answer("Please complete 1-tap account verification first.", show_alert=True)
        return

    channels = await db.get_active_force_channels()
    unjoined = await get_unjoined_channels(bot, user_id, channels)
    if unjoined:
        await db.set_force_join_passed(user_id, False)
        text, markup = build_force_join_view(unjoined)
        await safe_edit(callback.message, text, markup)
        await callback.answer(
            "You left a required channel. Please rejoin to access tasks.",
            show_alert=True,
        )
        return

    x_enabled = (await db.get_setting("x_tasks_enabled", "true")).lower() == "true"
    tt_enabled = (await db.get_setting("tt_tasks_enabled", "true")).lower() == "true"
    tasks = await db.get_available_tasks_for_user(
        user_id, include_x=x_enabled, include_tiktok=tt_enabled
    )
    if not tasks:
        text = (
            f"{e('tasks')} <b>Available Tasks</b>\n\n"
            f"<blockquote>{e('sparkles')} You have completed all currently available tasks!\n"
            f"Check back later or watch our Task Channel for new drops.</blockquote>"
        )
        markup = InlineKeyboardMarkup(
            inline_keyboard=[
                [btn("Refresh Tasks", callback_data="menu:tasks", style="primary", emoji_key="refresh")],
                [btn("Back to Menu", callback_data="menu:dashboard", style="danger", emoji_key="back")],
            ]
        )
        await safe_edit(callback.message, text, markup)
        await callback.answer()
        return

    text, markup = build_task_card_view(tasks, page)
    await safe_edit(callback.message, text, markup)
    await callback.answer()


@user_router.callback_query(F.data == "menu:tasks")
async def cb_tasks(callback: CallbackQuery, db: Database, bot: Bot) -> None:
    await _render_tasks_screen(callback, db, bot, page=0)


@user_router.callback_query(F.data.startswith("tasks:page:"))
async def cb_tasks_page(callback: CallbackQuery, db: Database, bot: Bot) -> None:
    raw_page = callback.data.split(":")[-1]
    page = int(raw_page) if raw_page.isdigit() else 0
    await _render_tasks_screen(callback, db, bot, page=page)


@user_router.callback_query(F.data.startswith("task_verify:"))
async def cb_task_verify(
    callback: CallbackQuery, db: Database, bot: Bot, order_bot: Optional[Bot] = None
) -> None:
    if not callback.from_user or not callback.message:
        return

    user_id = callback.from_user.id
    user = await db.get_user(user_id)
    if not user or user["is_banned"]:
        await callback.answer("Account unavailable.", show_alert=True)
        return

    raw_id = callback.data.split(":")[-1]
    if not raw_id.isdigit():
        await callback.answer("Invalid task.", show_alert=True)
        return

    task_id = int(raw_id)
    lock_key = f"lock:task:{user_id}:{task_id}"
    if not await db.acquire_lock(lock_key, ttl=5):
        await callback.answer("Verification already in progress. Please wait.", show_alert=True)
        return

    try:
        task = await db.get_task_by_id(task_id)
        if not task or not task["is_active"]:
            await callback.answer("This task is no longer active.", show_alert=True)
            await _render_tasks_screen(callback, db, bot, page=0)
            return

        if task["max_users"] > 0 and task["current_users"] >= task["max_users"]:
            await callback.answer("This task has reached its maximum participants.", show_alert=True)
            await _render_tasks_screen(callback, db, bot, page=0)
            return

        from antifraud_service import check_task_antifraud_eligibility

        af_ok, af_err = await check_task_antifraud_eligibility(
            db, user, task, user.get("primary_device_id")
        )
        if not af_ok:
            await callback.answer((af_err or "Task unavailable for this account.")[:195], show_alert=True)
            return

        platform = (task.get("platform") or "telegram").lower()

        if platform == "twitter":
            if (await db.get_setting("x_tasks_enabled", "true")).lower() != "true":
                await callback.answer("X (Twitter) tasks are currently paused.", show_alert=True)
                return

            cd_rem = await db.check_and_set_cooldown(f"x:cd:{user_id}:{task_id}", ttl=15)
            if cd_rem > 0:
                await callback.answer(
                    f"Please wait {cd_rem}s before retrying X verification.",
                    show_alert=True,
                )
                return

            x_account = await ensure_fresh_x_profile(db, user_id)
            elig = check_x_task_eligibility(x_account, task)
            if not elig["eligible"]:
                await callback.answer(elig["reasons"][0][:195], show_alert=True)
                return

            assert x_account is not None
            try:
                verified, fail_msg = await verify_x_task_action(x_account, task)
            except XServiceError as exc:
                await callback.answer(exc.message[:195], show_alert=True)
                return

            if not verified:
                await callback.answer(fail_msg[:195], show_alert=True)
                return
        elif platform == "tiktok":
            if (await db.get_setting("tt_tasks_enabled", "true")).lower() != "true":
                await callback.answer("TikTok tasks are currently paused.", show_alert=True)
                return

            cd_rem = await db.check_and_set_cooldown(f"tt:cd:{user_id}:{task_id}", ttl=15)
            if cd_rem > 0:
                await callback.answer(
                    f"Please wait {cd_rem}s before retrying TikTok verification.",
                    show_alert=True,
                )
                return

            tt_account = await ensure_fresh_tiktok_profile(db, user_id)
            elig = check_tiktok_task_eligibility(tt_account, task)
            if not elig["eligible"]:
                await callback.answer(elig["reasons"][0][:195], show_alert=True)
                return

            assert tt_account is not None
            try:
                verified, fail_msg = await verify_tiktok_task_action(tt_account, task)
            except TikTokServiceError as exc:
                await callback.answer(exc.message[:195], show_alert=True)
                return

            if not verified:
                await callback.answer(fail_msg[:195], show_alert=True)
                return
        else:
            chat_id = parse_chat_id(task["chat_id"])
            try:
                member = await bot.get_chat_member(chat_id=chat_id, user_id=user_id)
                is_joined = member.status in JOINED_STATUSES
            except Exception as exc:
                logger.warning("Failed to verify task %s membership for user %s: %s", task_id, user_id, exc)
                is_joined = False

            if not is_joined:
                await callback.answer("You have not joined this channel yet!", show_alert=True)
                return

        result = await db.complete_task_atomic(user_id=user_id, task_id=task_id)
        if not result:
            await callback.answer("Task already completed or no longer available.", show_alert=True)
            await _render_tasks_screen(callback, db, bot, page=0)
            return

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
                logger.debug("register_retention_watch failed in bot handler for task %s: %s", task_id, exc)

        if user.get("primary_device_id"):
            try:
                await db.record_task_device_claim(
                    task_id=task_id,
                    device_id=user.get("primary_device_id"),
                    user_id=user_id,
                    ip_address=user.get("ip_address"),
                )
            except Exception as exc:
                logger.debug("record_task_device_claim failed in bot handler: %s", exc)

        # Auto-close Task Channel post if this completion filled the last slot
        if result["max_users"] > 0 and result["current_users"] >= result["max_users"]:
            await close_task_channel_post(bot, db, result)
            if result.get("client_order_id"):
                from order_service import handle_task_slot_filled_for_order

                await handle_task_slot_filled_for_order(db, order_bot, result)
            try:
                await publish_global_event(
                    "task_updated",
                    {
                        "action": "closed",
                        "task_id": task_id,
                        "title": result["title"],
                        "is_active": False,
                    },
                )
            except Exception as exc:
                logger.debug("Could not publish task_updated auto-close event: %s", exc)

        try:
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
        except Exception as exc:
            logger.debug("Could not publish task balance_updated event: %s", exc)

        await db.try_credit_referral(user_id, bot)
        await evaluate_adv_referral_qualification(db, user_id, bot)
        await credit_task_commission(db, user_id, task_id, result["reward"], bot)

        expires_at: datetime = result["expires_at"]
        if expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=timezone.utc)
        formatted_utc_time = expires_at.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
        title = escape(result["title"])
        reward = result["reward"]
        stay_hours = result["stay_hours"]

        if stay_hours <= 0:
            text = (
                f"{e('success')} <b>Task Completed!</b> <code>+${reward:.4f} USDT</code> credited.\n\n"
                f"<blockquote>"
                f"{e('verified')} <b>Instant Safe:</b> Your reward for <b>{title}</b> is permanently locked!"
                f"</blockquote>"
            )
        else:
            text = (
                f"{e('success')} <b>Task Completed!</b> <code>+${reward:.4f} USDT</code> credited.\n\n"
                f"<blockquote>"
                f"{e('warning')} <b>IMPORTANT:</b> Do NOT undo/leave <b>{title}</b> before "
                f"<b>{stay_hours} hours</b> (safe after <code>{formatted_utc_time}</code>). "
                f"Leaving early will deduct your balance and give you a warning!"
                f"</blockquote>"
            )
        markup = InlineKeyboardMarkup(
            inline_keyboard=[
                [btn("Next Task", callback_data="menu:tasks", style="success", emoji_key="rocket")],
                [
                    btn("Monitored Tasks", callback_data="profile:monitored", style="primary", emoji_key="clock"),
                    btn("Back to Menu", callback_data="menu:dashboard", style="danger", emoji_key="back"),
                ],
            ]
        )
        await safe_edit(callback.message, text, markup)
        await callback.answer(f"+${reward:.4f} USDT credited!")
    finally:
        await db.release_lock(lock_key)


# ------------------------------------------------------------------
# USDT BEP-20 Wallet & Withdrawal System
# ------------------------------------------------------------------
async def _build_wallet_view(
    user: dict[str, Any], db: Database
) -> tuple[str, InlineKeyboardMarkup]:
    settings = await db.get_all_settings()
    pm = get_payment_methods_config(settings)
    uid_cfg = pm["binance_uid"]
    bep_cfg = pm["bep20"]

    balance = Decimal(user["balance"])
    wallet_bep20 = escape(user["wallet_bep20"]) if user.get("wallet_bep20") else "Not set"
    binance_uid = escape(user["binance_uid"]) if user.get("binance_uid") else "Not set"
    recent = await db.get_user_withdrawals(user["user_id"], limit=3)

    recent_block = ""
    if recent:
        status_icons = {"pending": e("pending"), "approved": e("success"), "rejected": e("error")}
        rec_lines = []
        for w in recent:
            m_tag = "UID" if (w.get("payment_method") or "bep20") == "binance_uid" else "BEP-20"
            net_v = Decimal(w.get("net_amount") if w.get("net_amount") is not None else w["amount"])
            rec_lines.append(
                f"{status_icons.get(w['status'], '•')} <b>#{w['id']}</b> [{m_tag}] — "
                f"<code>${net_v:.4f} USDT</code> ({w['status']})"
            )
        recent_block = "\n\n<b>Recent Withdrawals:</b>\n<blockquote>" + "\n".join(rec_lines) + "</blockquote>"

    uid_fee_str = format_fee_summary(uid_cfg["fee_type"], uid_cfg["fee_value"])
    bep_fee_str = format_fee_summary(bep_cfg["fee_type"], bep_cfg["fee_value"])

    method_lines: list[str] = []
    if uid_cfg["enabled"]:
        method_lines.append(
            f"{e('usdt')} <b>Binance UID:</b> <code>{binance_uid}</code>\n"
            f"<i>Min: ${uid_cfg['min_withdraw']:.2f} | Fee: {uid_fee_str}</i>"
        )
    if bep_cfg["enabled"]:
        method_lines.append(
            f"{e('bsc')} <b>BEP-20 Address:</b>\n<code>{wallet_bep20}</code>\n"
            f"<i>Min: ${bep_cfg['min_withdraw']:.2f} | Fee: {bep_fee_str}</i>"
        )
    if not method_lines:
        method_lines.append("<i>Withdrawals are temporarily paused by admin.</i>")

    text = (
        f"{e('wallet')} <b>Wallet &amp; Withdraw</b>\n\n"
        f"<blockquote>"
        f"{e('money_bag')} <b>Available Balance:</b> <code>${balance:.4f} USDT</code>\n\n"
        + "\n\n".join(method_lines)
        + f"</blockquote>"
        f"{recent_block}"
    )

    kb_rows = []
    wd_row = []
    if uid_cfg["enabled"]:
        wd_row.append(
            btn(
                "Withdraw Binance UID",
                callback_data="wallet:withdraw:binance_uid",
                style="success",
                emoji_key="usdt",
            )
        )
    if bep_cfg["enabled"]:
        wd_row.append(
            btn(
                "Withdraw BEP-20",
                callback_data="wallet:withdraw:bep20",
                style="success",
                emoji_key="bsc",
            )
        )
    if wd_row:
        kb_rows.append(wd_row)

    set_row = []
    if uid_cfg["enabled"]:
        set_row.append(btn("Set Binance UID", callback_data="wallet:set:binance_uid", style="primary", emoji_key="settings"))
    if bep_cfg["enabled"]:
        set_row.append(btn("Set BEP-20", callback_data="wallet:set:bep20", style="primary", emoji_key="settings"))
    if set_row:
        kb_rows.append(set_row)

    kb_rows.append([btn("Back to Menu", callback_data="menu:dashboard", style="danger", emoji_key="back")])
    return text, InlineKeyboardMarkup(inline_keyboard=kb_rows)


@user_router.callback_query(F.data == "menu:wallet")
async def cb_wallet(callback: CallbackQuery, db: Database, state: FSMContext) -> None:
    await state.clear()
    if not callback.from_user or not callback.message:
        return

    user = await db.get_user(callback.from_user.id)
    if not user or user["is_banned"]:
        await callback.answer("Account unavailable.", show_alert=True)
        return

    text, markup = await _build_wallet_view(user, db)
    await safe_edit(callback.message, text, markup)
    await callback.answer()


@user_router.callback_query(F.data.in_({"wallet:set", "wallet:set:bep20", "wallet:set:binance_uid"}))
async def cb_wallet_set(callback: CallbackQuery, state: FSMContext) -> None:
    if not callback.message:
        return
    method = "binance_uid" if callback.data.endswith(":binance_uid") else "bep20"
    await state.set_state(WithdrawStates.waiting_wallet)
    await state.update_data(set_dest_method=method)

    if method == "binance_uid":
        text = (
            f"{e('usdt')} <b>Set Binance Pay UID</b>\n\n"
            f"<blockquote>Send your numeric <b>Binance UID</b> (6 to 15 digits).\n"
            f"Example: <code>123456789</code></blockquote>"
        )
    else:
        text = (
            f"{e('withdraw')} <b>Set BEP-20 Wallet Address</b>\n\n"
            f"<blockquote>Send your <b>USDT (BEP-20 / BSC)</b> wallet address.\n"
            f"Format: starts with <code>0x</code> followed by 40 hex characters.</blockquote>"
        )
    markup = InlineKeyboardMarkup(
        inline_keyboard=[[btn("Cancel", callback_data="menu:wallet", style="danger", emoji_key="back")]]
    )
    await safe_edit(callback.message, text, markup)
    await callback.answer()


@user_router.message(WithdrawStates.waiting_wallet)
async def msg_wallet_set(message: Message, db: Database, state: FSMContext) -> None:
    if not message.from_user:
        return
    data = await state.get_data()
    method = normalize_payment_method(data.get("set_dest_method") or "bep20")
    destination = (message.text or "").strip()

    valid, err_msg = validate_destination(method, destination)
    if not valid:
        await message.answer(
            f"{e('error')} <b>Invalid Destination</b>\n\n"
            f"<blockquote>{escape(err_msg)}</blockquote>",
            reply_markup=InlineKeyboardMarkup(
                inline_keyboard=[[btn("Cancel", callback_data="menu:wallet", style="danger", emoji_key="back")]]
            ),
        )
        return

    from antifraud_service import CONFLICT_IDENTITY_ERROR, check_and_lock_identity

    id_type = "binance_uid" if method == "binance_uid" else "bep20_wallet"
    lock_ok, _conflict_owner = await check_and_lock_identity(
        db, message.from_user.id, id_type, destination
    )
    if not lock_ok:
        await message.answer(
            f"{e('error')} <b>Payout Destination Locked</b>\n\n"
            f"<blockquote>{escape(CONFLICT_IDENTITY_ERROR)}</blockquote>",
            reply_markup=InlineKeyboardMarkup(
                inline_keyboard=[[btn("Back to Wallet", callback_data="menu:wallet", style="danger", emoji_key="back")]]
            ),
        )
        return

    await db.set_user_payout_destination(message.from_user.id, method, destination)
    await state.clear()
    user = await db.get_user(message.from_user.id)
    saved_label = "Binance UID" if method == "binance_uid" else "BEP-20 Wallet"
    if user:
        text, markup = await _build_wallet_view(user, db)
        await message.answer(
            f"{e('success')} <b>{saved_label} Saved!</b>\n\n{text}",
            reply_markup=markup,
            disable_web_page_preview=True,
        )


@user_router.callback_query(
    F.data.in_({"wallet:withdraw", "wallet:withdraw:bep20", "wallet:withdraw:binance_uid"})
)
async def cb_wallet_withdraw(
    callback: CallbackQuery, db: Database, bot: Bot, state: FSMContext
) -> None:
    if not callback.from_user or not callback.message:
        return

    user_id = callback.from_user.id
    user = await db.get_user(user_id)
    if not user or user["is_banned"]:
        await callback.answer("Your account is restricted from withdrawing.", show_alert=True)
        return

    channels = await db.get_active_force_channels()
    unjoined = await get_unjoined_channels(bot, user_id, channels)
    if unjoined:
        await db.set_force_join_passed(user_id, False)
        text, markup = build_force_join_view(unjoined)
        await safe_edit(callback.message, text, markup)
        await callback.answer(
            "You must remain joined in all required channels to withdraw.",
            show_alert=True,
        )
        return

    method = "binance_uid" if callback.data.endswith(":binance_uid") else "bep20"
    settings = await db.get_all_settings()
    pm = get_payment_methods_config(settings)
    cfg = pm.get(method)
    if not cfg or not cfg["enabled"]:
        await callback.answer("This payment method is currently disabled.", show_alert=True)
        return

    destination = (
        (user.get("binance_uid") or "").strip()
        if method == "binance_uid"
        else (user.get("wallet_bep20") or "").strip()
    )
    if not destination:
        missing_msg = (
            "Please set your Binance UID first!"
            if method == "binance_uid"
            else "Please set your BEP-20 wallet address first!"
        )
        await callback.answer(missing_msg, show_alert=True)
        return

    min_withdraw = Decimal(str(cfg["min_withdraw"]))
    balance = Decimal(user["balance"])
    if balance < min_withdraw:
        await callback.answer(
            f"Insufficient balance! Min for {cfg['label']} is ${min_withdraw:.2f} USDT.",
            show_alert=True,
        )
        return

    fee_str = format_fee_summary(cfg["fee_type"], cfg["fee_value"])
    await state.set_state(WithdrawStates.waiting_amount)
    await state.update_data(wd_method=method)

    text = (
        f"{e('withdraw')} <b>Request Withdrawal ({escape(cfg['label'])})</b>\n\n"
        f"<blockquote>"
        f"{e('usdt')} <b>Available Balance:</b> <code>${balance:.4f} USDT</code>\n"
        f"<b>Min Withdrawal:</b> <code>${min_withdraw:.2f} USDT</code>\n"
        f"<b>Fee:</b> <code>{fee_str}</code>"
        f"</blockquote>\n\n"
        "Type the gross USDT amount you want to withdraw, or tap <b>Withdraw All</b>:"
    )
    markup = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                btn(
                    f"Withdraw All (${balance:.4f})",
                    callback_data="wallet:withdraw_all",
                    style="success",
                    emoji_key="usdt",
                )
            ],
            [btn("Cancel", callback_data="menu:wallet", style="danger", emoji_key="back")],
        ]
    )
    await safe_edit(callback.message, text, markup)
    await callback.answer()


def _build_withdraw_confirm_view(
    breakdown: dict[str, Any], destination: str
) -> tuple[str, InlineKeyboardMarkup]:
    method = breakdown["method"]
    dest_label = "Binance UID" if method == "binance_uid" else "BEP-20 Address"
    method_title = format_method_title(method, breakdown["fee_amount"])
    text = (
        f"{e('withdraw')} <b>Confirm Withdrawal</b>\n\n"
        f"<blockquote>"
        f"{e('bsc')} <b>Method:</b> <b>{escape(method_title)}</b>\n"
        f"{e('usdt')} <b>Gross Amount:</b> <code>${breakdown['gross_amount']:.4f} USDT</code>\n"
        f"<b>Fee:</b> <code>${breakdown['fee_amount']:.4f} USDT</code>\n"
        f"{e('money_bag')} <b>Net You Receive:</b> <code>${breakdown['net_amount']:.4f} USDT</code>\n"
        f"<b>{dest_label}:</b>\n<code>{escape(destination)}</code>"
        f"</blockquote>\n\n"
        f"Double-check your {dest_label} before confirming."
    )
    markup = InlineKeyboardMarkup(
        inline_keyboard=[
            [btn("Confirm Withdraw", callback_data="wallet:confirm", style="success", emoji_key="success")],
            [btn("Cancel", callback_data="menu:wallet", style="danger", emoji_key="back")],
        ]
    )
    return text, markup


@user_router.callback_query(F.data == "wallet:withdraw_all", WithdrawStates.waiting_amount)
async def cb_wallet_withdraw_all(
    callback: CallbackQuery, db: Database, state: FSMContext
) -> None:
    if not callback.from_user or not callback.message:
        return

    data = await state.get_data()
    method = normalize_payment_method(data.get("wd_method") or "bep20")
    user = await db.get_user(callback.from_user.id)
    settings = await db.get_all_settings()
    if not user:
        await state.clear()
        return

    destination = (
        (user.get("binance_uid") or "").strip()
        if method == "binance_uid"
        else (user.get("wallet_bep20") or "").strip()
    )
    amount = Decimal(user["balance"])
    try:
        breakdown = calculate_payout_breakdown(method, amount, settings)
    except ValueError as exc:
        await callback.answer(str(exc), show_alert=True)
        return

    if not destination:
        await state.clear()
        await callback.answer("Payout destination not set.", show_alert=True)
        return

    await state.update_data(wd_amount=str(breakdown["gross_amount"]), wd_method=method)
    text, markup = _build_withdraw_confirm_view(breakdown, destination)
    await safe_edit(callback.message, text, markup)
    await callback.answer()


@user_router.message(WithdrawStates.waiting_amount)
async def msg_wallet_amount(
    message: Message, db: Database, state: FSMContext
) -> None:
    if not message.from_user:
        return

    data = await state.get_data()
    method = normalize_payment_method(data.get("wd_method") or "bep20")
    user = await db.get_user(message.from_user.id)
    if not user or user["is_banned"]:
        await state.clear()
        return

    destination = (
        (user.get("binance_uid") or "").strip()
        if method == "binance_uid"
        else (user.get("wallet_bep20") or "").strip()
    )
    if not destination:
        await state.clear()
        return

    settings = await db.get_all_settings()
    balance = Decimal(user["balance"])
    cancel_kb = InlineKeyboardMarkup(
        inline_keyboard=[[btn("Cancel", callback_data="menu:wallet", style="danger", emoji_key="back")]]
    )

    try:
        amount = Decimal((message.text or "").strip().replace("$", ""))
    except InvalidOperation:
        await message.answer("Please enter a valid number (e.g. <code>1.50</code>).", reply_markup=cancel_kb)
        return

    if amount > balance:
        await message.answer(
            f"Amount exceeds your available balance (<code>${balance:.4f} USDT</code>). Try again:",
            reply_markup=cancel_kb,
        )
        return

    try:
        breakdown = calculate_payout_breakdown(method, amount, settings)
    except ValueError as exc:
        await message.answer(f"{e('error')} {escape(str(exc))}", reply_markup=cancel_kb)
        return

    await state.update_data(wd_amount=str(breakdown["gross_amount"]), wd_method=method)
    text, markup = _build_withdraw_confirm_view(breakdown, destination)
    await message.answer(text, reply_markup=markup, disable_web_page_preview=True)


@user_router.callback_query(F.data == "wallet:confirm")
async def cb_wallet_confirm(
    callback: CallbackQuery, db: Database, bot: Bot, state: FSMContext
) -> None:
    if not callback.from_user or not callback.message:
        return

    data = await state.get_data()
    raw_amount = data.get("wd_amount")
    method = normalize_payment_method(data.get("wd_method") or "bep20")
    if not raw_amount:
        await callback.answer("Withdrawal session expired. Please start again.", show_alert=True)
        return

    user_id = callback.from_user.id
    user = await db.get_user(user_id)
    if not user or user["is_banned"]:
        await state.clear()
        await callback.answer("Unable to process withdrawal.", show_alert=True)
        return

    destination = (
        (user.get("binance_uid") or "").strip()
        if method == "binance_uid"
        else (user.get("wallet_bep20") or "").strip()
    )
    valid_dest, _ = validate_destination(method, destination)
    if not valid_dest:
        await state.clear()
        await callback.answer("Invalid payout destination.", show_alert=True)
        return

    settings = await db.get_all_settings()
    try:
        breakdown = calculate_payout_breakdown(method, Decimal(raw_amount), settings)
    except ValueError as exc:
        await state.clear()
        await callback.answer(str(exc), show_alert=True)
        return

    from antifraud_service import CONFLICT_IDENTITY_ERROR, check_and_lock_identity

    id_type = "binance_uid" if method == "binance_uid" else "bep20_wallet"
    lock_ok, _conflict_owner = await check_and_lock_identity(
        db, user_id, id_type, destination
    )
    if not lock_ok:
        await state.clear()
        await callback.answer(CONFLICT_IDENTITY_ERROR[:195], show_alert=True)
        return

    wd = await db.create_withdrawal_atomic(
        user_id=user_id,
        amount=breakdown["gross_amount"],
        wallet_bep20=destination,
        payment_method=method,
        fee_amount=breakdown["fee_amount"],
        net_amount=breakdown["net_amount"],
    )
    await state.clear()

    if not wd:
        await callback.answer("Insufficient balance or account restricted.", show_alert=True)
        return

    dest_label = "Binance UID" if method == "binance_uid" else "Wallet"
    method_title = format_method_title(method, breakdown["fee_amount"])
    user_text = (
        f"{e('success')} <b>Withdrawal Request Submitted!</b>\n\n"
        f"<blockquote>"
        f"<b>Ticket ID:</b> <code>#{wd['id']}</code>\n"
        f"{e('bsc')} <b>Method:</b> <b>{escape(method_title)}</b>\n"
        f"{e('usdt')} <b>Gross:</b> <code>${breakdown['gross_amount']:.4f}</code> | "
        f"<b>Fee:</b> <code>${breakdown['fee_amount']:.4f}</code>\n"
        f"{e('money_bag')} <b>Net to Receive:</b> <code>${breakdown['net_amount']:.4f} USDT</code>\n"
        f"<b>{dest_label}:</b> <code>{escape(destination)}</code>\n"
        f"{e('pending')} <b>Status:</b> Pending Admin Approval"
        f"</blockquote>\n\n"
        "You will be notified as soon as your payout is processed."
    )
    user_kb = InlineKeyboardMarkup(
        inline_keyboard=[[btn("Back to Menu", callback_data="menu:dashboard", style="primary", emoji_key="home")]]
    )
    await safe_edit(callback.message, user_text, user_kb)
    await callback.answer("Withdrawal submitted!")

    try:
        await publish_user_event(
            user_id,
            "balance_updated",
            {
                "balance": float(wd["new_balance"]),
                "reason": "withdrawal_pending",
                "amount": float(-breakdown["gross_amount"]),
            },
        )
    except Exception as exc:
        logger.debug("Could not publish withdrawal balance_updated event: %s", exc)

    await send_admin_payout_ticket(bot, wd)


async def send_admin_payout_ticket(bot: Bot, wd: dict[str, Any]) -> None:
    """Dispatch the upgraded Multi-Payment Admin Payout Ticket to all ADMIN_IDS."""
    user_id = wd["user_id"]
    gross = Decimal(wd["amount"])
    fee = Decimal(wd.get("fee_amount") or 0)
    net = Decimal(wd["net_amount"]) if wd.get("net_amount") is not None else (gross - fee)
    method = normalize_payment_method(wd.get("payment_method") or "bep20")
    is_uid = method == "binance_uid"
    is_xrocket = method == "xrocket"
    method_title = format_method_title(method, fee)
    dest_label = "Telegram ID" if is_xrocket else ("Binance UID" if is_uid else "BEP-20 Address")
    copy_label = "Copy Telegram ID" if is_xrocket else ("Copy Binance UID" if is_uid else "Copy BEP-20 Address")
    uname = f"@{wd['username']}" if wd.get("username") else "N/A"
    trust_line = ""
    if is_xrocket:
        trust = str(wd.get("trust_status") or "organic")
        trust_line = f"{e('shield')} <b>Trust Status:</b> <code>{escape(trust)}</code>\n"

    ticket_text = (
        f"{e('bell')} <b>New Payout Ticket #{wd['id']}</b>\n\n"
        f"<blockquote>"
        f"{e('user')} <b>User:</b> {escape(wd.get('full_name') or 'User')} ({escape(uname)})\n"
        f"<b>User ID:</b> <code>{user_id}</code>\n"
        f"{trust_line}"
        f"<b>Remaining Balance:</b> <code>${Decimal(wd['new_balance']):.4f} USDT</code>\n"
        f"<b>Total Earned:</b> <code>${Decimal(wd['total_earned']):.4f} USDT</code>\n"
        f"{e('warning')} <b>Warnings:</b> <b>{wd['warnings_count']}</b>\n"
        f"{e('bsc')} <b>Method:</b> <b>{escape(method_title)}</b>\n"
        f"{e('usdt')} <b>Gross:</b> <code>${gross:.4f}</code> | <b>Fee:</b> <code>${fee:.4f}</code>\n"
        f"{e('money_bag')} <b>Net to Send:</b> <code>${net:.4f} USDT</code>\n"
        f"<b>{dest_label}:</b>\n<code>{escape(wd['wallet_bep20'])}</code>"
        f"</blockquote>"
    )

    kb_rows = [
        [btn(copy_label, copy_text=wd["wallet_bep20"], style="primary", emoji_key="copy")],
    ]
    if is_xrocket:
        kb_rows.append(
            [
                btn(
                    "Approve & Pay via xRocket ⚡",
                    callback_data=f"wd_xrocket_pay:{wd['id']}",
                    style="success",
                    emoji_key="rocket",
                )
            ]
        )
        kb_rows.append(
            [
                btn("Manual Paid", callback_data=f"wd_approve_notx:{wd['id']}", style="primary", emoji_key="success"),
                btn("Reject & Refund", callback_data=f"wd_reject:{wd['id']}", style="danger", emoji_key="error"),
            ]
        )
    elif is_uid:
        kb_rows.append(
            [
                btn("1-Tap Instant Approve", callback_data=f"wd_approve_notx:{wd['id']}", style="success", emoji_key="success"),
                btn("Approve + Order ID", callback_data=f"wd_approve:{wd['id']}", style="primary", emoji_key="tx_hash"),
            ]
        )
        kb_rows.append([btn("Reject & Refund", callback_data=f"wd_reject:{wd['id']}", style="danger", emoji_key="error")])
    else:
        kb_rows.append(
            [
                btn("Approve & Send TxHash", callback_data=f"wd_approve:{wd['id']}", style="success", emoji_key="success"),
                btn("Reject & Refund", callback_data=f"wd_reject:{wd['id']}", style="danger", emoji_key="error"),
            ]
        )

    ticket_kb = InlineKeyboardMarkup(inline_keyboard=kb_rows)
    for admin_id in config.admin_ids:
        try:
            await bot.send_message(
                chat_id=admin_id,
                text=ticket_text,
                reply_markup=ticket_kb,
                disable_web_page_preview=True,
            )
        except Exception as exc:
            logger.warning("Could not send payout ticket #%s to admin %s: %s", wd["id"], admin_id, exc)


# ------------------------------------------------------------------
# Quick Mute Callbacks for Private Bot Notifications
# ------------------------------------------------------------------
@user_router.callback_query(F.data.startswith("notif_mute:"))
async def cb_notif_mute(callback: CallbackQuery, db: Database) -> None:
    if not callback.from_user:
        return
    kind = (callback.data or "").split(":", 1)[-1].strip().lower()
    user_id = callback.from_user.id

    if kind == "commission":
        await db.update_user_notification_prefs(user_id, notify_commission=False)
        label = "Commission alerts"
    elif kind == "tasks":
        await db.update_user_notification_prefs(user_id, notify_tasks=False)
        label = "New task alerts"
    elif kind == "streak":
        await db.update_user_notification_prefs(user_id, notify_streak=False)
        label = "Daily streak reminders"
    else:
        await callback.answer("Unknown notification setting.", show_alert=False)
        return

    await callback.answer(
        f"🔕 {label} muted. You can re-enable anytime in Mini App → Profile.",
        show_alert=True,
    )


# ------------------------------------------------------------------
# Phase BC-1: Broadcast Command Trigger Button Handler (`bcast_cmd:*`)
# ------------------------------------------------------------------
@user_router.callback_query(F.data.startswith("bcast_cmd:"))
async def cb_broadcast_command_trigger(
    callback: CallbackQuery,
    db: Database,
    bot: Bot,
    state: FSMContext,
) -> None:
    if not callback.from_user:
        return
    cmd = (callback.data or "").split(":", 1)[1].strip().lower()
    await callback.answer()
    await state.clear()

    tg_user = callback.from_user
    user, _ = await db.register_or_update_user(
        user_id=tg_user.id,
        username=tg_user.username,
        full_name=tg_user.full_name,
    )
    if user.get("is_banned"):
        if callback.message:
            await callback.message.answer(
                f"{e('banned')} <b>Account Suspended</b>\n\n"
                "<blockquote>Your account has been banned for violating the rules.</blockquote>"
            )
        return

    if cmd in ("/cancel", "/close"):
        if callback.message:
            try:
                await callback.message.delete()
            except Exception:
                pass
        return

    base_url = (config.webhook_url or "").strip().rstrip("/")
    miniapp_url = f"{base_url}/app" if base_url.startswith("https://") else ""

    def _miniapp_btn(label: str, path: str = "/app", style: str = "success", emoji_key: str = "rocket"):
        if base_url.startswith("https://"):
            return btn(label, web_app=WebAppInfo(url=f"{base_url}{path}"), style=style, emoji_key=emoji_key)
        return btn("Open Dashboard", callback_data="menu:dashboard", style=style, emoji_key="dashboard")

    if cmd == "/tasks":
        tasks = await db.get_available_tasks_for_user(tg_user.id)
        if tasks and callback.message:
            text, markup = build_task_card_view(tasks, 0)
            await callback.message.answer(text, reply_markup=markup, disable_web_page_preview=True)
            return
        if callback.message:
            kb = InlineKeyboardMarkup(
                inline_keyboard=[
                    [_miniapp_btn("Open Tasks in Mini App", "/app", "success", "tasks")],
                    [btn("Main Dashboard", callback_data="menu:dashboard", style="primary", emoji_key="dashboard")],
                ]
            )
            await callback.message.answer(
                f"{e('tasks')} <b>Available Tasks</b>\n\n"
                f"<blockquote>Open the Mini App to browse all live Telegram, X, TikTok &amp; AdsGram earning tasks!</blockquote>",
                reply_markup=kb,
                disable_web_page_preview=True,
            )
        return

    if cmd in ("/payout", "/withdraw", "/wallet"):
        if callback.message:
            kb = InlineKeyboardMarkup(
                inline_keyboard=[
                    [_miniapp_btn("Open Instant Payouts", "/app", "success", "withdraw")],
                    [
                        btn("Wallet Menu", callback_data="menu:wallet", style="primary", emoji_key="wallet"),
                        btn("Dashboard", callback_data="menu:dashboard", style="primary", emoji_key="dashboard"),
                    ],
                ]
            )
            await callback.message.answer(
                f"{e('withdraw')} <b>Wallet &amp; Instant Payouts</b>\n\n"
                f"<blockquote>"
                f"{e('usdt')} <b>Available Balance:</b> <code>${Decimal(user['balance']):.4f} USDT</code>\n"
                f"Withdraw via <b>xRocket Wallet (Instant)</b>, <b>Binance UID</b>, or <b>USDT (BEP-20)</b>."
                f"</blockquote>",
                reply_markup=kb,
                disable_web_page_preview=True,
            )
        return

    if cmd == "/streak":
        if callback.message:
            streak_days = int(user.get("streak_days") or 0)
            tm_bal = Decimal(user.get("tm_balance") or 0)
            kb = InlineKeyboardMarkup(
                inline_keyboard=[
                    [_miniapp_btn("Claim Daily Streak (TM)", "/app", "success", "fire")],
                    [btn("Main Dashboard", callback_data="menu:dashboard", style="primary", emoji_key="dashboard")],
                ]
            )
            await callback.message.answer(
                f"{e('fire')} <b>Daily Streak &amp; TM Rewards</b>\n\n"
                f"<blockquote>"
                f"<b>Current Streak:</b> <b>{streak_days} Days</b>\n"
                f"{e('sparkles')} <b>TM Balance:</b> <code>{tm_bal:.2f} TM</code>\n"
                f"Tap below to check in and protect your daily streak!"
                f"</blockquote>",
                reply_markup=kb,
                disable_web_page_preview=True,
            )
        return

    if cmd in ("/rewards", "/refer"):
        if callback.message:
            kb = InlineKeyboardMarkup(
                inline_keyboard=[
                    [_miniapp_btn("Open Rewards & Quests", "/app", "success", "gift")],
                    [
                        btn("Referral Hub", callback_data="menu:refer", style="primary", emoji_key="refer"),
                        btn("Dashboard", callback_data="menu:dashboard", style="primary", emoji_key="dashboard"),
                    ],
                ]
            )
            await callback.message.answer(
                f"{e('gift')} <b>Rewards, Tiers &amp; Quests</b>\n\n"
                f"<blockquote>Earn lifetime referral commissions, unlock referral tiers, and claim milestone USDT quests!</blockquote>",
                reply_markup=kb,
                disable_web_page_preview=True,
            )
        return

    if cmd == "/profile":
        if callback.message:
            kb = InlineKeyboardMarkup(
                inline_keyboard=[
                    [_miniapp_btn("Open Full Profile", "/app", "primary", "profile")],
                    [
                        btn("Bot Profile", callback_data="menu:profile", style="primary", emoji_key="user"),
                        btn("Dashboard", callback_data="menu:dashboard", style="primary", emoji_key="dashboard"),
                    ],
                ]
            )
            await callback.message.answer(
                f"{e('profile')} <b>Your Task Mine Profile</b>\n\n"
                f"<blockquote>"
                f"{e('usdt')} <b>Balance:</b> <code>${Decimal(user['balance']):.4f} USDT</code>\n"
                f"{e('tasks')} <b>Completed Tasks:</b> <b>{int(user.get('tasks_completed_count') or 0)}</b>"
                f"</blockquote>",
                reply_markup=kb,
                disable_web_page_preview=True,
            )
        return

    if cmd == "/order":
        if callback.message:
            order_uname = config.order_bot_username
            rows = []
            if order_uname:
                rows.append([btn(f"Open @{order_uname}", url=f"https://t.me/{order_uname}", style="success", emoji_key="rocket")])
            if config.resolved_order_miniapp_url.startswith("https://"):
                rows.append([btn("Order Marketplace Mini App", web_app=WebAppInfo(url=config.resolved_order_miniapp_url), style="primary", emoji_key="tasks")])
            rows.append([btn("Main Dashboard", callback_data="menu:dashboard", style="primary", emoji_key="dashboard")])
            await callback.message.answer(
                f"{e('rocket')} <b>Task Mine Order Marketplace</b>\n\n"
                f"<blockquote>Promote your Telegram Channel, X (Twitter), or TikTok with real organic users!</blockquote>",
                reply_markup=InlineKeyboardMarkup(inline_keyboard=rows),
                disable_web_page_preview=True,
            )
        return

    if cmd == "/help":
        if callback.message:
            kb = InlineKeyboardMarkup(
                inline_keyboard=[
                    [_miniapp_btn("Open Task Mine App", "/app", "success", "rocket")],
                    [btn("Main Dashboard", callback_data="menu:dashboard", style="primary", emoji_key="dashboard")],
                ]
            )
            await callback.message.answer(
                f"{e('shield')} <b>Task Mine Quick Guide</b>\n\n"
                f"<blockquote>"
                f"1. Complete verified Telegram, X &amp; TikTok tasks to earn USDT.\n"
                f"2. Claim your Daily Streak every day to earn TM tokens.\n"
                f"3. Invite friends for lifetime commissions &amp; tier bonuses.\n"
                f"4. Withdraw anytime via xRocket (Instant), Binance UID, or BEP-20!"
                f"</blockquote>",
                reply_markup=kb,
                disable_web_page_preview=True,
            )
        return

    # Default (`/start` or any unrecognized command): run standard start/dashboard flow
    if await needs_ip_verification(user, db):
        if callback.message:
            text, markup = build_ip_verify_view()
            await callback.message.answer(text, reply_markup=markup, disable_web_page_preview=True)
        return

    channels = await db.get_active_force_channels()
    unjoined = await get_unjoined_channels(bot, tg_user.id, channels)
    if unjoined:
        if callback.message:
            text, markup = build_force_join_view(unjoined)
            await callback.message.answer(text, reply_markup=markup, disable_web_page_preview=True)
        return

    if not user.get("force_join_passed"):
        await db.set_force_join_passed(tg_user.id, True)
        user["force_join_passed"] = True

    await db.try_credit_referral(tg_user.id, bot)
    await evaluate_adv_referral_qualification(db, tg_user.id, bot)

    user = await db.get_user(tg_user.id) or user
    ref_stats = await db.get_referral_stats(tg_user.id)
    max_warnings = int(await db.get_setting("max_warnings_ban", "3"))
    text, markup = await build_dashboard_view_with_channels(
        user=user,
        ref_stats=ref_stats,
        max_warnings=max_warnings,
        is_admin=tg_user.id in config.admin_ids,
        db=db,
        bot=bot,
    )
    if callback.message:
        await callback.message.answer(text, reply_markup=markup, disable_web_page_preview=True)


