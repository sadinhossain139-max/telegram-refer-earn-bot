import logging
from datetime import datetime, timezone
from decimal import Decimal
from html import escape
from typing import Any, Optional

from aiogram import Bot
from aiogram.enums import ChatMemberStatus
from aiogram.types import InlineKeyboardMarkup

from db import Database
from emojis import btn, e

logger = logging.getLogger(__name__)

ADMIN_STATUSES = {ChatMemberStatus.ADMINISTRATOR, ChatMemberStatus.CREATOR}
_channel_url_cache: dict[str, str] = {}


def parse_chat_id(raw: str) -> int | str:
    s = raw.strip()
    if s.lstrip("-").isdigit():
        return int(s)
    return s


def normalize_channel_input(raw: str) -> str:
    """Normalize '@username', 'https://t.me/username', or '-100...' into a clean chat identifier."""
    s = raw.strip()
    if s.startswith("https://t.me/") or s.startswith("http://t.me/"):
        slug = s.split("t.me/", 1)[1].strip("/").split("/")[0]
        if slug and not slug.startswith("+"):
            return f"@{slug}"
    if s.lstrip("-").isdigit():
        return s
    if s and not s.startswith("@"):
        return f"@{s}"
    return s


async def verify_channel_post_permission(
    bot: Bot, raw_channel: str
) -> tuple[bool, Optional[str], Optional[str]]:
    """
    Verify the bot is an admin in the target channel with permission to post messages.
    Returns (is_ok, normalized_chat_id, chat_title).
    """
    normalized = normalize_channel_input(raw_channel)
    chat_id = parse_chat_id(normalized)
    try:
        chat = await bot.get_chat(chat_id=chat_id)
        me = await bot.get_me()
        member = await bot.get_chat_member(chat_id=chat.id, user_id=me.id)
        if member.status not in ADMIN_STATUSES:
            return False, None, None
        if member.status == ChatMemberStatus.ADMINISTRATOR:
            can_post = getattr(member, "can_post_messages", True)
            if chat.type == "channel" and not can_post:
                return False, None, None
        stored_id = f"@{chat.username}" if chat.username else str(chat.id)
        if chat.username:
            _channel_url_cache[stored_id] = f"https://t.me/{chat.username}"
        elif chat.invite_link:
            _channel_url_cache[stored_id] = chat.invite_link
        return True, stored_id, chat.title or stored_id
    except Exception as exc:
        logger.warning("Channel post permission check failed for '%s': %s", raw_channel, exc)
        return False, None, None


async def resolve_channel_url(bot: Bot, raw_channel: str) -> Optional[str]:
    """Resolve a public @username or numeric -100... channel ID into a clickable Telegram URL."""
    cleaned = (raw_channel or "").strip()
    if not cleaned:
        return None
    if cleaned.startswith("@"):
        return f"https://t.me/{cleaned[1:]}"
    if cleaned in _channel_url_cache:
        return _channel_url_cache[cleaned]
    try:
        chat = await bot.get_chat(chat_id=parse_chat_id(cleaned))
        url = f"https://t.me/{chat.username}" if chat.username else chat.invite_link
        if url:
            _channel_url_cache[cleaned] = url
        return url
    except Exception:
        return None


def mask_user_id(user_id: int) -> str:
    s = str(user_id)
    if len(s) <= 4:
        return f"{s[:1]}***{s[-1:]}"
    return f"{s[:4]}***{s[-2:]}"


def mask_display_name(full_name: Optional[str], username: Optional[str]) -> str:
    if username:
        u = username.lstrip("@")
        if len(u) <= 3:
            return f"@{u[:1]}***"
        return f"@{u[:2]}***{u[-1:]}"
    name = (full_name or "User").strip()
    if len(name) <= 2:
        return f"{name[:1]}***"
    return f"{name[:2]}***"


def mask_wallet(wallet: str) -> str:
    if len(wallet) <= 12:
        return wallet
    return f"{wallet[:6]}...{wallet[-4:]}"


# ------------------------------------------------------------------
# Task Channel Notifications
# ------------------------------------------------------------------
def _build_task_channel_post(
    task: dict[str, Any], bot_username: str, closed: bool = False
) -> tuple[str, InlineKeyboardMarkup]:
    title = escape(task["title"])
    reward = Decimal(task["reward"])
    stay_hours = int(task["stay_hours"])
    max_users = int(task.get("max_users", 0))
    slots = "Unlimited" if max_users == 0 else str(max_users)
    platform = (task.get("platform") or "telegram").lower()
    task_type = (task.get("task_type") or "tg_join").lower()
    min_followers = int(task.get("min_followers") or 0)
    min_age_days = int(task.get("min_account_age_days") or 0)
    min_likes = int(task.get("min_likes") or 0)
    min_videos = int(task.get("min_videos") or 0)

    stay_label = "Instant Safe" if stay_hours <= 0 else f"{stay_hours} Hours"

    if platform == "twitter":
        action_labels = {
            "x_follow": "Follow Account",
            "x_retweet": "Retweet Post",
            "x_reply": "Reply to Post",
            "x_quote": "Quote Post",
        }
        action_label = action_labels.get(task_type, "X Action")
        req_parts = []
        if min_followers > 0:
            req_parts.append(f"{min_followers}+ Followers")
        if min_age_days > 0:
            req_parts.append(f"{min_age_days}d+ Age")
        req_line = (
            f"\n{e('shield')} <b>Requirements:</b> <b>{', '.join(req_parts)}</b>"
            if req_parts
            else ""
        )
        details_block = (
            f"{e('link')} <b>Platform:</b> <b>X (Twitter)</b>\n"
            f"{e('tasks')} <b>Action:</b> <b>{action_label}</b>\n"
            f"{e('channel')} <b>Task:</b> {title}\n"
            f"{e('usdt')} <b>Reward:</b> <code>+${reward:.4f} USDT</code>"
            f"{req_line}\n"
            f"{e('clock')} <b>Stay / Hold:</b> <b>{stay_label}</b>\n"
            f"{e('users')} <b>Slots:</b> <b>{slots}</b>"
        )
    elif platform == "tiktok":
        tt_action_labels = {
            "tt_follow": "Follow Account",
            "tt_comment": "Comment on Video",
            "tt_like": "Like Video",
        }
        action_label = tt_action_labels.get(task_type, "TikTok Action")
        req_parts = []
        if min_followers > 0:
            req_parts.append(f"{min_followers}+ Followers")
        if min_likes > 0:
            req_parts.append(f"{min_likes}+ Likes")
        if min_videos > 0:
            req_parts.append(f"{min_videos}+ Videos")
        req_line = (
            f"\n{e('shield')} <b>Requirements:</b> <b>{', '.join(req_parts)}</b>"
            if req_parts
            else ""
        )
        details_block = (
            f"{e('link')} <b>Platform:</b> <b>TikTok</b>\n"
            f"{e('tasks')} <b>Action:</b> <b>{action_label}</b>\n"
            f"{e('channel')} <b>Task:</b> {title}\n"
            f"{e('usdt')} <b>Reward:</b> <code>+${reward:.4f} USDT</code>"
            f"{req_line}\n"
            f"{e('clock')} <b>Stay / Hold:</b> <b>{stay_label}</b>\n"
            f"{e('users')} <b>Slots:</b> <b>{slots}</b>"
        )
    else:
        details_block = (
            f"{e('channel')} <b>Task:</b> {title}\n"
            f"{e('usdt')} <b>Reward:</b> <code>+${reward:.4f} USDT</code>\n"
            f"{e('clock')} <b>Stay Time:</b> <b>{stay_label}</b>\n"
            f"{e('users')} <b>Slots:</b> <b>{slots}</b>"
        )

    if closed:
        text = (
            f"{e('lock')} <b>TASK COMPLETED / CLOSED</b>\n\n"
            f"<blockquote>"
            f"{details_block}\n"
            f"{e('lock')} <b>Status:</b> <b>CLOSED</b>"
            f"</blockquote>\n\n"
            f"All slots for this campaign have been filled or closed. Check the bot for new tasks!"
        )
        markup = InlineKeyboardMarkup(
            inline_keyboard=[
                [
                    btn(
                        "Check New Tasks",
                        url=f"https://t.me/{bot_username}",
                        style="primary",
                        emoji_key="tasks",
                    )
                ]
            ]
        )
        return text, markup

    text = (
        f"{e('fire')} <b>NEW TASK AVAILABLE</b> {e('sparkles')}\n\n"
        f"<blockquote>"
        f"{details_block}\n"
        f"{e('live')} <b>Status:</b> <b>ACTIVE</b>"
        f"</blockquote>\n\n"
        f"Tap below to complete this task and earn instant USDT!"
    )
    markup = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                btn(
                    "Complete Task Now",
                    url=f"https://t.me/{bot_username}?start=task_{task['id']}",
                    style="success",
                    emoji_key="rocket",
                )
            ],
            [
                btn(
                    "Open Bot",
                    url=f"https://t.me/{bot_username}",
                    style="primary",
                    emoji_key="home",
                )
            ],
        ]
    )
    return text, markup


async def post_new_task_to_channel(
    bot: Bot, db: Database, task: dict[str, Any]
) -> Optional[int]:
    settings = await db.get_all_settings()
    if settings.get("task_channel_enabled", "true").lower() != "true":
        return None
    channel = settings.get("task_channel", "").strip()
    if not channel:
        return None

    try:
        me = await bot.get_me()
        text, markup = _build_task_channel_post(task, me.username or "", closed=False)
        msg = await bot.send_message(
            chat_id=parse_chat_id(channel),
            text=text,
            reply_markup=markup,
            disable_web_page_preview=True,
        )
        await db.set_task_channel_message_id(int(task["id"]), msg.message_id)
        return msg.message_id
    except Exception as exc:
        logger.warning("Failed to post task #%s to task_channel '%s': %s", task.get("id"), channel, exc)
        return None


async def close_task_channel_post(
    bot: Bot, db: Database, task: dict[str, Any]
) -> None:
    msg_id = task.get("channel_message_id")
    if not msg_id:
        return
    channel = (await db.get_setting("task_channel", "")).strip()
    if not channel:
        return

    try:
        me = await bot.get_me()
        text, markup = _build_task_channel_post(task, me.username or "", closed=True)
        await bot.edit_message_text(
            chat_id=parse_chat_id(channel),
            message_id=int(msg_id),
            text=text,
            reply_markup=markup,
            disable_web_page_preview=True,
        )
    except Exception as exc:
        logger.debug("Could not update closed task channel post #%s: %s", msg_id, exc)


async def send_test_task_post(bot: Bot, db: Database) -> tuple[bool, str]:
    channel = (await db.get_setting("task_channel", "")).strip()
    if not channel:
        return False, "Task Channel is not configured yet."
    try:
        me = await bot.get_me()
        sample_task = {
            "id": 0,
            "title": "Sample Crypto Channel (Test Preview)",
            "reward": Decimal("0.0500"),
            "stay_hours": 24,
            "max_users": 100,
        }
        text, markup = _build_task_channel_post(sample_task, me.username or "", closed=False)
        await bot.send_message(
            chat_id=parse_chat_id(channel),
            text=text,
            reply_markup=markup,
            disable_web_page_preview=True,
        )
        return True, f"Test task post sent to {channel}!"
    except Exception as exc:
        return False, f"Failed to post to {channel}: {exc}"


# ------------------------------------------------------------------
# Live Payout Channel Notifications
# ------------------------------------------------------------------
def _build_payout_proof_post(
    user_id: int,
    full_name: Optional[str],
    username: Optional[str],
    amount: Decimal,
    wallet: str,
    tx_hash: Optional[str],
    bot_username: str,
    payment_method: str = "bep20",
) -> tuple[str, InlineKeyboardMarkup]:
    masked_name = escape(mask_display_name(full_name, username))
    masked_uid = mask_user_id(user_id)
    method = (payment_method or "bep20").strip().lower()
    is_uid = method == "binance_uid"
    is_xrocket = method == "xrocket"
    if is_xrocket:
        short_dest = escape(mask_user_id(int(wallet)) if wallet.isdigit() else mask_user_id(user_id))
        method_label = "xRocket Wallet (Instant)"
        dest_label = "Telegram ID"
    elif is_uid:
        short_dest = escape(mask_user_id(int(wallet)) if wallet.isdigit() else mask_wallet(wallet))
        method_label = "Binance UID"
        dest_label = "Binance UID"
    else:
        short_dest = escape(mask_wallet(wallet))
        method_label = "USDT (BEP-20)"
        dest_label = "Wallet"
    utc_now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")

    text = (
        f"{e('trophy')} <b>LIVE PAYOUT SENT</b> {e('success')}\n\n"
        f"<blockquote>"
        f"{e('user')} <b>User:</b> {masked_name} (<code>{masked_uid}</code>)\n"
        f"{e('money_bag')} <b>Net Paid:</b> <code>${amount:.4f} USDT</code>\n"
        f"{e('bsc')} <b>Method:</b> <b>{method_label}</b>\n"
        f"{e('withdraw')} <b>{dest_label}:</b> <code>{short_dest}</code>\n"
        f"{e('verified')} <b>Status:</b> <b>Paid Successfully</b>\n"
        f"{e('clock')} <b>Time:</b> <code>{utc_now}</code>"
        f"</blockquote>"
    )

    rows = []
    if not is_uid and not is_xrocket and tx_hash:
        rows.append(
            [
                btn(
                    "View on BscScan",
                    url=f"https://bscscan.com/tx/{tx_hash.strip()}",
                    style="primary",
                    emoji_key="bsc",
                )
            ]
        )
    rows.append(
        [
            btn(
                "Start Earning USDT",
                url=f"https://t.me/{bot_username}",
                style="success",
                emoji_key="rocket",
            )
        ]
    )
    return text, InlineKeyboardMarkup(inline_keyboard=rows)


async def post_payout_proof(
    bot: Bot,
    db: Database,
    user_id: int,
    amount: Decimal,
    wallet: str,
    tx_hash: Optional[str] = None,
    user_row: Optional[dict[str, Any]] = None,
    payment_method: str = "bep20",
) -> bool:
    settings = await db.get_all_settings()
    if settings.get("payout_channel_enabled", "true").lower() != "true":
        return False
    channel = settings.get("payout_channel_id", "").strip()
    if not channel:
        return False

    try:
        user = user_row or await db.get_user(user_id) or {}
        me = await bot.get_me()
        text, markup = _build_payout_proof_post(
            user_id=user_id,
            full_name=user.get("full_name"),
            username=user.get("username"),
            amount=amount,
            wallet=wallet,
            tx_hash=tx_hash,
            bot_username=me.username or "",
            payment_method=payment_method,
        )
        await bot.send_message(
            chat_id=parse_chat_id(channel),
            text=text,
            reply_markup=markup,
            disable_web_page_preview=True,
        )
        return True
    except Exception as exc:
        logger.warning("Failed to post payout proof to '%s': %s", channel, exc)
        return False


async def send_test_payout_post(bot: Bot, db: Database) -> tuple[bool, str]:
    channel = (await db.get_setting("payout_channel_id", "")).strip()
    if not channel:
        return False, "Payout Channel is not configured yet."
    try:
        me = await bot.get_me()
        text, markup = _build_payout_proof_post(
            user_id=582199494,
            full_name="Alex Crypto",
            username="alex_earner",
            amount=Decimal("2.5000"),
            wallet="0xAb1234567890abcdef1234567890abcdef129fE4",
            tx_hash="0x0000000000000000000000000000000000000000000000000000000000000000",
            bot_username=me.username or "",
        )
        await bot.send_message(
            chat_id=parse_chat_id(channel),
            text=text,
            reply_markup=markup,
            disable_web_page_preview=True,
        )
        return True, f"Test payout post sent to {channel}!"
    except Exception as exc:
        return False, f"Failed to post to {channel}: {exc}"
