import logging
from decimal import Decimal
from html import escape
from typing import Any

from aiogram import F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import Command, CommandStart
from aiogram.types import CallbackQuery, InlineKeyboardMarkup, Message, WebAppInfo

from config import config
from db import Database
from emojis import btn, e
from order_service import PLATFORM_LABELS, format_order_status_badge

logger = logging.getLogger(__name__)
order_router = Router(name="order_bot")


async def _safe_edit(
    message: Message, text: str, reply_markup: InlineKeyboardMarkup
) -> None:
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


def _build_welcome_view(client: dict[str, Any]) -> tuple[str, InlineKeyboardMarkup]:
    first_name = escape(str(client.get("first_name") or "Advertiser"))
    total_orders = int(client.get("total_orders") or 0)
    total_spent = Decimal(client.get("total_spent") or 0)
    deposit_balance = Decimal(client.get("deposit_balance") or 0)

    text = (
        f"{e('rocket', '🚀')} <b>Welcome to Task Mine Order Marketplace, {first_name}!</b>\n\n"
        f"Promote your <b>Telegram Channels &amp; Groups</b>, <b>X (Twitter)</b>, and <b>TikTok</b> "
        f"to real, anti-fraud verified Task Mine earners.\n\n"
        f"<blockquote>"
        f"🛡 <b>Organic Anti-Duplicate Shield</b>\n"
        f"⏱ <b>Automated Telegram Retention Monitoring</b>\n"
        f"📊 <b>Live Delivery Tracking &amp; Instant Alerts</b>\n"
        f"📦 <b>Your Completed/Live Orders:</b> <code>{total_orders}</code> "
        f"(<code>${total_spent:.2f} USDT</code>)"
        + (
            f"\n💳 <b>Deposit Balance:</b> <code>${deposit_balance:.2f} USDT</code>"
            if deposit_balance > 0
            else ""
        )
        + f"</blockquote>\n\n"
        f"Tap below to configure your campaign and get an instant USDT quote:"
    )

    rows = []
    miniapp_url = config.resolved_order_miniapp_url
    if miniapp_url.startswith("https://"):
        rows.append([
            btn(
                "Open Order Marketplace",
                web_app=WebAppInfo(url=miniapp_url),
                style="primary",
                emoji_key="rocket",
            )
        ])
    else:
        rows.append([
            btn(
                "Open Order Marketplace",
                callback_data="order:pricing_info",
                style="primary",
                emoji_key="rocket",
            )
        ])

    rows.append([
        btn(
            "My Active Orders",
            callback_data="order:my_orders",
            style="success",
            emoji_key="tasks",
        ),
        btn(
            "Support / Pricing Info",
            callback_data="order:pricing_info",
            style="primary",
            emoji_key="chart",
        ),
    ])

    return text, InlineKeyboardMarkup(inline_keyboard=rows)


async def _build_my_orders_view(
    db: Database, user_id: int
) -> tuple[str, InlineKeyboardMarkup]:
    orders = await db.list_client_orders_by_client(user_id, limit=10)
    if not orders:
        text = (
            f"{e('tasks', '📦')} <b>My Orders</b>\n\n"
            f"<blockquote>You haven't placed any orders yet.</blockquote>\n\n"
            f"Open the <b>Order Marketplace</b> to launch your first campaign!"
        )
    else:
        lines = [f"{e('tasks', '📦')} <b>My Recent Orders</b>\n"]
        for o in orders:
            code = escape(str(o.get("order_code") or f"ORD-{o['id']}"))
            title = escape(str(o.get("task_title") or "Campaign"))
            badge = format_order_status_badge(str(o.get("status") or ""))
            qty = int(o.get("max_slots") or o.get("quantity") or 0)
            done = int(o.get("completed_count") or 0)
            paid = Decimal(o.get("final_price_usdt") or 0)
            pct = int(min(100, (done * 100) / qty)) if qty > 0 else 0
            lines.append(
                f"<blockquote>"
                f"<b>{code}</b> — {title}\n"
                f"📌 <b>Status:</b> {badge}\n"
                f"📈 <b>Progress:</b> <code>{done:,} / {qty:,}</code> (<code>{pct}%</code>)\n"
                f"💰 <b>Total:</b> <code>${paid:.2f} USDT</code>"
                f"</blockquote>"
            )
        text = "\n".join(lines)

    rows = []
    miniapp_url = config.resolved_order_miniapp_url
    if miniapp_url.startswith("https://"):
        rows.append([
            btn(
                "Launch New Order",
                web_app=WebAppInfo(url=miniapp_url),
                style="primary",
                emoji_key="rocket",
            )
        ])
    rows.append([
        btn("Refresh Orders", callback_data="order:my_orders", style="success", emoji_key="refresh"),
        btn("Back to Home", callback_data="order:home", style="danger", emoji_key="back"),
    ])
    return text, InlineKeyboardMarkup(inline_keyboard=rows)


async def _build_pricing_info_view(db: Database) -> tuple[str, InlineKeyboardMarkup]:
    packages = await db.list_order_packages(active_only=True)
    settings = await db.get_all_settings()
    organic_pct = settings.get("order_organic_surcharge_pct", "25")
    push_fee = settings.get("order_priority_push_fee_usdt", "2.00")

    lines = [
        f"{e('chart', '📊')} <b>Task Mine Advertising Rates</b>\n",
        "<blockquote>",
    ]
    if not packages:
        lines.append("No active packages at the moment. Please check back shortly.")
    else:
        for p in packages:
            plat = PLATFORM_LABELS.get(str(p.get("platform") or "").lower(), str(p.get("platform") or ""))
            rate = Decimal(p.get("price_per_1k") or 0)
            min_q = int(p.get("min_qty") or 50)
            lines.append(
                f"• <b>{escape(str(p['title']))}</b> ({escape(plat)})\n"
                f"   💵 <code>${rate:.2f} / 1K</code> | Min: <code>{min_q:,}</code>"
            )
    lines.append("</blockquote>")
    lines.append(
        f"\n<b>Optional Boosters:</b>\n"
        f"• Organic Anti-Duplicate Shield: <code>+{escape(str(organic_pct))}%</code>\n"
        f"• Priority Private Bot Push Alert: <code>+${escape(str(push_fee))} USDT</code>\n"
        f"• Payments Accepted: <b>USDT (BEP-20)</b> &amp; <b>Binance Pay UID</b>"
    )

    rows = []
    miniapp_url = config.resolved_order_miniapp_url
    if miniapp_url.startswith("https://"):
        rows.append([
            btn(
                "Open Order Marketplace",
                web_app=WebAppInfo(url=miniapp_url),
                style="primary",
                emoji_key="rocket",
            )
        ])
    rows.append([
        btn("My Active Orders", callback_data="order:my_orders", style="success", emoji_key="tasks"),
        btn("Back to Home", callback_data="order:home", style="danger", emoji_key="back"),
    ])
    return "\n".join(lines), InlineKeyboardMarkup(inline_keyboard=rows)


@order_router.message(CommandStart())
async def cmd_order_start(message: Message, db: Database) -> None:
    if not message.from_user:
        return
    client = await db.upsert_order_client(
        user_id=message.from_user.id,
        username=message.from_user.username,
        first_name=message.from_user.first_name,
    )
    if client.get("is_banned"):
        await message.answer("⛔ Your advertiser account has been restricted. Please contact support.")
        return
    text, kb = _build_welcome_view(client)
    await message.answer(text, reply_markup=kb, disable_web_page_preview=True)


@order_router.message(Command("orders"))
async def cmd_order_list(message: Message, db: Database) -> None:
    if not message.from_user:
        return
    await db.upsert_order_client(
        user_id=message.from_user.id,
        username=message.from_user.username,
        first_name=message.from_user.first_name,
    )
    text, kb = await _build_my_orders_view(db, message.from_user.id)
    await message.answer(text, reply_markup=kb, disable_web_page_preview=True)


@order_router.callback_query(F.data == "order:home")
async def cb_order_home(callback: CallbackQuery, db: Database) -> None:
    if not callback.from_user or not callback.message:
        return
    client = await db.upsert_order_client(
        user_id=callback.from_user.id,
        username=callback.from_user.username,
        first_name=callback.from_user.first_name,
    )
    text, kb = _build_welcome_view(client)
    await _safe_edit(callback.message, text, kb)
    await callback.answer()


@order_router.callback_query(F.data == "order:my_orders")
async def cb_order_my_orders(callback: CallbackQuery, db: Database) -> None:
    if not callback.from_user or not callback.message:
        return
    text, kb = await _build_my_orders_view(db, callback.from_user.id)
    await _safe_edit(callback.message, text, kb)
    await callback.answer()


@order_router.callback_query(F.data == "order:pricing_info")
async def cb_order_pricing_info(callback: CallbackQuery, db: Database) -> None:
    if not callback.message:
        return
    text, kb = await _build_pricing_info_view(db)
    await _safe_edit(callback.message, text, kb)
    await callback.answer()
