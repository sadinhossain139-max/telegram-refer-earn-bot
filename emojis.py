from typing import Optional
from aiogram.types import CopyTextButton, InlineKeyboardButton, WebAppInfo

# ---------------------------------------------------------------------------
# Centralized Telegram Custom Emoji Registry (Bot API 9.4 - 10.5)
# Fill in `text_id` (for <tg-emoji> in messages) and/or `btn_id` (for
# InlineKeyboardButton.icon_custom_emoji_id). If only one is provided, it is
# automatically reused for both. Leave "" to use the standard Unicode fallback.
# ---------------------------------------------------------------------------
CUSTOM_EMOJIS: dict[str, dict[str, str]] = {
    # Navigation & Menus
    "dashboard": {"text_id": "6131664675214987967", "btn_id": "6131664675214987967", "fallback": "📊", "used_in": "Text / Button"},
    "tasks":     {"text_id": "5217877998937595307", "btn_id": "5217877998937595307", "fallback": "🤔", "used_in": "Text / Button / Channel"},
    "refer":     {"text_id": "5258362837411045098", "btn_id": "5258362837411045098", "fallback": "👤", "used_in": "Text / Button"},
    "wallet":    {"text_id": "5343777479091831702", "btn_id": "5343777479091831702", "fallback": "👛", "used_in": "Text / Button"},
    "profile":   {"text_id": "6032693626394382504", "btn_id": "6032693626394382504", "fallback": "👤", "used_in": "Text / Button"},
    "admin":     {"text_id": "6129805886383723340", "btn_id": "6129805886383723340", "fallback": "👑", "used_in": "Text / Button"},
    "settings":  {"text_id": "5258096772776991776", "btn_id": "5258096772776991776", "fallback": "⚙",  "used_in": "Text / Button"},
    "back":      {"text_id": "5816895683256390576", "btn_id": "5816895683256390576", "fallback": "⬅️", "used_in": "Button"},
    "next":      {"text_id": "5260450573768990626", "btn_id": "5260450573768990626", "fallback": "➡️", "used_in": "Button"},
    "prev":      {"text_id": "4983263696701621123", "btn_id": "4983263696701621123", "fallback": "⏪", "used_in": "Button"},
    "refresh":   {"text_id": "5433878454078556670", "btn_id": "5433878454078556670", "fallback": "🔴", "used_in": "Button"},
    "home":      {"text_id": "5879586778255462205", "btn_id": "5879586778255462205", "fallback": "🏘", "used_in": "Button / Channel"},

    # Status & Alerts
    "success":   {"text_id": "6217630318250168874", "btn_id": "6217630318250168874", "fallback": "😄", "used_in": "Text / Button / Channel"},
    "error":     {"text_id": "4985814692527080163", "btn_id": "4985814692527080163", "fallback": "🖥", "used_in": "Text / Button"},
    "warning":   {"text_id": "5395358455768837479", "btn_id": "5395358455768837479", "fallback": "⚠️", "used_in": "Text / Button"},
    "pending":   {"text_id": "5262838597060422237", "btn_id": "5262838597060422237", "fallback": "📃", "used_in": "Text / Button"},
    "verified":  {"text_id": "5780463361175066565", "btn_id": "5780463361175066565", "fallback": "✔️", "used_in": "Text / Button / Channel"},
    "banned":    {"text_id": "6237647730592717459", "btn_id": "6237647730592717459", "fallback": "⛔️", "used_in": "Text / Button"},
    "live":      {"text_id": "6280793816702126346", "btn_id": "6280793816702126346", "fallback": "🔻", "used_in": "Text / Channel"},
    "bell":      {"text_id": "6131909286487399523", "btn_id": "6131909286487399523", "fallback": "🔔", "used_in": "Text / Button"},
    "megaphone": {"text_id": "6131708088744416816", "btn_id": "6131708088744416816", "fallback": "📣", "used_in": "Text / Button"},
    "fire":      {"text_id": "6237713533786659599", "btn_id": "6237713533786659599", "fallback": "🔥", "used_in": "Text / Channel"},
    "sparkles":  {"text_id": "6131673419768403090", "btn_id": "6131673419768403090", "fallback": "✨", "used_in": "Text / Channel"},
    "clock":     {"text_id": "5778605968208170641", "btn_id": "5778605968208170641", "fallback": "🕒", "used_in": "Text / Button / Channel"},

    # Finance & Payouts
    "usdt":      {"text_id": "5314431908883488060", "btn_id": "5314431908883488060", "fallback": "🤑", "used_in": "Text / Button / Channel"},
    "money_bag": {"text_id": "6132049779162617556", "btn_id": "6132049779162617556", "fallback": "💰", "used_in": "Text / Channel"},
    "withdraw":  {"text_id": "5316709465616031741", "btn_id": "5316709465616031741", "fallback": "💸", "used_in": "Text / Button"},
    "tx_hash":   {"text_id": "5895364284782743985", "btn_id": "5895364284782743985", "fallback": "🔗", "used_in": "Text / Button"},
    "bsc":       {"text_id": "5879585266426973039", "btn_id": "5879585266426973039", "fallback": "🌐", "used_in": "Text / Button / Channel"},
    "gift":      {"text_id": "6131727085384767415", "btn_id": "6131727085384767415", "fallback": "🎁", "used_in": "Text / Button"},
    "trophy":    {"text_id": "5244590801438138696", "btn_id": "5244590801438138696", "fallback": "🏆", "used_in": "Text / Channel"},
    "shield":    {"text_id": "5397737511168521467", "btn_id": "5397737511168521467", "fallback": "🛡", "used_in": "Text / Button"},
    "chart":     {"text_id": "5203993413346680064", "btn_id": "5203993413346680064", "fallback": "📊", "used_in": "Text / Button"},

    # Tasks & Channels
    "channel":   {"text_id": "5386836897056175706", "btn_id": "5386836897056175706", "fallback": "🔗", "used_in": "Text / Button / Channel"},
    "rocket":    {"text_id": "5368654333397199941", "btn_id": "5368654333397199941", "fallback": "🚀", "used_in": "Text / Button / Channel"},
    "done":      {"text_id": "6150214694800990007", "btn_id": "6150214694800990007", "fallback": "✅", "used_in": "Button"},
    "copy":      {"text_id": "5467397594332275071", "btn_id": "5467397594332275071", "fallback": "🔍", "used_in": "Button"},
    "share":     {"text_id": "5301274104773494565", "btn_id": "5301274104773494565", "fallback": "🔂", "used_in": "Button"},
    "link":      {"text_id": "6158869165571577797", "btn_id": "6158869165571577797", "fallback": "🔗", "used_in": "Text / Button"},
    "lock":      {"text_id": "5197288647275071607", "btn_id": "5197288647275071607", "fallback": "🛡", "used_in": "Text / Channel"},
    "user":       {"text_id": "5258011929993026890", "btn_id": "5258011929993026890", "fallback": "👤", "used_in": "Text / Channel"},
    "users":      {"text_id": "4960891456869893259", "btn_id": "4960891456869893259", "fallback": "💠", "used_in": "Text / Button"},

    # Notifications, xRocket & Broadcast Studio (Bot API 9.4)
    "bolt":       {"text_id": "5345905193005371012", "btn_id": "5345905193005371012", "fallback": "⚡", "used_in": "Text / Button"},
    "check":      {"text_id": "5235641107500512518", "btn_id": "5235641107500512518", "fallback": "✅", "used_in": "Text / Button"},
    "coin":       {"text_id": "5382164415019768638", "btn_id": "5382164415019768638", "fallback": "🪙", "used_in": "Text / Button"},
    "spark":      {"text_id": "6122880586626375272", "btn_id": "6122880586626375272", "fallback": "✨", "used_in": "Text / Button"},
    "pin":        {"text_id": "5280657037687016089", "btn_id": "5280657037687016089", "fallback": "📌", "used_in": "Text / Button"},
    "pause":      {"text_id": "6035330890932950435", "btn_id": "6035330890932950435", "fallback": "⏸", "used_in": "Text / Button"},
    "play":       {"text_id": "5850346984501680054", "btn_id": "5850346984501680054", "fallback": "▶️", "used_in": "Text / Button"},
    "stop":       {"text_id": "5891184096192763888", "btn_id": "5891184096192763888", "fallback": "🛑", "used_in": "Text / Button"},
    "template":   {"text_id": "5308022477648056652", "btn_id": "5308022477648056652", "fallback": "📋", "used_in": "Text / Button"},
    "schedule":   {"text_id": "5787488119490088755", "btn_id": "5787488119490088755", "fallback": "⏰", "used_in": "Text / Button"},
    "status_on":  {"text_id": "5375540600491756132", "btn_id": "5375540600491756132", "fallback": "🟢", "used_in": "Text / Button"},
    "status_off": {"text_id": "5359637522005643687", "btn_id": "5359637522005643687", "fallback": "🔴", "used_in": "Text / Button"},
}

# Backward-compatible aliases for earlier phase keys
_ALIASES: dict[str, str] = {
    "verify": "verified",
    "ban": "banned",
    "star": "sparkles",
    "timer": "clock",
    "penalty": "warning",
    "stats": "chart",
    "broadcast": "megaphone",
    "approve": "success",
    "reject": "error",
    "delete": "error",
    "add": "rocket",
    "edit": "settings",
    "tx": "tx_hash",
}


def _resolve_entry(key: str) -> dict[str, str]:
    canonical = _ALIASES.get(key, key)
    return CUSTOM_EMOJIS.get(canonical, {})


def _is_valid_emoji_id(raw_id: str) -> bool:
    cleaned = (raw_id or "").strip()
    return cleaned.isdigit() and len(cleaned) >= 10


def e(key: str, fallback: Optional[str] = None) -> str:
    """Return <tg-emoji emoji-id="ID">fallback</tg-emoji> if configured, else Unicode fallback."""
    entry = _resolve_entry(key)
    fb = fallback if fallback is not None else entry.get("fallback", "")
    emoji_id = (entry.get("text_id") or entry.get("btn_id") or "").strip()
    if _is_valid_emoji_id(emoji_id):
        return f'<tg-emoji emoji-id="{emoji_id}">{fb}</tg-emoji>'
    return fb


def btn(
    text: str,
    callback_data: Optional[str] = None,
    url: Optional[str] = None,
    style: Optional[str] = None,
    emoji_key: Optional[str] = None,
    copy_text: Optional[str | CopyTextButton] = None,
    web_app: Optional[WebAppInfo] = None,
) -> InlineKeyboardButton:
    """
    Safely build an InlineKeyboardButton supporting Bot API 9.4-10.5 features:
    - style: 'primary' (Blue), 'success' (Green), 'danger' (Red)
    - icon_custom_emoji_id: attached when btn_id (or text_id) is configured;
      otherwise falls back cleanly to standard Unicode emoji in button text.
    - copy_text: accepts a plain string or CopyTextButton
    - web_app: accepts a WebAppInfo instance for Telegram Mini Apps
    """
    label = text
    kwargs: dict = {}

    if emoji_key:
        entry = _resolve_entry(emoji_key)
        emoji_id = (entry.get("btn_id") or entry.get("text_id") or "").strip()
        if _is_valid_emoji_id(emoji_id):
            kwargs["icon_custom_emoji_id"] = emoji_id
        else:
            fb = entry.get("fallback", "")
            if fb and not label.startswith(fb):
                label = f"{fb} {label}"

    kwargs["text"] = label

    if callback_data is not None:
        kwargs["callback_data"] = callback_data
    if url is not None:
        kwargs["url"] = url
    if style is not None:
        kwargs["style"] = style
    if copy_text is not None:
        kwargs["copy_text"] = (
            CopyTextButton(text=copy_text) if isinstance(copy_text, str) else copy_text
        )
    if web_app is not None:
        kwargs["web_app"] = web_app

    return InlineKeyboardButton(**kwargs)
