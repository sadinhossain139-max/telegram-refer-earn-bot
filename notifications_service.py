import asyncio
import logging
from decimal import Decimal
from html import escape
from typing import Any, Optional

from aiogram import Bot
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError, TelegramRetryAfter
from aiogram.types import InlineKeyboardMarkup, WebAppInfo

from config import config
from db import Database
from emojis import btn, e
from realtime import publish_user_event

logger = logging.getLogger(__name__)

AUDIENCE_FILTER_LABELS: dict[str, str] = {
    "all": "All Eligible Users",
    "active_7d": "Active Last 7 Days",
    "active_30d": "Active Last 30 Days",
    "x_verified": "Verified X Users",
    "tiktok_verified": "Verified TikTok Users",
}

PLATFORM_LABELS: dict[str, str] = {
    "telegram": "Telegram",
    "twitter": "X (Twitter)",
    "tiktok": "TikTok",
}


def _miniapp_url(suffix: str = "") -> Optional[str]:
    base = (config.webhook_url or "").rstrip("/")
    if not base.startswith("https://"):
        return None
    if suffix:
        return f"{base}/app{suffix}"
    return f"{base}/app"


def _format_friend_display(referee: Optional[dict[str, Any]], referee_id: int) -> str:
    if referee:
        username = (referee.get("username") or "").strip().lstrip("@")
        if username:
            return f"@{escape(username)}"
        full_name = (referee.get("full_name") or "").strip()
        if full_name:
            return escape(full_name)
    return f"Friend #{referee_id}"


async def _safe_send_dm(
    bot: Bot,
    chat_id: int,
    text: str,
    reply_markup: Optional[InlineKeyboardMarkup] = None,
) -> str:
    """
    Send a private HTML message safely.
    Returns one of: 'sent', 'blocked', 'failed'.
    """
    try:
        await bot.send_message(
            chat_id=int(chat_id),
            text=text,
            parse_mode="HTML",
            reply_markup=reply_markup,
            disable_web_page_preview=True,
        )
        return "sent"
    except TelegramRetryAfter as exc:
        wait_s = min(max(float(exc.retry_after), 0.5), 15.0)
        await asyncio.sleep(wait_s)
        try:
            await bot.send_message(
                chat_id=int(chat_id),
                text=text,
                parse_mode="HTML",
                reply_markup=reply_markup,
                disable_web_page_preview=True,
            )
            return "sent"
        except (TelegramForbiddenError, TelegramBadRequest):
            return "blocked"
        except Exception as retry_exc:
            logger.debug("Retry DM failed for %s: %s", chat_id, retry_exc)
            return "failed"
    except (TelegramForbiddenError, TelegramBadRequest):
        return "blocked"
    except Exception as exc:
        logger.debug("Unexpected DM error for %s: %s", chat_id, exc)
        return "failed"


# ------------------------------------------------------------------
# A. Real-Time Commission Received Alert (Bot DM + WebSocket)
# ------------------------------------------------------------------
async def send_commission_received_notification(
    bot: Optional[Bot],
    db: Database,
    referrer_id: int,
    referee: Optional[dict[str, Any]],
    referee_id: int,
    commission_pct: Decimal | float,
    task_reward: Decimal | float,
    commission_usdt: Decimal | float,
    new_balance: Decimal | float,
) -> bool:
    """
    Emit real-time WebSocket `commission_received` event AND send a private Telegram DM
    when `commission_notify_enabled == 'true'` and the referrer has `notify_commission == True`.
    """
    friend_display = _format_friend_display(referee, referee_id)
    pct_val = float(commission_pct)
    pct_str = f"{pct_val:g}"
    comm_val = float(commission_usdt)
    bal_val = float(new_balance)
    task_val = float(task_reward)

    # Always emit WebSocket event so open Mini App shows live celebratory toast
    try:
        await publish_user_event(
            int(referrer_id),
            "commission_received",
            {
                "amount": comm_val,
                "pct": pct_val,
                "friend": friend_display,
                "new_balance": bal_val,
            },
        )
    except Exception as exc:
        logger.debug("Failed to publish commission_received WS for %s: %s", referrer_id, exc)

    if bot is None:
        return False

    try:
        settings = await db.get_all_settings()
        if settings.get("commission_notify_enabled", "true").lower() != "true":
            return False

        referrer = await db.get_user(int(referrer_id))
        if not referrer or bool(referrer.get("is_banned")):
            return False
        if not bool(referrer.get("notify_commission", True)):
            return False

        text = (
            f"{e('coin', '💰')} <b>Commission Received!</b>\n\n"
            f"<blockquote>"
            f"👤 <b>Friend:</b> {friend_display}\n"
            f"📈 <b>Rate:</b> <code>{pct_str}%</code> Lifetime Commission\n"
            f"💵 <b>Source:</b> Friend completed a task (<code>${task_val:.4f}</code>)\n"
            f"✨ <b>You Earned:</b> <code>+${comm_val:.4f} USDT</code>\n"
            f"🏦 <b>New Balance:</b> <code>${bal_val:.4f} USDT</code>"
            f"</blockquote>\n\n"
            f"🚀 <i>Invite more friends to multiply your passive USDT earnings every day!</i>"
        )

        rows = []
        app_url = _miniapp_url()
        if app_url:
            rows.append([
                btn(
                    "Open Referral Hub",
                    web_app=WebAppInfo(url=app_url),
                    style="primary",
                    emoji_key="refer",
                )
            ])
        rows.append([
            btn("Mute Alerts", callback_data="notif_mute:commission")
        ])
        kb = InlineKeyboardMarkup(inline_keyboard=rows)

        res = await _safe_send_dm(bot, int(referrer_id), text, reply_markup=kb)
        return res == "sent"
    except Exception as exc:
        logger.debug("send_commission_received_notification(%s) error: %s", referrer_id, exc)
        return False


# ------------------------------------------------------------------
# B. Admin-Triggered Filtered Private Task Alert
# ------------------------------------------------------------------
def build_task_alert_message(task: dict[str, Any]) -> tuple[str, InlineKeyboardMarkup]:
    """Build the HTML message and inline keyboard for a filtered private task alert."""
    task_id = int(task["id"])
    title = escape(str(task.get("title") or f"Task #{task_id}"))
    platform_raw = str(task.get("platform") or "telegram").strip().lower()
    platform_label = PLATFORM_LABELS.get(platform_raw, platform_raw.title())
    reward = float(Decimal(task.get("reward") or 0))
    max_users = int(task.get("max_users") or 0)
    current_users = int(task.get("current_users") or 0)
    remaining = "Unlimited" if max_users <= 0 else str(max(0, max_users - current_users))

    text = (
        f"{e('bolt', '⚡')} <b>New High-Reward Task Live!</b>\n\n"
        f"<blockquote>"
        f"📌 <b>Task:</b> {title}\n"
        f"🌐 <b>Platform:</b> {platform_label}\n"
        f"💎 <b>Reward:</b> <code>+${reward:.4f} USDT</code>\n"
        f"🎟 <b>Spots Left:</b> <code>{remaining}</code>"
        f"</blockquote>\n\n"
        f"👇 <i>Tap below to complete this task before spots fill up!</i>"
    )

    rows = []
    app_url = _miniapp_url(f"?startapp=task_{task_id}")
    if app_url:
        rows.append([
            btn(
                "Complete Task Now",
                web_app=WebAppInfo(url=app_url),
                style="success",
                emoji_key="rocket",
            )
        ])
    rows.append([
        btn("Mute Task Alerts", callback_data="notif_mute:tasks")
    ])
    kb = InlineKeyboardMarkup(inline_keyboard=rows)
    return text, kb


async def send_filtered_task_alert(
    bot: Bot,
    db: Database,
    task: dict[str, Any],
    audience_filter: str,
    admin_chat_id: int,
    status_message_id: Optional[int] = None,
) -> dict[str, int]:
    """
    Dispatch a private Telegram task alert to eligible filtered recipients at ~20 msgs/sec,
    then send/edit a clean delivery summary to the admin.
    """
    task_id = int(task["id"])
    recipients = await db.get_task_alert_recipients(task_id, audience_filter)
    text, kb = build_task_alert_message(task)
    filter_label = AUDIENCE_FILTER_LABELS.get(audience_filter, audience_filter)

    sent = 0
    blocked = 0
    failed = 0

    for uid in recipients:
        outcome = await _safe_send_dm(bot, uid, text, reply_markup=kb)
        if outcome == "sent":
            sent += 1
        elif outcome == "blocked":
            blocked += 1
        else:
            failed += 1
        # ~20 messages/second throttle to respect Telegram flood limits
        await asyncio.sleep(0.05)

    summary_text = (
        f"{e('check', '✅')} <b>Task Alert Delivery Complete</b>\n\n"
        f"<blockquote>"
        f"📌 <b>Task:</b> {escape(str(task.get('title') or f'Task #{task_id}'))}\n"
        f"🎯 <b>Filter Used:</b> <code>{escape(filter_label)}</code>\n"
        f"📨 <b>Sent:</b> <code>{sent}</code>\n"
        f"🚫 <b>Skipped / Blocked:</b> <code>{blocked}</code>\n"
        f"⚠️ <b>Failed:</b> <code>{failed}</code>"
        f"</blockquote>"
    )
    summary_kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [btn("Back to Task", callback_data=f"admin:task:view:{task_id}", style="primary", emoji_key="back")]
        ]
    )

    try:
        if status_message_id:
            await bot.edit_message_text(
                chat_id=admin_chat_id,
                message_id=status_message_id,
                text=summary_text,
                parse_mode="HTML",
                reply_markup=summary_kb,
            )
        else:
            await bot.send_message(
                chat_id=admin_chat_id,
                text=summary_text,
                parse_mode="HTML",
                reply_markup=summary_kb,
            )
    except Exception as exc:
        logger.debug("Could not deliver task alert summary to admin %s: %s", admin_chat_id, exc)

    return {"sent": sent, "blocked": blocked, "failed": failed, "total": len(recipients)}


# ------------------------------------------------------------------
# C. 19:30 Daily Streak Reminder
# ------------------------------------------------------------------
async def send_daily_streak_reminder(
    bot: Bot,
    user_id: int,
    streak_days: int,
    today_reward_tm: int | float,
    requirement_description: str = "",
) -> str:
    """
    Send the 19:30 Daily Streak Reminder DM to a single user.
    Returns 'sent', 'blocked', or 'failed'.
    """
    reward_str = f"{float(today_reward_tm):g}"
    req_line = (
        f"\n🎯 <b>Requirement:</b> {escape(requirement_description)}"
        if requirement_description
        else ""
    )

    if int(streak_days) > 0:
        text = (
            f"🔥 <b>Don't Break Your {int(streak_days)}-Day Streak!</b>\n\n"
            f"<blockquote>"
            f"⏳ <b>Current Streak:</b> <code>{int(streak_days)} Days</code>\n"
            f"🪙 <b>Today's Reward:</b> <code>+{reward_str} TM</code>"
            f"{req_line}"
            f"</blockquote>\n\n"
            f"⚡ <i>Complete today's check-in before midnight to keep your streak alive and claim your TM tokens!</i>"
        )
    else:
        text = (
            f"🪙 <b>Claim Today's Daily Check-In Bonus!</b>\n\n"
            f"<blockquote>"
            f"🔥 <b>Start Day 1 Streak</b>\n"
            f"🎁 <b>Today's Reward:</b> <code>+{reward_str} TM</code>"
            f"{req_line}"
            f"</blockquote>\n\n"
            f"🚀 <i>Check in daily to build your streak and earn bigger TM rewards every day!</i>"
        )

    rows = []
    app_url = _miniapp_url()
    if app_url:
        rows.append([
            btn(
                "Check In & Claim TM",
                web_app=WebAppInfo(url=app_url),
                style="success",
                emoji_key="rocket",
            )
        ])
    rows.append([
        btn("Mute Reminders", callback_data="notif_mute:streak")
    ])
    kb = InlineKeyboardMarkup(inline_keyboard=rows)

    return await _safe_send_dm(bot, int(user_id), text, reply_markup=kb)
