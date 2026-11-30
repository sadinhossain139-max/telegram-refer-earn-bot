import asyncio
import logging
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from html import escape
from typing import Any, Optional

from aiogram import Bot, F, Router
from aiogram.enums import ChatMemberStatus
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError, TelegramRetryAfter
from aiogram.filters import BaseFilter, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, InlineKeyboardMarkup, Message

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
from realtime import publish_global_event, publish_user_event
from x_service import (
    X_TASK_TYPE_LABELS,
    XServiceError,
    extract_tweet_id,
    extract_x_handle,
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
    edit_setting = State()
    edit_channel = State()
    user_lookup = State()
    user_balance_delta = State()
    broadcast_content = State()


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
    text = (
        f"{e('admin')} <b>Admin Control Center</b>\n\n"
        f"<blockquote>"
        f"{e('users')} <b>Total Users:</b> <b>{stats.get('total_users', 0)}</b>\n"
        f"{e('shield')} <b>Verified Users:</b> <b>{stats.get('verified_users', 0)}</b>\n"
        f"{e('banned')} <b>Dup-IP Refs Blocked:</b> <b>{stats.get('duplicate_ip_referrals_blocked', 0)}</b>\n"
        f"{e('clock')} <b>Active Monitored Tasks:</b> <b>{stats.get('active_monitored_tasks', 0)}</b>\n"
        f"{e('withdraw')} <b>Pending Withdrawals:</b> <b>{pending_count}</b> "
        f"(<code>${Decimal(stats.get('pending_wd_usdt', 0)):.4f} USDT</code>)\n"
        f"{e('usdt')} <b>Total Paid USDT:</b> <code>${Decimal(stats.get('total_paid_usdt', 0)):.4f}</code>\n"
        f"{e('warning')} <b>Penalized Leaves:</b> <b>{stats.get('penalized_leaves', 0)}</b>"
        f"</blockquote>\n\n"
        f"Select a module below:"
    )
    markup = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                btn(
                    f"Pending Withdrawals ({pending_count})",
                    callback_data="admin:wd:page:0",
                    style="success",
                    emoji_key="withdraw",
                ),
            ],
            [
                btn("Force-Join Channels", callback_data="admin:fc", style="primary", emoji_key="channel"),
                btn("Task Manager", callback_data="admin:tasks", style="primary", emoji_key="tasks"),
            ],
            [
                btn("Settings & Channels", callback_data="admin:settings", style="primary", emoji_key="settings"),
                btn("User Manager", callback_data="admin:users", style="primary", emoji_key="users"),
            ],
            [
                btn("Broadcast", callback_data="admin:broadcast", style="primary", emoji_key="megaphone"),
                btn("Refresh Stats", callback_data="menu:admin", style="primary", emoji_key="refresh"),
            ],
            [btn("Back to User Menu", callback_data="menu:dashboard", style="danger", emoji_key="back")],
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
# Withdrawal Approval & Rejection
# ------------------------------------------------------------------
async def _finalize_withdrawal_approval(
    bot: Bot, db: Database, wd_id: int, tx_hash: Optional[str]
) -> Optional[dict[str, Any]]:
    wd = await db.approve_withdrawal_atomic(wd_id=wd_id, tx_hash=tx_hash)
    if not wd:
        return None

    amount = Decimal(wd["amount"])
    wallet = escape(wd["wallet_bep20"])
    tx_clean = tx_hash.strip() if tx_hash else None
    tx_url = f"https://bscscan.com/tx/{tx_clean}" if tx_clean else None

    # Notify user
    user_lines = [
        f"{e('success')} <b>Withdrawal Approved!</b>\n",
        f"<blockquote>"
        f"{e('usdt')} <b>Amount:</b> <code>${amount:.4f} USDT (BEP-20)</code>\n"
        f"{e('withdraw')} <b>Wallet:</b> <code>{wallet}</code>"
        + (f"\n{e('tx_hash')} <b>TxHash:</b> <code>{escape(tx_clean)}</code>" if tx_clean else "")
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

    # Post rich Live Payout Proof to Payout Channel (Phase 5)
    user_row = await db.get_user(wd["user_id"])
    await post_payout_proof(
        bot=bot,
        db=db,
        user_id=wd["user_id"],
        amount=amount,
        wallet=wd["wallet_bep20"],
        tx_hash=tx_clean,
        user_row=user_row,
    )

    # Publish real-time updates for Mini App clients (best-effort)
    try:
        current_bal = float(Decimal(user_row["balance"])) if user_row else None
        await publish_user_event(
            wd["user_id"],
            "withdrawal_updated",
            {
                "id": wd["id"],
                "status": "approved",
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
                "amount": float(amount),
                "tx_hash": tx_clean,
                "created_at": created_iso,
            },
        )
    except Exception as exc:
        logger.debug("Could not publish approved withdrawal realtime events: %s", exc)

    return wd


@admin_router.callback_query(F.data.startswith("wd_approve:"))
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

    await state.set_state(AdminStates.wd_tx_hash)
    await state.update_data(wd_id=wd_id)
    text = (
        f"{e('tx_hash')} <b>Approve Withdrawal #{wd_id}</b>\n\n"
        f"<blockquote>"
        f"{e('usdt')} <b>Amount:</b> <code>${Decimal(wd['amount']):.4f} USDT</code>\n"
        f"{e('withdraw')} <b>Wallet:</b> <code>{escape(wd['wallet_bep20'])}</code>"
        f"</blockquote>\n\n"
        "Paste the <b>BscScan TxHash</b> below, or approve without a TxHash:"
    )
    markup = InlineKeyboardMarkup(
        inline_keyboard=[
            [btn("Approve Without TxHash", callback_data=f"wd_approve_notx:{wd_id}", style="success", emoji_key="success")],
            [btn("Cancel", callback_data="admin:wd:page:0", style="danger", emoji_key="back")],
        ]
    )
    await _safe_edit(callback.message, text, markup)
    await callback.answer()


@admin_router.callback_query(F.data.startswith("wd_approve_notx:"))
async def cb_wd_approve_notx(
    callback: CallbackQuery, db: Database, bot: Bot, state: FSMContext
) -> None:
    await state.clear()
    if not callback.message:
        return
    wd_id = int(callback.data.split(":")[-1])
    wd = await _finalize_withdrawal_approval(bot, db, wd_id, tx_hash=None)
    if not wd:
        await callback.answer("Withdrawal already processed.", show_alert=True)
        return

    text = (
        f"{e('success')} <b>Withdrawal #{wd_id} Approved</b> (No TxHash)\n\n"
        f"<blockquote>Amount: <code>${Decimal(wd['amount']):.4f} USDT</code>\n"
        f"User <code>{wd['user_id']}</code> has been notified.</blockquote>"
    )
    markup = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                btn("Pending Queue", callback_data="admin:wd:page:0", style="primary", emoji_key="withdraw"),
                btn("Admin Panel", callback_data="menu:admin", style="danger", emoji_key="back"),
            ]
        ]
    )
    await _safe_edit(callback.message, text, markup)
    await callback.answer("Withdrawal approved!")


@admin_router.message(AdminStates.wd_tx_hash)
async def msg_wd_tx_hash(
    message: Message, db: Database, bot: Bot, state: FSMContext
) -> None:
    data = await state.get_data()
    wd_id = data.get("wd_id")
    tx_hash = (message.text or "").strip()
    if not tx_hash:
        await message.answer("Please paste a valid TxHash.", reply_markup=_cancel_kb("admin:wd:page:0"))
        return

    await state.clear()
    wd = await _finalize_withdrawal_approval(bot, db, int(wd_id), tx_hash=tx_hash)
    if not wd:
        await message.answer("Withdrawal was already processed.", reply_markup=_cancel_kb("admin:wd:page:0"))
        return

    markup = InlineKeyboardMarkup(
        inline_keyboard=[
            [btn("View on BscScan", url=f"https://bscscan.com/tx/{tx_hash}", style="primary", emoji_key="bsc")],
            [
                btn("Pending Queue", callback_data="admin:wd:page:0", style="primary", emoji_key="withdraw"),
                btn("Admin Panel", callback_data="menu:admin", style="danger", emoji_key="back"),
            ],
        ]
    )
    await message.answer(
        f"{e('success')} <b>Withdrawal #{wd_id} Approved!</b>\n\n"
        f"<blockquote>Amount: <code>${Decimal(wd['amount']):.4f} USDT</code>\n"
        f"TxHash: <code>{escape(tx_hash)}</code></blockquote>",
        reply_markup=markup,
        disable_web_page_preview=True,
    )


@admin_router.callback_query(F.data.startswith("wd_reject:"))
async def cb_wd_reject(
    callback: CallbackQuery, db: Database, bot: Bot, state: FSMContext
) -> None:
    await state.clear()
    if not callback.message:
        return
    raw_id = callback.data.split(":")[-1]
    if not raw_id.isdigit():
        await callback.answer("Invalid withdrawal ID.", show_alert=True)
        return

    wd_id = int(raw_id)
    wd = await db.reject_withdrawal_atomic(wd_id)
    if not wd:
        await callback.answer("This withdrawal has already been processed.", show_alert=True)
        return

    amount = Decimal(wd["amount"])
    new_balance = Decimal(wd["new_balance"])
    try:
        await bot.send_message(
            chat_id=wd["user_id"],
            text=(
                f"{e('error')} <b>Withdrawal #{wd_id} Rejected</b>\n\n"
                f"<blockquote>Your withdrawal request of <code>${amount:.4f} USDT</code> was rejected "
                f"and refunded to your balance.\n"
                f"{e('wallet')} <b>Current Balance:</b> <code>${new_balance:.4f} USDT</code></blockquote>"
            ),
        )
    except Exception as exc:
        logger.debug("Could not notify user %s about rejected withdrawal: %s", wd["user_id"], exc)

    try:
        await publish_user_event(
            wd["user_id"],
            "withdrawal_updated",
            {
                "id": wd["id"],
                "status": "rejected",
                "tx_hash": None,
                "balance": float(new_balance),
            },
        )
    except Exception as exc:
        logger.debug("Could not publish rejected withdrawal realtime event: %s", exc)

    text = (
        f"{e('error')} <b>Withdrawal #{wd_id} Rejected &amp; Refunded</b>\n\n"
        f"<blockquote>Refunded <code>${amount:.4f} USDT</code> to user <code>{wd['user_id']}</code>.</blockquote>"
    )
    markup = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                btn("Pending Queue", callback_data="admin:wd:page:0", style="primary", emoji_key="withdraw"),
                btn("Admin Panel", callback_data="menu:admin", style="danger", emoji_key="back"),
            ]
        ]
    )
    await _safe_edit(callback.message, text, markup)
    await callback.answer("Rejected and refunded.")


# ------------------------------------------------------------------
# Pending Withdrawals Queue (Paginated)
# ------------------------------------------------------------------
@admin_router.callback_query(F.data.startswith("admin:wd:page:"))
async def cb_admin_wd_queue(
    callback: CallbackQuery, db: Database, state: FSMContext
) -> None:
    await state.clear()
    if not callback.message:
        return

    pending = await db.get_pending_withdrawals()
    if not pending:
        text = (
            f"{e('withdraw')} <b>Pending Withdrawals</b>\n\n"
            f"<blockquote>{e('verified')} No pending withdrawal requests right now.</blockquote>"
        )
        markup = InlineKeyboardMarkup(
            inline_keyboard=[
                [
                    btn("Refresh", callback_data="admin:wd:page:0", style="primary", emoji_key="refresh"),
                    btn("Back to Admin", callback_data="menu:admin", style="danger", emoji_key="back"),
                ]
            ]
        )
        await _safe_edit(callback.message, text, markup)
        await callback.answer()
        return

    raw_page = callback.data.split(":")[-1]
    idx = (int(raw_page) if raw_page.isdigit() else 0) % len(pending)
    wd = pending[idx]
    uname = f"@{wd['username']}" if wd.get("username") else "N/A"

    text = (
        f"{e('withdraw')} <b>Pending Withdrawal #{wd['id']}</b>\n\n"
        f"<blockquote>"
        f"{e('user')} <b>User:</b> {escape(wd.get('full_name') or 'User')} ({escape(uname)})\n"
        f"<b>User ID:</b> <code>{wd['user_id']}</code>\n"
        f"<b>Balance:</b> <code>${Decimal(wd['balance']):.4f}</code> | "
        f"<b>Earned:</b> <code>${Decimal(wd['total_earned']):.4f}</code>\n"
        f"{e('warning')} <b>Warnings:</b> <b>{wd['warnings_count']}</b>\n"
        f"{e('money_bag')} <b>Amount:</b> <code>${Decimal(wd['amount']):.4f} USDT</code>\n"
        f"<b>BEP-20 Address:</b>\n<code>{escape(wd['wallet_bep20'])}</code>"
        f"</blockquote>"
    )

    rows = [
        [btn("Copy BEP-20 Address", copy_text=wd["wallet_bep20"], style="primary", emoji_key="copy")],
        [
            btn("Approve & Send TxHash", callback_data=f"wd_approve:{wd['id']}", style="success", emoji_key="success"),
            btn("Reject & Refund", callback_data=f"wd_reject:{wd['id']}", style="danger", emoji_key="error"),
        ],
    ]
    if len(pending) > 1:
        rows.append(
            [
                btn("Prev", callback_data=f"admin:wd:page:{(idx - 1) % len(pending)}", style="primary", emoji_key="prev"),
                btn(f"Page {idx + 1}/{len(pending)}", callback_data="noop", style="primary"),
                btn("Next", callback_data=f"admin:wd:page:{(idx + 1) % len(pending)}", style="primary", emoji_key="next"),
            ]
        )
    rows.append([btn("Back to Admin", callback_data="menu:admin", style="danger", emoji_key="back")])

    await _safe_edit(callback.message, text, InlineKeyboardMarkup(inline_keyboard=rows))
    await callback.answer()


# ------------------------------------------------------------------
# Force-Join Channels Manager
# ------------------------------------------------------------------
async def _render_fc_list(message: Message, db: Database) -> None:
    channels = await db.get_all_force_channels()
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
        f"<blockquote>{body}</blockquote>"
    )
    rows.append([btn("Add Force-Join Channel", callback_data="admin:fc:add", style="success", emoji_key="rocket")])
    rows.append([btn("Back to Admin", callback_data="menu:admin", style="danger", emoji_key="back")])
    await _safe_edit(message, text, InlineKeyboardMarkup(inline_keyboard=rows))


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


@admin_router.callback_query(F.data.startswith("admin:task:view:"))
async def cb_admin_task_view(callback: CallbackQuery, db: Database) -> None:
    if not callback.message:
        return
    task_id = int(callback.data.split(":")[-1])
    t = await db.get_task_by_id(task_id)
    if not t:
        await callback.answer("Task not found.", show_alert=True)
        await _render_tasks_admin(callback.message, db)
        return

    cap = "Unlimited" if t["max_users"] == 0 else str(t["max_users"])
    text = (
        f"{e('tasks')} <b>Task #{t['id']}</b>\n\n"
        f"<blockquote>"
        f"<b>Title:</b> {escape(t['title'])}\n"
        f"<b>Chat ID:</b> <code>{escape(t['chat_id'])}</code>\n"
        f"<b>Invite Link:</b> {escape(t['invite_link'])}\n"
        f"{e('usdt')} <b>Reward:</b> <code>${Decimal(t['reward']):.4f} USDT</code>\n"
        f"{e('clock')} <b>Stay Duration:</b> <b>{t['stay_hours']} Hours</b>\n"
        f"{e('users')} <b>Participants:</b> <b>{t['current_users']} / {cap}</b>\n"
        f"<b>Status:</b> <b>{'Active' if t['is_active'] else 'Inactive'}</b>"
        f"</blockquote>"
    )
    markup = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                btn(
                    "Disable" if t["is_active"] else "Enable",
                    callback_data=f"admin:task:toggle:{task_id}",
                    style="primary" if t["is_active"] else "success",
                    emoji_key="settings",
                ),
                btn("Delete", callback_data=f"admin:task:del:{task_id}", style="danger", emoji_key="error"),
            ],
            [btn("Back to Tasks", callback_data="admin:tasks", style="danger", emoji_key="back")],
        ]
    )
    await _safe_edit(callback.message, text, markup)
    await callback.answer()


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
            "<blockquote>Choose whether to create a <b>Telegram Channel Task</b> "
            "or an <b>X (Twitter) Task</b>:</blockquote>",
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

    data = await state.get_data()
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
        max_users=int(raw),
        platform="twitter",
        task_type=task_type,
        target_x_handle=target_handle,
        target_tweet_id=target_tweet_id,
        min_followers=int(data.get("x_min_followers", 0)),
        min_account_age_days=int(data.get("x_min_age", 0)),
    )
    await state.clear()

    posted_msg_id = await post_new_task_to_channel(bot, db, task)
    try:
        await publish_global_event(
            "task_updated",
            {
                "action": "created",
                "task_id": task["id"],
                "platform": "twitter",
                "task_type": task_type,
                "title": task["title"],
                "reward": float(Decimal(task["reward"])),
                "stay_hours": int(task["stay_hours"]),
                "max_users": int(task["max_users"]),
                "is_active": bool(task["is_active"]),
            },
        )
    except Exception as exc:
        logger.debug("Could not publish X task_updated create event: %s", exc)

    ch_note = f"\n{e('bell')} <b>Task Channel:</b> Live alert posted!" if posted_msg_id else ""
    cap = "Unlimited" if task["max_users"] == 0 else str(task["max_users"])
    stay_label = "Instant Safe" if int(task["stay_hours"]) <= 0 else f"{task['stay_hours']}h"

    await message.answer(
        f"{e('success')} <b>X Task #{task['id']} Created!</b>\n\n"
        f"<blockquote>"
        f"{e('link')} <b>Platform:</b> <b>X (Twitter) — {X_TASK_TYPE_LABELS.get(task_type, task_type)}</b>\n"
        f"<b>Title:</b> {escape(task['title'])}\n"
        f"{e('usdt')} <b>Reward:</b> <code>${Decimal(task['reward']):.4f} USDT</code>\n"
        f"{e('shield')} <b>Min Followers:</b> <b>{task['min_followers']}</b> | <b>Min Age:</b> <b>{task['min_account_age_days']}d</b>\n"
        f"{e('clock')} <b>Hold:</b> <b>{stay_label}</b> | <b>Cap:</b> <b>{cap}</b>"
        f"{ch_note}"
        f"</blockquote>",
        reply_markup=InlineKeyboardMarkup(
            inline_keyboard=[
                [
                    btn("Manage Tasks", callback_data="admin:tasks", style="primary", emoji_key="tasks"),
                    btn("Admin Panel", callback_data="menu:admin", style="danger", emoji_key="back"),
                ]
            ]
        ),
    )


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

    data = await state.get_data()
    task = await db.add_task(
        chat_id=data["task_chat_id"],
        title=data["task_title"],
        invite_link=data["task_invite_link"],
        reward=Decimal(data["task_reward"]),
        stay_hours=int(data["task_stay_hours"]),
        max_users=int(raw),
    )
    await state.clear()

    # Auto-post New Task Live alert to Task Channel if configured & enabled
    posted_msg_id = await post_new_task_to_channel(bot, db, task)
    try:
        await publish_global_event(
            "task_updated",
            {
                "action": "created",
                "task_id": task["id"],
                "title": task["title"],
                "reward": float(Decimal(task["reward"])),
                "stay_hours": int(task["stay_hours"]),
                "max_users": int(task["max_users"]),
                "is_active": bool(task["is_active"]),
            },
        )
    except Exception as exc:
        logger.debug("Could not publish task_updated create event: %s", exc)
    ch_note = (
        f"\n{e('bell')} <b>Task Channel:</b> Live alert posted!"
        if posted_msg_id
        else ""
    )

    cap = "Unlimited" if task["max_users"] == 0 else str(task["max_users"])
    await message.answer(
        f"{e('success')} <b>Task #{task['id']} Created!</b>\n\n"
        f"<blockquote>"
        f"<b>Title:</b> {escape(task['title'])}\n"
        f"{e('usdt')} <b>Reward:</b> <code>${Decimal(task['reward']):.4f} USDT</code>\n"
        f"{e('clock')} <b>Stay:</b> <b>{task['stay_hours']}h</b> | <b>Cap:</b> <b>{cap}</b>"
        f"{ch_note}"
        f"</blockquote>",
        reply_markup=InlineKeyboardMarkup(
            inline_keyboard=[
                [
                    btn("Task Manager", callback_data="admin:tasks", style="primary", emoji_key="tasks"),
                    btn("Admin Panel", callback_data="menu:admin", style="danger", emoji_key="back"),
                ]
            ]
        ),
    )


# ------------------------------------------------------------------
# Referral & Bot Settings + Channels & Notifications (Phase 5)
# ------------------------------------------------------------------
async def _render_settings(message: Message, db: Database) -> None:
    s = await db.get_all_settings()
    cond = s.get("ref_condition", "BOTH").upper()
    ip_on = s.get("ip_verify_enabled", "true").lower() == "true"
    x_on = s.get("x_tasks_enabled", "true").lower() == "true"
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


@admin_router.callback_query(F.data.startswith("admin:setcond:"))
async def cb_admin_set_cond(callback: CallbackQuery, db: Database) -> None:
    cond = callback.data.split(":")[-1]
    if cond not in {"JOIN_ONLY", "TASK_ONLY", "BOTH"}:
        await callback.answer("Invalid condition.", show_alert=True)
        return
    await db.set_setting("ref_condition", cond)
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

    text = (
        f"{e('users')} <b>User Management</b>\n\n"
        f"<blockquote>"
        f"{e('user')} <b>ID:</b> <code>{user['user_id']}</code>\n"
        f"<b>Name:</b> {escape(user.get('full_name') or 'User')} ({escape(uname)})\n"
        f"<b>Status:</b> <b>{status}</b>\n"
        f"{e('usdt')} <b>Balance:</b> <code>${Decimal(user['balance']):.4f} USDT</code>\n"
        f"{e('trophy')} <b>Total Earned:</b> <code>${Decimal(user['total_earned']):.4f} USDT</code>\n"
        f"{e('refer')} <b>Referrals:</b> {ref_stats['total_referrals']} (Credited: {ref_stats['credited_referrals']})\n"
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
# Broadcast (Text / Photo + Optional Inline URL Buttons)
# ------------------------------------------------------------------
@admin_router.callback_query(F.data == "admin:broadcast")
async def cb_admin_broadcast(callback: CallbackQuery, state: FSMContext) -> None:
    await state.set_state(AdminStates.broadcast_content)
    if callback.message:
        await _safe_edit(
            callback.message,
            f"{e('megaphone')} <b>Broadcast to All Active Users</b>\n\n"
            "<blockquote>Send the <b>text</b> or <b>photo (with caption)</b> you want to broadcast.\n"
            "HTML formatting is supported.\n\n"
            "Optional URL buttons (add lines at the end):\n"
            "<code>[Button Text | https://example.com]</code></blockquote>",
            _cancel_kb("menu:admin"),
        )
    await callback.answer()


def _extract_broadcast_buttons(raw_text: str) -> tuple[str, Optional[InlineKeyboardMarkup]]:
    lines = raw_text.splitlines()
    body_lines: list[str] = []
    btn_rows: list[list] = []

    for line in lines:
        stripped = line.strip()
        if stripped.startswith("[") and stripped.endswith("]") and "|" in stripped:
            inner = stripped[1:-1]
            label, url = inner.split("|", 1)
            label, url = label.strip(), url.strip()
            if label and (url.startswith("https://") or url.startswith("http://")):
                btn_rows.append([btn(label, url=url, style="primary", emoji_key="link")])
                continue
        body_lines.append(line)

    clean_text = "\n".join(body_lines).strip()
    markup = InlineKeyboardMarkup(inline_keyboard=btn_rows) if btn_rows else None
    return clean_text, markup


@admin_router.message(AdminStates.broadcast_content)
async def msg_admin_broadcast_preview(message: Message, state: FSMContext) -> None:
    photo_id = message.photo[-1].file_id if message.photo else None
    raw_text = (message.caption if photo_id else message.text) or ""
    if not photo_id and not raw_text.strip():
        await message.answer("Please send text or a photo.", reply_markup=_cancel_kb("menu:admin"))
        return

    clean_text, parsed_kb = _extract_broadcast_buttons(raw_text)
    await state.update_data(bc_photo_id=photo_id, bc_text=clean_text, bc_raw_text=raw_text)

    confirm_kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [btn("Confirm & Send Broadcast", callback_data="admin:bc:confirm", style="success", emoji_key="megaphone")],
            [btn("Cancel", callback_data="menu:admin", style="danger", emoji_key="back")],
        ]
    )
    if photo_id:
        await message.answer_photo(photo=photo_id, caption=clean_text or None, reply_markup=parsed_kb)
    else:
        await message.answer(clean_text, reply_markup=parsed_kb, disable_web_page_preview=True)

    await message.answer(
        f"{e('megaphone')} <b>Preview above.</b> Ready to send to all active users?",
        reply_markup=confirm_kb,
    )


@admin_router.callback_query(F.data == "admin:bc:confirm")
async def cb_admin_broadcast_send(
    callback: CallbackQuery, db: Database, bot: Bot, state: FSMContext
) -> None:
    data = await state.get_data()
    if not data.get("bc_raw_text") and not data.get("bc_photo_id"):
        await callback.answer("Nothing to broadcast.", show_alert=True)
        return

    photo_id = data.get("bc_photo_id")
    clean_text, parsed_kb = _extract_broadcast_buttons(data.get("bc_raw_text", ""))
    await state.clear()
    await callback.answer("Broadcast started!")

    user_ids = await db.get_all_active_user_ids()
    total = len(user_ids)
    sent = blocked = failed = 0

    status_msg = callback.message
    if status_msg:
        await _safe_edit(
            status_msg,
            f"{e('megaphone')} <b>Broadcasting...</b> 0 / {total}",
            InlineKeyboardMarkup(inline_keyboard=[]),
        )

    for idx, uid in enumerate(user_ids, start=1):
        try:
            if photo_id:
                await bot.send_photo(chat_id=uid, photo=photo_id, caption=clean_text or None, reply_markup=parsed_kb)
            else:
                await bot.send_message(chat_id=uid, text=clean_text, reply_markup=parsed_kb, disable_web_page_preview=True)
            sent += 1
        except TelegramRetryAfter as exc:
            await asyncio.sleep(exc.retry_after)
            try:
                if photo_id:
                    await bot.send_photo(chat_id=uid, photo=photo_id, caption=clean_text or None, reply_markup=parsed_kb)
                else:
                    await bot.send_message(chat_id=uid, text=clean_text, reply_markup=parsed_kb, disable_web_page_preview=True)
                sent += 1
            except Exception:
                failed += 1
        except TelegramForbiddenError:
            blocked += 1
        except Exception:
            failed += 1

        if idx % 25 == 0 and status_msg:
            await _safe_edit(
                status_msg,
                f"{e('megaphone')} <b>Broadcasting...</b> {idx} / {total}\n"
                f"<blockquote>{e('success')} Sent: <b>{sent}</b> | "
                f"{e('banned')} Blocked: <b>{blocked}</b> | "
                f"{e('error')} Failed: <b>{failed}</b></blockquote>",
                InlineKeyboardMarkup(inline_keyboard=[]),
            )
        await asyncio.sleep(0.05)

    summary = (
        f"{e('success')} <b>Broadcast Complete!</b>\n\n"
        f"<blockquote>"
        f"Total Targeted: <b>{total}</b>\n"
        f"{e('success')} Sent: <b>{sent}</b>\n"
        f"{e('banned')} Blocked: <b>{blocked}</b>\n"
        f"{e('error')} Failed: <b>{failed}</b>"
        f"</blockquote>"
    )
    done_kb = InlineKeyboardMarkup(
        inline_keyboard=[[btn("Back to Admin Panel", callback_data="menu:admin", style="danger", emoji_key="back")]]
    )
    if status_msg:
        await _safe_edit(status_msg, summary, done_kb)
