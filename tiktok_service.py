import logging
import os
import re
from datetime import datetime, timedelta, timezone
from typing import Any, Optional
from urllib.parse import urlparse

import httpx

import rate_limit_service as rls
from db import Database
from realtime import publish_user_event

logger = logging.getLogger(__name__)

SCRAPECREATORS_BASE_URL = "https://api.scrapecreators.com"
_TIMEOUT = 15.0

TIKTOK_USERNAME_RE = re.compile(r"^[A-Za-z0-9._]{2,24}$")
TIKTOK_PROFILE_URL_RE = re.compile(
    r"(?:https?://)?(?:www\.|m\.)?tiktok\.com/@([A-Za-z0-9._]{2,24})(?:[/?#].*)?$",
    re.IGNORECASE,
)


class TikTokServiceError(Exception):
    """Domain error with HTTP status and optional extra payload for API responses."""

    def __init__(
        self,
        message: str,
        status_code: int = 400,
        extra: Optional[dict[str, Any]] = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code
        self.extra = extra or {}


def _to_utc(dt: Optional[datetime]) -> Optional[datetime]:
    if dt is None:
        return None
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)


def _iso_utc(dt: Optional[datetime]) -> Optional[str]:
    u = _to_utc(dt)
    return u.astimezone(timezone.utc).isoformat() if u else None


def _headers(api_key: str) -> dict[str, str]:
    return {
        "x-api-key": api_key.strip(),
        "accept": "application/json",
    }


def _clean_handle(raw: str) -> str:
    s = (raw or "").strip()
    m = TIKTOK_PROFILE_URL_RE.match(s)
    if m:
        return m.group(1).lower()
    if "tiktok.com/" in s.lower():
        try:
            path = urlparse(s if s.startswith("http") else f"https://{s}").path
            for part in path.split("/"):
                if part.startswith("@") and len(part) > 1:
                    s = part[1:]
                    break
        except Exception:
            pass
    return s.lstrip("@").split("?")[0].split("/")[0].strip().lower()


def normalize_tiktok_username(raw: str) -> str:
    cleaned = _clean_handle(raw)
    if not TIKTOK_USERNAME_RE.match(cleaned):
        raise TikTokServiceError(
            "Invalid TikTok username. Use 2-24 letters, numbers, dots, or underscores (without spaces).",
            status_code=400,
        )
    return cleaned


def extract_tiktok_handle(raw: str) -> str:
    """Parse '@handle', 'handle', or 'https://tiktok.com/@handle' into a validated lowercase handle."""
    return normalize_tiktok_username(raw)


def serialize_tiktok_account(
    row: Optional[dict[str, Any]], sync_interval_days: int = 7
) -> Optional[dict[str, Any]]:
    if not row:
        return None
    last_synced = _to_utc(row.get("last_synced_at")) or datetime.now(timezone.utc)
    next_sync = last_synced + timedelta(days=max(1, int(sync_interval_days)))
    now_utc = datetime.now(timezone.utc)

    return {
        "user_id": int(row["user_id"]),
        "tt_user_id": str(row["tt_user_id"]),
        "tt_sec_uid": row.get("tt_sec_uid"),
        "tt_username": str(row["tt_username"]),
        "display_name": row.get("display_name") or row["tt_username"],
        "followers_count": int(row.get("followers_count") or 0),
        "following_count": int(row.get("following_count") or 0),
        "likes_count": int(row.get("likes_count") or 0),
        "video_count": int(row.get("video_count") or 0),
        "is_private": bool(row.get("is_private", False)),
        "verified_at": _iso_utc(row.get("verified_at")),
        "last_synced_at": _iso_utc(last_synced),
        "next_sync_at": _iso_utc(next_sync),
        "can_sync_now": now_utc >= next_sync,
    }


async def _get_sync_interval_days(db: Database) -> int:
    raw = await db.get_setting("tt_sync_interval_days", "7")
    try:
        return max(1, int(raw))
    except (TypeError, ValueError):
        return 7


async def _get_scrapecreators_api_key(db: Database) -> str:
    db_key = (await db.get_setting("scrapecreators_api_key", "") or "").strip()
    if db_key:
        return db_key
    return os.getenv("SCRAPECREATORS_API_KEY", "").strip()


# =====================================================================
# 1. ScrapeCreators Credit Balance (0 credits)
# =====================================================================
async def get_scrapecreators_credit_balance(api_key: str) -> dict[str, Any]:
    key = (api_key or "").strip()
    if not key:
        return {"ok": False, "error": "ScrapeCreators API key is not configured."}
    url = f"{SCRAPECREATORS_BASE_URL}/v1/account/credit-balance"
    try:
        async with httpx.AsyncClient(timeout=_TIMEOUT) as client:
            resp = await client.get(url, headers=_headers(key))
        if resp.status_code in (401, 402, 403):
            logger.error("ScrapeCreators credit-balance HTTP %s", resp.status_code)
            return {"ok": False, "error": f"Auth/Credits error (HTTP {resp.status_code})."}
        if resp.status_code != 200:
            logger.warning("ScrapeCreators credit-balance HTTP %s", resp.status_code)
            return {"ok": False, "error": f"Provider returned HTTP {resp.status_code}."}
        data = resp.json() if resp.content else {}
        if not isinstance(data, dict):
            data = {}
        raw_credits = (
            data.get("creditCount")
            if data.get("creditCount") is not None
            else (
                data.get("credits_remaining")
                if data.get("credits_remaining") is not None
                else data.get("credits")
            )
        )
        return {"ok": True, "credits": int(raw_credits or 0)}
    except Exception as exc:
        logger.warning("ScrapeCreators credit-balance network error: %s", type(exc).__name__)
        return {"ok": False, "error": f"Network error: {type(exc).__name__}"}


# =====================================================================
# 2. Fetch TikTok Profile via ScrapeCreators (live, no cache_max_age)
# =====================================================================
async def fetch_tiktok_profile(api_key: str, handle: str) -> dict[str, Any]:
    key = (api_key or "").strip()
    if not key:
        raise TikTokServiceError(
            "TikTok verification service is temporarily unavailable (provider auth/credits).",
            status_code=503,
        )
    clean_handle = normalize_tiktok_username(handle)
    url = f"{SCRAPECREATORS_BASE_URL}/v1/tiktok/profile"
    try:
        async with httpx.AsyncClient(timeout=_TIMEOUT) as client:
            resp = await client.get(
                url,
                headers=_headers(key),
                params={"handle": clean_handle},
            )
    except httpx.RequestError as exc:
        logger.warning("ScrapeCreators profile network error for @%s: %s", clean_handle, type(exc).__name__)
        raise TikTokServiceError(
            "Could not reach TikTok verification service right now. Please try again shortly.",
            status_code=502,
        ) from exc

    if resp.status_code == 404:
        raise TikTokServiceError(
            f"TikTok user @{clean_handle} not found. Please check spelling.",
            status_code=404,
        )
    if resp.status_code in (401, 402):
        logger.error(
            "ScrapeCreators profile HTTP %s for @%s | body=%s",
            resp.status_code,
            clean_handle,
            (resp.text or "")[:300],
        )
        raise TikTokServiceError(
            "TikTok verification service is temporarily unavailable (provider auth/credits).",
            status_code=503,
        )
    if resp.status_code == 429:
        raise TikTokServiceError(
            "TikTok verification service is temporarily busy. Please try again in 30 seconds.",
            status_code=429,
        )
    if resp.status_code != 200:
        logger.warning(
            "ScrapeCreators profile HTTP %s for @%s | body=%s",
            resp.status_code,
            clean_handle,
            (resp.text or "")[:300],
        )
        raise TikTokServiceError(
            "TikTok verification service is temporarily unavailable. Please try again shortly.",
            status_code=502,
        )

    try:
        data = resp.json()
    except Exception as exc:
        raise TikTokServiceError("Invalid response from TikTok provider.", status_code=502) from exc

    if not isinstance(data, dict):
        raise TikTokServiceError(f"TikTok user @{clean_handle} not found. Please check spelling.", status_code=404)

    user_info = data.get("userInfo") if isinstance(data.get("userInfo"), dict) else data
    user = user_info.get("user") if isinstance(user_info.get("user"), dict) else {}
    stats = user_info.get("stats") if isinstance(user_info.get("stats"), dict) else (
        data.get("stats") if isinstance(data.get("stats"), dict) else {}
    )

    tt_uid = str(user.get("id") or user.get("uid") or "").strip()
    uname = str(user.get("uniqueId") or user.get("unique_id") or clean_handle).strip().lstrip("@").lower()
    if not tt_uid and not user:
        raise TikTokServiceError(
            f"TikTok user @{clean_handle} not found. Please check spelling.",
            status_code=404,
        )

    return {
        "tiktok_user_id": tt_uid,
        "sec_uid": str(user.get("secUid") or user.get("sec_uid") or ""),
        "username": uname or clean_handle,
        "nickname": str(user.get("nickname") or uname or clean_handle),
        "bio": str(user.get("signature") or ""),
        "is_private": bool(user.get("privateAccount", False)),
        "verified": bool(user.get("verified", False)),
        "create_time": user.get("createTime"),
        "follower_count": int(stats.get("followerCount") or 0),
        "following_count": int(stats.get("followingCount") or 0),
        "video_count": int(stats.get("videoCount") or 0),
        "heart_count": int(stats.get("heartCount") or stats.get("heart") or 0),
    }


# =====================================================================
# 3. Start & Verify TikTok Bio-Code Bind (15-Min Redis Session)
# =====================================================================
async def start_tiktok_connect(
    db: Database, user_id: int, raw_username: str
) -> dict[str, Any]:
    enabled = (await db.get_setting("tt_tasks_enabled", "true")).lower() == "true"
    if not enabled:
        raise TikTokServiceError("TikTok tasks are currently disabled.", status_code=403)

    username = normalize_tiktok_username(raw_username)
    ttl_sec = int(await db.get_setting("social_bind_ttl_seconds", "900") or 900)
    sess = await rls.get_or_create_bind_session(
        db, "tiktok", user_id, username=username, ttl_seconds=ttl_sec
    )
    return {
        "code": sess["code"],
        "username": sess.get("username") or username,
        "expires_in": sess["expires_in_seconds"],
        "expires_in_seconds": sess["expires_in_seconds"],
        "is_existing": sess.get("is_existing", False),
    }


async def verify_tiktok_bind(
    db: Database,
    user_id: int,
    raw_handle: Optional[str] = None,
) -> dict[str, Any]:
    lock_key = f"lock:ttverify:{user_id}"
    if not await db.acquire_lock(lock_key, ttl=10):
        raise TikTokServiceError(
            "Verification already in progress. Please wait a few seconds.",
            status_code=429,
        )

    try:
        cd_rem = await rls.get_bind_verify_cooldown(db, "tiktok", user_id)
        if cd_rem > 0:
            raise TikTokServiceError(
                f"Please wait {cd_rem}s before retrying TikTok verification.",
                status_code=429,
                extra={"error": "rate_limited", "retry_after_seconds": cd_rem},
            )

        sess = await rls.get_bind_session(db, "tiktok", user_id)
        if not sess or not sess.get("code"):
            raise TikTokServiceError(
                "No active TikTok verification code found or it expired. Please generate a new code.",
                status_code=400,
            )

        handle_input = (raw_handle or sess.get("username") or "").strip()
        if not handle_input:
            raise TikTokServiceError("Please enter your TikTok username.", status_code=400)

        username = normalize_tiktok_username(handle_input)
        code = str(sess["code"])
        api_key = await _get_scrapecreators_api_key(db)
        cd_sec = int(await db.get_setting("social_bind_verify_cooldown_seconds", "60") or 60)

        try:
            profile = await fetch_tiktok_profile(api_key, username)
        except TikTokServiceError as exc:
            if exc.status_code in (400, 404):
                fail_info = await rls.record_bind_verify_failure(db, "tiktok", user_id, cd_sec)
                exc.extra["retry_after_seconds"] = fail_info["retry_after_seconds"]
            raise

        if profile["is_private"]:
            fail_info = await rls.record_bind_verify_failure(db, "tiktok", user_id, cd_sec)
            raise TikTokServiceError(
                "Your TikTok profile must be Public to connect.",
                status_code=400,
                extra={"retry_after_seconds": fail_info["retry_after_seconds"]},
            )

        if code.lower() not in (profile["bio"] or "").lower():
            fail_info = await rls.record_bind_verify_failure(db, "tiktok", user_id, cd_sec)
            raise TikTokServiceError(
                f"Code {code} not found in @{profile['username']}'s TikTok bio yet. Save your bio and retry after cooldown.",
                status_code=400,
                extra={"retry_after_seconds": fail_info["retry_after_seconds"]},
            )

        min_followers = int(await db.get_setting("tiktok_min_followers", "0") or 0)
        if min_followers > 0 and profile["follower_count"] < min_followers:
            fail_info = await rls.record_bind_verify_failure(db, "tiktok", user_id, cd_sec)
            raise TikTokServiceError(
                f"Your TikTok account needs at least {min_followers} followers (you have {profile['follower_count']}).",
                status_code=400,
                extra={"retry_after_seconds": fail_info["retry_after_seconds"]},
            )

        if not profile["tiktok_user_id"]:
            raise TikTokServiceError(
                f"Could not resolve permanent TikTok ID for @{username}. Please try again shortly.",
                status_code=502,
            )

        existing_owner = await db.get_tiktok_account_owner(profile["tiktok_user_id"])
        if existing_owner is not None and existing_owner != user_id:
            raise TikTokServiceError(
                "This TikTok account is already linked to another user.",
                status_code=409,
            )

        from antifraud_service import CONFLICT_IDENTITY_ERROR, check_and_lock_identity

        lock_ok, _conflict_owner = await check_and_lock_identity(
            db, user_id, "tiktok_account", profile["username"]
        )
        if not lock_ok:
            raise TikTokServiceError(CONFLICT_IDENTITY_ERROR, status_code=409)

        saved_row = await db.upsert_user_tiktok_account(
            user_id=user_id,
            tt_user_id=profile["tiktok_user_id"],
            tt_sec_uid=profile["sec_uid"],
            tt_username=profile["username"],
            display_name=profile["nickname"],
            followers_count=profile["follower_count"],
            following_count=profile["following_count"],
            likes_count=profile["heart_count"],
            video_count=profile["video_count"],
            is_private=profile["is_private"],
        )
        await rls.clear_bind_session(db, "tiktok", user_id)

        interval_days = await _get_sync_interval_days(db)
        serialized = serialize_tiktok_account(saved_row, sync_interval_days=interval_days)
        assert serialized is not None

        await publish_user_event(user_id, "tiktok_account_updated", serialized)
        return serialized
    finally:
        await db.release_lock(lock_key)


async def verify_tiktok_connect(
    db: Database,
    user_id: int,
    provider: Any = None,
) -> dict[str, Any]:
    """Backward-compatible wrapper around verify_tiktok_bind."""
    return await verify_tiktok_bind(db, user_id, raw_handle=None)


# =====================================================================
# 4. 7-Day Profile Sync & Automatic Freshness Check
# =====================================================================
async def sync_tiktok_account(
    db: Database,
    user_id: int,
    *,
    enforce_cooldown: bool = True,
    provider: Any = None,
) -> dict[str, Any]:
    row = await db.get_user_tiktok_account(user_id)
    if not row:
        raise TikTokServiceError(
            "No TikTok account is linked yet. Connect your TikTok account first.",
            status_code=404,
        )

    interval_days = await _get_sync_interval_days(db)
    last_synced = _to_utc(row.get("last_synced_at")) or datetime.now(timezone.utc)
    next_sync = last_synced + timedelta(days=interval_days)
    now_utc = datetime.now(timezone.utc)

    if enforce_cooldown and now_utc < next_sync:
        raise TikTokServiceError(
            f"Your TikTok profile can be synced once every {interval_days} days.",
            status_code=429,
            extra={"next_sync_at": _iso_utc(next_sync)},
        )

    lock_key = f"lock:ttsync:{user_id}"
    if not await db.acquire_lock(lock_key, ttl=10):
        raise TikTokServiceError(
            "Profile sync already in progress. Please wait a moment.",
            status_code=429,
        )

    try:
        api_key = await _get_scrapecreators_api_key(db)
        profile = await fetch_tiktok_profile(api_key, row["tt_username"])

        updated_row = await db.update_user_tiktok_sync(
            user_id=user_id,
            tt_username=profile["username"],
            tt_sec_uid=profile["sec_uid"],
            display_name=profile["nickname"],
            followers_count=profile["follower_count"],
            following_count=profile["following_count"],
            likes_count=profile["heart_count"],
            video_count=profile["video_count"],
            is_private=profile["is_private"],
        )
        serialized = serialize_tiktok_account(
            updated_row or row, sync_interval_days=interval_days
        )
        assert serialized is not None

        await publish_user_event(user_id, "tiktok_account_updated", serialized)
        return serialized
    finally:
        await db.release_lock(lock_key)


async def ensure_fresh_tiktok_profile(
    db: Database,
    user_id: int,
    provider: Any = None,
) -> Optional[dict[str, Any]]:
    row = await db.get_user_tiktok_account(user_id)
    if not row:
        return None

    interval_days = await _get_sync_interval_days(db)
    last_synced = _to_utc(row.get("last_synced_at"))
    now_utc = datetime.now(timezone.utc)

    if last_synced is None or (now_utc - last_synced) >= timedelta(days=interval_days):
        try:
            return await sync_tiktok_account(db, user_id, enforce_cooldown=False)
        except TikTokServiceError as exc:
            logger.warning(
                "Auto-sync of stale TikTok profile failed for user %s (%s); using cached row.",
                user_id,
                exc.message,
            )

    return serialize_tiktok_account(row, sync_interval_days=interval_days)


# =====================================================================
# 5. Follow & Comment Task Verification via ScrapeCreators (max 2 pages)
# =====================================================================
TT_TASK_TYPE_LABELS: dict[str, str] = {
    "tt_follow": "Follow TikTok Account",
    "tt_comment": "Comment on TikTok Video",
    "tt_like": "Like TikTok Video",
}


def check_tiktok_task_eligibility(
    tt_account: Optional[dict[str, Any]], task: dict[str, Any]
) -> dict[str, Any]:
    platform = (task.get("platform") or "telegram").lower()
    if platform != "tiktok":
        return {"eligible": True, "reasons": []}

    if not tt_account:
        return {"eligible": False, "reasons": ["Connect your TikTok account first"]}

    reasons: list[str] = []
    min_followers = int(task.get("min_followers") or 0)
    min_likes = int(task.get("min_likes") or 0)
    min_videos = int(task.get("min_videos") or 0)

    followers = int(tt_account.get("followers_count") or 0)
    likes = int(tt_account.get("likes_count") or 0)
    videos = int(tt_account.get("video_count") or 0)

    if min_followers > 0 and followers < min_followers:
        reasons.append(f"Requires at least {min_followers} TikTok followers (you have {followers})")
    if min_likes > 0 and likes < min_likes:
        reasons.append(f"Requires at least {min_likes} TikTok likes (you have {likes})")
    if min_videos > 0 and videos < min_videos:
        reasons.append(f"Requires at least {min_videos} TikTok videos (you have {videos})")

    return {"eligible": len(reasons) == 0, "reasons": reasons}


async def verify_tiktok_follow_task(
    api_key: str,
    worker_handle: str,
    target_handle: str,
    worker_user_id: Optional[str] = None,
) -> tuple[bool, str]:
    key = (api_key or "").strip()
    if not key:
        raise TikTokServiceError(
            "TikTok verification service is temporarily unavailable (provider auth/credits).",
            status_code=503,
        )
    clean_worker = _clean_handle(worker_handle)
    clean_target = _clean_handle(target_handle)
    if not clean_worker or not clean_target:
        return False, "Missing TikTok handle for follow verification."

    url = f"{SCRAPECREATORS_BASE_URL}/v1/tiktok/user/following"
    cursor: Optional[str] = None
    total_seen = 0
    private_msg = (
        "Could not read your TikTok Following list. Make sure your TikTok Privacy -> "
        "Following List is set to 'Everyone' and try again after the cooldown."
    )

    async with httpx.AsyncClient(timeout=_TIMEOUT) as client:
        for page_idx in range(2):  # Cap at max_pages = 2 to protect credits
            params: dict[str, Any] = {"handle": clean_worker}
            if worker_user_id:
                params["user_id"] = str(worker_user_id)
            if cursor:
                params["cursor"] = cursor
                params["max_cursor"] = cursor

            try:
                resp = await client.get(url, headers=_headers(key), params=params)
            except httpx.RequestError as exc:
                logger.warning("ScrapeCreators following network error: %s", type(exc).__name__)
                raise TikTokServiceError(
                    "Could not reach TikTok verification service right now. Please try again shortly.",
                    status_code=502,
                ) from exc

            if resp.status_code in (401, 402):
                logger.error("ScrapeCreators following HTTP %s", resp.status_code)
                raise TikTokServiceError(
                    "TikTok verification service is temporarily unavailable (provider auth/credits).",
                    status_code=503,
                )
            if resp.status_code == 403:
                return False, private_msg
            if resp.status_code != 200:
                logger.warning("ScrapeCreators following HTTP %s", resp.status_code)
                break

            try:
                data = resp.json()
            except Exception:
                break

            entries = []
            if isinstance(data, dict):
                entries = (
                    data.get("userList")
                    or data.get("followings")
                    or data.get("users")
                    or []
                )
            elif isinstance(data, list):
                entries = data

            if not isinstance(entries, list) or not entries:
                if page_idx == 0 and total_seen == 0:
                    return False, private_msg
                break

            total_seen += len(entries)
            for item in entries:
                if not isinstance(item, dict):
                    continue
                u = item.get("user") if isinstance(item.get("user"), dict) else item
                uname = str(
                    u.get("uniqueId") or u.get("unique_id") or u.get("username") or ""
                ).strip().lstrip("@").lower()
                if uname == clean_target:
                    return True, ""

            if not isinstance(data, dict):
                break
            has_more = data.get("hasMore") if data.get("hasMore") is not None else data.get("has_more")
            next_cursor = data.get("cursor") or data.get("maxCursor") or data.get("max_cursor") or data.get("min_time")
            if not has_more or not next_cursor or str(next_cursor) == str(cursor):
                break
            cursor = str(next_cursor)

    return (
        False,
        f"Follow not detected yet for @{clean_worker}. Make sure you followed @{clean_target} "
        f"and your Following List is set to 'Everyone'.",
    )


async def verify_tiktok_comment_task(
    api_key: str,
    video_url: str,
    worker_handle: str,
    worker_user_id: Optional[str] = None,
    required_keyword: Optional[str] = None,
) -> tuple[bool, str]:
    key = (api_key or "").strip()
    if not key:
        raise TikTokServiceError(
            "TikTok verification service is temporarily unavailable (provider auth/credits).",
            status_code=503,
        )
    clean_url = (video_url or "").strip()
    clean_worker = _clean_handle(worker_handle)
    kw_l = (required_keyword or "").strip().lower()
    if not clean_url or not clean_worker:
        return False, "Missing TikTok video URL or username for comment verification."

    url = f"{SCRAPECREATORS_BASE_URL}/v1/tiktok/video/comments"
    cursor: Optional[str] = None

    async with httpx.AsyncClient(timeout=_TIMEOUT) as client:
        for _ in range(2):  # Cap at max_pages = 2 to protect credits
            params: dict[str, Any] = {"url": clean_url, "trim": "true"}
            if cursor:
                params["cursor"] = cursor

            try:
                resp = await client.get(url, headers=_headers(key), params=params)
            except httpx.RequestError as exc:
                logger.warning("ScrapeCreators comments network error: %s", type(exc).__name__)
                raise TikTokServiceError(
                    "Could not reach TikTok verification service right now. Please try again shortly.",
                    status_code=502,
                ) from exc

            if resp.status_code in (401, 402):
                logger.error("ScrapeCreators comments HTTP %s", resp.status_code)
                raise TikTokServiceError(
                    "TikTok verification service is temporarily unavailable (provider auth/credits).",
                    status_code=503,
                )
            if resp.status_code != 200:
                logger.warning("ScrapeCreators comments HTTP %s", resp.status_code)
                break

            try:
                data = resp.json()
            except Exception:
                break

            comments = []
            if isinstance(data, dict):
                comments = data.get("comments") or data.get("items") or []
            elif isinstance(data, list):
                comments = data

            if not isinstance(comments, list) or not comments:
                break

            for c in comments:
                if not isinstance(c, dict):
                    continue
                cu = c.get("user") if isinstance(c.get("user"), dict) else {}
                cu_uname = str(
                    cu.get("unique_id") or cu.get("uniqueId") or cu.get("username") or ""
                ).strip().lstrip("@").lower()
                cu_uid = str(cu.get("uid") or cu.get("id") or "")
                matched_user = (cu_uname == clean_worker) or (
                    bool(worker_user_id) and cu_uid == str(worker_user_id)
                )
                if matched_user:
                    if kw_l:
                        txt = str(c.get("text") or "").lower()
                        if kw_l not in txt:
                            continue
                    return True, ""

            if not isinstance(data, dict):
                break
            has_more = data.get("hasMore") if data.get("hasMore") is not None else data.get("has_more")
            next_cursor = data.get("cursor")
            if not has_more or not next_cursor or str(next_cursor) == str(cursor):
                break
            cursor = str(next_cursor)

    return (
        False,
        f"Comment not detected yet for @{clean_worker}"
        + (f" containing '{required_keyword}'" if required_keyword else "")
        + ". Please post your comment and try again after the cooldown.",
    )


async def verify_tiktok_task_action(
    tt_account: dict[str, Any],
    task: dict[str, Any],
    provider: Any = None,
    db: Optional[Database] = None,
    api_key: Optional[str] = None,
) -> tuple[bool, str]:
    """
    Verify a TikTok task action live via ScrapeCreators API.
    Returns (verified: bool, failure_message: str).
    """
    key = (api_key or "").strip()
    if not key and db is not None:
        key = await _get_scrapecreators_api_key(db)
    if not key:
        key = os.getenv("SCRAPECREATORS_API_KEY", "").strip()

    tt_username = str(tt_account["tt_username"]).lstrip("@").lower()
    tt_user_id = str(tt_account.get("tt_user_id") or "") or None
    task_type = (task.get("task_type") or "tt_follow").lower()

    if task_type == "tt_follow":
        target_handle = str(
            task.get("target_tt_handle") or task.get("invite_link") or ""
        ).strip()
        if not target_handle:
            raise TikTokServiceError("This TikTok task is missing a target handle.", status_code=400)
        return await verify_tiktok_follow_task(
            api_key=key,
            worker_handle=tt_username,
            target_handle=target_handle,
            worker_user_id=tt_user_id,
        )

    if task_type == "tt_comment":
        video_url = str(task.get("invite_link") or "").strip()
        if not video_url and task.get("target_tt_video_id"):
            video_url = f"https://www.tiktok.com/@tiktok/video/{task['target_tt_video_id']}"
        if not video_url:
            raise TikTokServiceError("This TikTok task is missing a target video URL.", status_code=400)
        return await verify_tiktok_comment_task(
            api_key=key,
            video_url=video_url,
            worker_handle=tt_username,
            worker_user_id=tt_user_id,
            required_keyword=task.get("ig_required_keyword"),
        )

    raise TikTokServiceError(
        f"Unsupported TikTok task type '{task_type}'. Supported types: Follow and Comment.",
        status_code=400,
    )
