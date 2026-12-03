import asyncio
import logging
import re
import time
from datetime import datetime, timedelta, timezone
from html import escape
from typing import Any, Optional

from aiogram import Bot
from aiogram.exceptions import (
    TelegramBadRequest,
    TelegramForbiddenError,
    TelegramRetryAfter,
)
from aiogram.types import (
    CopyTextButton,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
    WebAppInfo,
)

from config import config
from db import Database
from emojis import btn, e

logger = logging.getLogger(__name__)

AUDIENCE_LABELS: dict[str, str] = {
    "all": "All Users",
    "organic_only": "Organic Only",
    "active_7d": "Active 7 Days",
    "active_30d": "Active 30 Days",
    "unclaimed_streak": "Unclaimed Streak Today",
    "zero_tasks": "Zero Tasks",
    "social_connected": "X / TikTok Connected",
}

STYLE_ALIASES: dict[str, Optional[str]] = {
    "primary": "primary",
    "blue": "primary",
    "success": "success",
    "green": "success",
    "danger": "danger",
    "red": "danger",
    "default": None,
    "none": None,
    "": None,
}

BUTTON_BLOCK_RE = re.compile(r"\[([^\[\]]+)\]")
EXPLICIT_EMOJI_RE = re.compile(r"\bemoji:(\d{10,25})\b", re.IGNORECASE)
RELATIVE_TIME_RE = re.compile(r"^\+(\d+)\s*([mhd])$", re.IGNORECASE)

# Active in-process campaign runner tasks (campaign_id -> Task)
_running_campaigns: dict[int, asyncio.Task] = {}


# ------------------------------------------------------------------
# UTF-16 Offset Helpers for Accurate Telegram MessageEntity Mapping
# ------------------------------------------------------------------
def _utf16_offset_to_py_index(text: str) -> list[int]:
    """
    Build a lookup table mapping each UTF-16 code unit offset in `text`
    to the corresponding Python string index.
    """
    mapping: list[int] = []
    for py_idx, ch in enumerate(text):
        units = len(ch.encode("utf-16-le")) // 2
        for _ in range(units):
            mapping.append(py_idx)
    mapping.append(len(text))
    return mapping


def _entity_py_span(text: str, u16_map: list[int], offset: int, length: int) -> tuple[int, int]:
    max_u16 = len(u16_map) - 1
    start_u16 = max(0, min(offset, max_u16))
    end_u16 = max(start_u16, min(offset + length, max_u16))
    return u16_map[start_u16], u16_map[end_u16]


# ------------------------------------------------------------------
# A. Rich Message & Premium Emoji Extractor
# ------------------------------------------------------------------
def extract_rich_message_payload(message: Message) -> dict[str, Any]:
    """
    Extract media info, exact aiogram HTML (preserving <tg-emoji emoji-id="...">),
    raw text, and serialized MessageEntity backup list from an Admin message.
    """
    media_type = "text"
    media_file_id: Optional[str] = None

    if message.photo:
        media_type = "photo"
        media_file_id = message.photo[-1].file_id
    elif message.video:
        media_type = "video"
        media_file_id = message.video.file_id
    elif message.animation:
        media_type = "animation"
        media_file_id = message.animation.file_id
    elif message.document:
        media_type = "document"
        media_file_id = message.document.file_id

    if media_type == "text":
        html_content = message.html_text or ""
        raw_text = message.text or ""
        raw_entities = message.entities or []
    else:
        html_content = message.html_caption or ""
        raw_text = message.caption or ""
        raw_entities = message.caption_entities or []

    entities_json: list[dict[str, Any]] = []
    for ent in raw_entities:
        ent_type = getattr(ent.type, "value", str(ent.type))
        item: dict[str, Any] = {
            "type": ent_type,
            "offset": int(ent.offset),
            "length": int(ent.length),
        }
        if getattr(ent, "url", None):
            item["url"] = str(ent.url)
        if getattr(ent, "custom_emoji_id", None):
            item["custom_emoji_id"] = str(ent.custom_emoji_id)
        if getattr(ent, "language", None):
            item["language"] = str(ent.language)
        entities_json.append(item)

    return {
        "media_type": media_type,
        "media_file_id": media_file_id,
        "html_content": html_content,
        "raw_text": raw_text,
        "entities_json": entities_json,
    }


# ------------------------------------------------------------------
# B. Smart Multi-Button & Multi-Row Parser (with Premium Emoji Icons)
# ------------------------------------------------------------------
def _resolve_button_action(raw_action: str) -> Optional[tuple[str, str]]:
    val = (raw_action or "").strip()
    if not val:
        return None

    lower = val.lower()
    if val.startswith("/"):
        cmd = val.split()[0].strip().lower()
        if len(cmd) >= 2:
            return "command", cmd
        return None

    if lower.startswith("webapp:"):
        path = val[7:].strip()
        if not path:
            path = "/app"
        if not path.startswith("http://") and not path.startswith("https://") and not path.startswith("/"):
            path = f"/{path}"
        return "webapp", path

    if lower.startswith("copy:"):
        copy_val = val[5:].strip()
        if copy_val:
            return "copy", copy_val
        return None

    if lower.startswith("https://") or lower.startswith("http://"):
        return "url", val

    if lower.startswith("t.me/") or lower.startswith("telegram.me/"):
        return "url", f"https://{val}"

    return None


def parse_broadcast_buttons(message: Message) -> tuple[list[list[dict[str, Any]]], list[str]]:
    """
    Parse multi-row, multi-button syntax from an Admin message:
      [🔥 Restart Bot | /start | primary]
      [🎯 Open Tasks | /tasks | success] [💰 Withdraw | /payout | primary]
    Extracts any Telegram Premium `custom_emoji` entity inside each button label
    into `icon_custom_emoji_id` and removes its placeholder char from `text`.
    """
    full_text = message.text or message.caption or ""
    raw_entities = message.entities if message.text is not None else (message.caption_entities or [])
    u16_map = _utf16_offset_to_py_index(full_text)

    # Collect (py_start, py_end, custom_emoji_id) for all custom_emoji entities
    custom_emojis: list[tuple[int, int, str]] = []
    for ent in raw_entities or []:
        ent_type = getattr(ent.type, "value", str(ent.type))
        ce_id = getattr(ent, "custom_emoji_id", None)
        if ent_type == "custom_emoji" and ce_id:
            py_s, py_e = _entity_py_span(full_text, u16_map, int(ent.offset), int(ent.length))
            custom_emojis.append((py_s, py_e, str(ce_id)))

    rows: list[list[dict[str, Any]]] = []
    warnings: list[str] = []

    cursor = 0
    for line_no, raw_line in enumerate(full_text.splitlines(keepends=True), start=1):
        line_start = cursor
        cursor += len(raw_line)
        stripped = raw_line.strip()
        if not stripped:
            continue

        matches = list(BUTTON_BLOCK_RE.finditer(raw_line))
        if not matches:
            warnings.append(f"Line {line_no}: ignored (expected [ Label | Action | Color ])")
            continue

        row_btns: list[dict[str, Any]] = []
        for m in matches:
            inner = m.group(1)
            parts = [p.strip() for p in inner.split("|")]
            if len(parts) < 2:
                warnings.append(f"Line {line_no}: missing '|' separator in [{inner[:30]}]")
                continue

            raw_label_part = inner.split("|", 1)[0]
            label_abs_start = line_start + m.start(1)
            label_abs_end = label_abs_start + len(raw_label_part)

            # Find custom_emoji entities inside the label span
            icon_custom_emoji_id: Optional[str] = None
            label_chars = list(raw_label_part)
            for ce_s, ce_e, ce_id in custom_emojis:
                if ce_s >= label_abs_start and ce_e <= label_abs_end:
                    if icon_custom_emoji_id is None:
                        icon_custom_emoji_id = ce_id
                        # Remove placeholder char(s) so emoji isn't rendered twice
                        rel_s = ce_s - label_abs_start
                        rel_e = ce_e - label_abs_start
                        for idx in range(rel_s, min(rel_e, len(label_chars))):
                            label_chars[idx] = ""

            cleaned_label = "".join(label_chars)

            # Also support explicit `emoji:<id>` syntax inside label
            em_match = EXPLICIT_EMOJI_RE.search(cleaned_label)
            if em_match:
                if icon_custom_emoji_id is None:
                    icon_custom_emoji_id = em_match.group(1)
                cleaned_label = EXPLICIT_EMOJI_RE.sub("", cleaned_label)

            cleaned_label = " ".join(cleaned_label.split()).strip()
            if not cleaned_label:
                # Fallback if label had ONLY a custom emoji
                cleaned_label = raw_label_part.strip() or "Open"

            action_parsed = _resolve_button_action(parts[1])
            if not action_parsed:
                warnings.append(f"Line {line_no}: unsupported action '{parts[1][:30]}'")
                continue
            action_type, action_value = action_parsed

            raw_style = parts[2].strip().lower() if len(parts) >= 3 else ""
            style = STYLE_ALIASES.get(raw_style)

            btn_dict: dict[str, Any] = {
                "text": cleaned_label[:64],
                "action_type": action_type,
                "action_value": action_value,
                "style": style,
                "icon_custom_emoji_id": icon_custom_emoji_id,
            }
            row_btns.append(btn_dict)

        if row_btns:
            rows.append(row_btns)

    return rows, warnings


def _resolve_webapp_url(path: str) -> str:
    cleaned = (path or "/app").strip()
    if cleaned.startswith("https://") or cleaned.startswith("http://"):
        return cleaned
    base = (config.webhook_url or "").strip().rstrip("/")
    if not base:
        return ""
    if not cleaned.startswith("/"):
        cleaned = f"/{cleaned}"
    return f"{base}{cleaned}"


def build_broadcast_keyboard(
    buttons_json: Optional[list[list[dict[str, Any]]]],
    *,
    include_custom_emojis: bool = True,
) -> Optional[InlineKeyboardMarkup]:
    """
    Build an InlineKeyboardMarkup from parsed buttons_json supporting Bot API 9.4
    `style`, `icon_custom_emoji_id`, `callback_data`, `url`, `web_app`, and `copy_text`.
    """
    if not buttons_json:
        return None

    kb_rows: list[list[InlineKeyboardButton]] = []
    for row in buttons_json:
        if not isinstance(row, list):
            continue
        built_row: list[InlineKeyboardButton] = []
        for spec in row:
            if not isinstance(spec, dict):
                continue
            label = str(spec.get("text") or "Open").strip()
            action_type = str(spec.get("action_type") or "").strip().lower()
            action_value = str(spec.get("action_value") or "").strip()
            style = spec.get("style")
            ce_id = str(spec.get("icon_custom_emoji_id") or "").strip()

            kwargs: dict[str, Any] = {"text": label}
            if style in ("primary", "success", "danger"):
                kwargs["style"] = style
            if include_custom_emojis and ce_id.isdigit() and len(ce_id) >= 10:
                kwargs["icon_custom_emoji_id"] = ce_id

            if action_type == "command":
                kwargs["callback_data"] = f"bcast_cmd:{action_value}"[:64]
            elif action_type == "url":
                kwargs["url"] = action_value
            elif action_type == "copy":
                kwargs["copy_text"] = CopyTextButton(text=action_value[:256])
            elif action_type == "webapp":
                full_url = _resolve_webapp_url(action_value)
                if not full_url.startswith("https://"):
                    continue
                kwargs["web_app"] = WebAppInfo(url=full_url)
            else:
                continue

            try:
                built_row.append(InlineKeyboardButton(**kwargs))
            except Exception as exc:
                # Defensive fallback if a field isn't accepted by current Bot API/pydantic version
                logger.debug("InlineKeyboardButton fallback for '%s': %s", label, exc)
                kwargs.pop("icon_custom_emoji_id", None)
                try:
                    built_row.append(InlineKeyboardButton(**kwargs))
                except Exception:
                    kwargs.pop("style", None)
                    built_row.append(InlineKeyboardButton(**kwargs))

        if built_row:
            kb_rows.append(built_row)

    return InlineKeyboardMarkup(inline_keyboard=kb_rows) if kb_rows else None


# ------------------------------------------------------------------
# C. Message Delivery Helper (with Safe Custom-Emoji Fallback)
# ------------------------------------------------------------------
async def _dispatch_single_message(
    bot: Bot,
    chat_id: int,
    media_type: str,
    media_file_id: Optional[str],
    html_content: str,
    reply_markup: Optional[InlineKeyboardMarkup],
) -> Message:
    if media_type == "photo" and media_file_id:
        return await bot.send_photo(
            chat_id=chat_id,
            photo=media_file_id,
            caption=html_content or None,
            parse_mode="HTML",
            reply_markup=reply_markup,
        )
    if media_type == "video" and media_file_id:
        return await bot.send_video(
            chat_id=chat_id,
            video=media_file_id,
            caption=html_content or None,
            parse_mode="HTML",
            reply_markup=reply_markup,
        )
    if media_type == "animation" and media_file_id:
        return await bot.send_animation(
            chat_id=chat_id,
            animation=media_file_id,
            caption=html_content or None,
            parse_mode="HTML",
            reply_markup=reply_markup,
        )
    if media_type == "document" and media_file_id:
        return await bot.send_document(
            chat_id=chat_id,
            document=media_file_id,
            caption=html_content or None,
            parse_mode="HTML",
            reply_markup=reply_markup,
        )
    return await bot.send_message(
        chat_id=chat_id,
        text=html_content or " ",
        parse_mode="HTML",
        reply_markup=reply_markup,
        disable_web_page_preview=True,
    )


async def send_broadcast_message_to_chat(
    bot: Bot,
    chat_id: int,
    campaign: dict[str, Any],
    *,
    reply_markup: Optional[InlineKeyboardMarkup] = None,
    fallback_markup: Optional[InlineKeyboardMarkup] = None,
) -> Message:
    """
    Send a broadcast campaign message to a single chat_id.
    Automatically retries without `icon_custom_emoji_id` if Telegram rejects custom button icons.
    """
    media_type = str(campaign.get("media_type") or "text").lower()
    media_file_id = campaign.get("media_file_id")
    html_content = str(campaign.get("html_content") or "")

    try:
        return await _dispatch_single_message(
            bot, chat_id, media_type, media_file_id, html_content, reply_markup
        )
    except TelegramBadRequest as exc:
        err_l = str(exc).lower()
        if fallback_markup is not None and (
            "custom_emoji" in err_l or "icon" in err_l or "button" in err_l or "style" in err_l
        ):
            return await _dispatch_single_message(
                bot, chat_id, media_type, media_file_id, html_content, fallback_markup
            )
        raise


# ------------------------------------------------------------------
# D. Schedule Parser & Live Progress UI Builder
# ------------------------------------------------------------------
def parse_schedule_input(raw: str) -> Optional[datetime]:
    """
    Parse admin schedule input into a UTC timezone-aware datetime:
      - Relative: `+30m`, `+2h`, `+1d`
      - Absolute UTC: `YYYY-MM-DD HH:MM`
    """
    cleaned = (raw or "").strip()
    if not cleaned:
        return None

    m = RELATIVE_TIME_RE.match(cleaned)
    if m:
        val = int(m.group(1))
        unit = m.group(2).lower()
        if val <= 0:
            return None
        now = datetime.now(timezone.utc)
        if unit == "m":
            return now + timedelta(minutes=val)
        if unit == "h":
            return now + timedelta(hours=val)
        if unit == "d":
            return now + timedelta(days=val)

    for fmt in ("%Y-%m-%d %H:%M", "%Y-%m-%d %H:%M:%S"):
        try:
            dt = datetime.strptime(cleaned, fmt).replace(tzinfo=timezone.utc)
            if dt > datetime.now(timezone.utc):
                return dt
        except ValueError:
            continue
    return None


def _render_progress_bar(processed: int, total: int, width: int = 12) -> str:
    if total <= 0:
        return "░" * width + " 0%"
    pct = min(100, int(processed * 100 / total))
    filled = min(width, int(round(width * processed / total)))
    return ("█" * filled) + ("░" * (width - filled)) + f" {pct}%"


def build_campaign_monitor_view(campaign: dict[str, Any]) -> tuple[str, InlineKeyboardMarkup]:
    cid = int(campaign["id"])
    status = str(campaign.get("status") or "draft").lower()
    total = int(campaign.get("total_targets") or 0)
    sent = int(campaign.get("sent_count") or 0)
    blocked = int(campaign.get("blocked_count") or 0)
    failed = int(campaign.get("failed_count") or 0)
    processed = sent + blocked + failed
    bar = _render_progress_bar(processed, total)
    aud_label = AUDIENCE_LABELS.get(str(campaign.get("audience_filter") or "all"), "All Users")
    pin_txt = "ON" if campaign.get("pin_message") else "OFF"

    status_badge = {
        "running": f"{e('status_on')} Running",
        "paused": f"{e('pause')} Paused",
        "scheduled": f"{e('schedule')} Scheduled",
        "completed": f"{e('check')} Completed",
        "cancelled": f"{e('stop')} Cancelled",
    }.get(status, status.title())

    sched_line = ""
    if status == "scheduled" and campaign.get("scheduled_at"):
        dt = campaign["scheduled_at"]
        if isinstance(dt, datetime):
            sched_line = f"\n{e('schedule')} <b>Scheduled UTC:</b> <code>{dt.astimezone(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')}</code>"

    text = (
        f"{e('megaphone')} <b>Broadcast Campaign #{cid}</b>\n\n"
        f"<blockquote>"
        f"<b>Status:</b> {status_badge}\n"
        f"<b>Audience:</b> <b>{escape(aud_label)}</b> (<code>{total}</code>)\n"
        f"{e('pin')} <b>Auto-Pin:</b> <b>{pin_txt}</b>{sched_line}\n"
        f"<b>Progress:</b> <code>{bar}</code> ({processed}/{total})\n"
        f"{e('check')} <b>Sent:</b> <b>{sent}</b> | "
        f"{e('banned')} <b>Blocked:</b> <b>{blocked}</b> | "
        f"{e('warning')} <b>Failed:</b> <b>{failed}</b>"
        f"</blockquote>"
    )

    rows = []
    if status == "running":
        rows.append(
            [
                btn("Pause", callback_data=f"admin:bc:pause:{cid}", style="primary", emoji_key="pause"),
                btn("Stop Campaign", callback_data=f"admin:bc:stop:{cid}", style="danger", emoji_key="stop"),
            ]
        )
        rows.append(
            [btn("Refresh Monitor", callback_data=f"admin:bc:monitor:{cid}", style="primary", emoji_key="refresh")]
        )
    elif status == "paused":
        rows.append(
            [
                btn("Resume", callback_data=f"admin:bc:resume:{cid}", style="success", emoji_key="play"),
                btn("Stop Campaign", callback_data=f"admin:bc:stop:{cid}", style="danger", emoji_key="stop"),
            ]
        )
    elif status == "scheduled":
        rows.append(
            [
                btn("Send Now", callback_data=f"admin:bc:resume:{cid}", style="success", emoji_key="play"),
                btn("Cancel Schedule", callback_data=f"admin:bc:stop:{cid}", style="danger", emoji_key="stop"),
            ]
        )

    rows.append(
        [
            btn("Broadcast Studio", callback_data="admin:broadcast", style="primary", emoji_key="megaphone"),
            btn("Back to Admin", callback_data="menu:admin", style="danger", emoji_key="back"),
        ]
    )
    return text, InlineKeyboardMarkup(inline_keyboard=rows)


# ------------------------------------------------------------------
# E. High-Speed Throttled Campaign Runner + Scheduler
# ------------------------------------------------------------------
async def run_broadcast_campaign(
    bot: Bot,
    db: Database,
    campaign_id: int,
    *,
    monitor_chat_id: Optional[int] = None,
    monitor_message_id: Optional[int] = None,
) -> None:
    campaign = await db.get_broadcast_campaign(campaign_id)
    if not campaign:
        return

    aud_filter = str(campaign.get("audience_filter") or "all")
    total_targets = int(campaign.get("total_targets") or 0)
    if total_targets <= 0:
        total_targets = await db.count_broadcast_audience(aud_filter)

    campaign = await db.set_broadcast_status(
        campaign_id, "running", total_targets=total_targets
    ) or campaign

    sent = int(campaign.get("sent_count") or 0)
    failed = int(campaign.get("failed_count") or 0)
    blocked = int(campaign.get("blocked_count") or 0)
    last_user_id = int(campaign.get("last_user_id") or 0)
    pin_message = bool(campaign.get("pin_message"))

    buttons_json = campaign.get("buttons_json") or []
    primary_kb = build_broadcast_keyboard(buttons_json, include_custom_emojis=True)
    fallback_kb = build_broadcast_keyboard(buttons_json, include_custom_emojis=False)

    last_ui_edit = 0.0
    since_flush = 0

    async def _maybe_refresh_monitor(force: bool = False, final_status: Optional[str] = None) -> None:
        nonlocal last_ui_edit
        if not monitor_chat_id or not monitor_message_id:
            return
        now_m = time.monotonic()
        if not force and (now_m - last_ui_edit) < 3.0:
            return
        last_ui_edit = now_m
        snap = {
            **campaign,
            "status": final_status or "running",
            "total_targets": total_targets,
            "sent_count": sent,
            "blocked_count": blocked,
            "failed_count": failed,
            "last_user_id": last_user_id,
        }
        text, kb = build_campaign_monitor_view(snap)
        try:
            await bot.edit_message_text(
                chat_id=monitor_chat_id,
                message_id=monitor_message_id,
                text=text,
                reply_markup=kb,
                disable_web_page_preview=True,
            )
        except Exception:
            pass

    await _maybe_refresh_monitor(force=True)

    try:
        while True:
            batch = await db.fetch_broadcast_batch(
                audience_filter=aud_filter,
                after_user_id=last_user_id,
                limit=100,
            )
            if not batch:
                break

            for uid in batch:
                last_user_id = uid
                try:
                    sent_msg = await send_broadcast_message_to_chat(
                        bot,
                        uid,
                        campaign,
                        reply_markup=primary_kb,
                        fallback_markup=fallback_kb,
                    )
                    sent += 1
                    if pin_message and sent_msg:
                        try:
                            await bot.pin_chat_message(
                                chat_id=uid,
                                message_id=sent_msg.message_id,
                                disable_notification=True,
                            )
                        except Exception:
                            pass
                except TelegramRetryAfter as exc:
                    await asyncio.sleep(float(exc.retry_after) + 0.2)
                    try:
                        sent_msg = await send_broadcast_message_to_chat(
                            bot,
                            uid,
                            campaign,
                            reply_markup=primary_kb,
                            fallback_markup=fallback_kb,
                        )
                        sent += 1
                        if pin_message and sent_msg:
                            try:
                                await bot.pin_chat_message(
                                    chat_id=uid,
                                    message_id=sent_msg.message_id,
                                    disable_notification=True,
                                )
                            except Exception:
                                pass
                    except TelegramForbiddenError:
                        blocked += 1
                    except Exception:
                        failed += 1
                except TelegramForbiddenError:
                    blocked += 1
                except Exception as exc:
                    logger.debug("Broadcast #%s to %s failed: %s", campaign_id, uid, exc)
                    failed += 1

                since_flush += 1
                await asyncio.sleep(0.045)  # ~22 msg/sec

                if since_flush >= 25:
                    since_flush = 0
                    await db.update_broadcast_progress(
                        campaign_id,
                        sent_count=sent,
                        failed_count=failed,
                        blocked_count=blocked,
                        last_user_id=last_user_id,
                    )
                    latest = await db.get_broadcast_campaign(campaign_id)
                    cur_st = str((latest or {}).get("status") or "running").lower()
                    if cur_st in ("paused", "cancelled"):
                        await _maybe_refresh_monitor(force=True, final_status=cur_st)
                        return
                    await _maybe_refresh_monitor(force=False)

        await db.update_broadcast_progress(
            campaign_id,
            sent_count=sent,
            failed_count=failed,
            blocked_count=blocked,
            last_user_id=last_user_id,
        )
        await db.set_broadcast_status(campaign_id, "completed", completed=True)
        await _maybe_refresh_monitor(force=True, final_status="completed")
        logger.info(
            "Broadcast campaign #%s completed: sent=%s blocked=%s failed=%s",
            campaign_id,
            sent,
            blocked,
            failed,
        )
    except asyncio.CancelledError:
        await db.update_broadcast_progress(
            campaign_id,
            sent_count=sent,
            failed_count=failed,
            blocked_count=blocked,
            last_user_id=last_user_id,
        )
        raise
    except Exception:
        logger.exception("Broadcast campaign #%s crashed unexpectedly", campaign_id)
        await db.update_broadcast_progress(
            campaign_id,
            sent_count=sent,
            failed_count=failed,
            blocked_count=blocked,
            last_user_id=last_user_id,
        )
        await db.set_broadcast_status(campaign_id, "paused")
        await _maybe_refresh_monitor(force=True, final_status="paused")
    finally:
        _running_campaigns.pop(campaign_id, None)


def launch_broadcast_campaign(
    bot: Bot,
    db: Database,
    campaign_id: int,
    *,
    monitor_chat_id: Optional[int] = None,
    monitor_message_id: Optional[int] = None,
) -> bool:
    """Spawn background runner for `campaign_id` if not already running."""
    existing = _running_campaigns.get(campaign_id)
    if existing is not None and not existing.done():
        return False
    task = asyncio.create_task(
        run_broadcast_campaign(
            bot,
            db,
            campaign_id,
            monitor_chat_id=monitor_chat_id,
            monitor_message_id=monitor_message_id,
        )
    )
    _running_campaigns[campaign_id] = task
    return True


async def run_broadcast_scheduler(bot: Bot, db: Database) -> None:
    """Periodic background worker that launches due scheduled broadcast campaigns."""
    logger.info("Broadcast scheduler started.")
    while True:
        try:
            due_list = await db.fetch_due_scheduled_broadcasts()
            for camp in due_list:
                cid = int(camp["id"])
                if cid in _running_campaigns and not _running_campaigns[cid].done():
                    continue
                logger.info("Launching scheduled broadcast campaign #%s", cid)
                created_by = camp.get("created_by")
                monitor_msg_id: Optional[int] = None
                if created_by:
                    try:
                        text, kb = build_campaign_monitor_view({**camp, "status": "running"})
                        sent = await bot.send_message(
                            chat_id=int(created_by),
                            text=text,
                            reply_markup=kb,
                            disable_web_page_preview=True,
                        )
                        monitor_msg_id = sent.message_id
                    except Exception:
                        pass
                launch_broadcast_campaign(
                    bot,
                    db,
                    cid,
                    monitor_chat_id=int(created_by) if created_by else None,
                    monitor_message_id=monitor_msg_id,
                )
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning("Broadcast scheduler tick error: %s", exc)
        await asyncio.sleep(20)
