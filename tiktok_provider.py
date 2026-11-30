import asyncio
import json
import logging
import os
import re
from dataclasses import dataclass
from typing import Any, Optional

import httpx

from config import config

logger = logging.getLogger(__name__)


# ------------------------------------------------------------------
# Normalized Models & Exceptions
# ------------------------------------------------------------------
@dataclass(slots=True)
class TikTokProfile:
    tt_user_id: str
    sec_uid: str
    username: str
    display_name: str
    bio: str
    followers_count: int
    following_count: int
    likes_count: int
    video_count: int
    is_private: bool = False


class TikTokProviderError(Exception):
    """Base error raised by the TikTok data provider."""


class TikTokAccountNotFoundError(TikTokProviderError):
    """Raised when a TikTok handle or user ID does not exist or is unavailable."""


class TikTokPrivateAccountError(TikTokProviderError):
    """Raised when a TikTok account or its liked videos list is private/restricted."""


class TikTokRateLimitError(TikTokProviderError):
    """Raised when an upstream TikTok data source returns rate limiting."""


# ------------------------------------------------------------------
# Parsing & Matching Helpers
# ------------------------------------------------------------------
_VIDEO_ID_RE = re.compile(
    r"tiktok\.com/(?:@[^/?#\s]+/)?(?:video|photo)/(\d+)",
    re.IGNORECASE,
)
_NUMERIC_ID_RE = re.compile(r"^\d{10,25}$")
_PRIVATE_LIKE_STATUS_CODES = {10221, 10222, 10223, 2149, 2065}


def _clean_handle(username: str) -> str:
    return (username or "").strip().lstrip("@").lower()


def _safe_int(val: Any, default: int = 0) -> int:
    if val is None:
        return default
    try:
        return int(val)
    except (TypeError, ValueError):
        return default


def _extract_user_pair(entry: Any) -> tuple[str, str]:
    """
    Extract (uid, lowercase_username) from a TikTok mobile or web user entry.
    Handles flat dicts (`uid`, `unique_id`, `id`, `uniqueId`) and nested `{"user": {...}}`.
    """
    if not isinstance(entry, dict):
        return "", ""
    node = entry.get("user") if isinstance(entry.get("user"), dict) else entry
    uid = str(
        node.get("uid")
        or node.get("id")
        or node.get("user_id")
        or entry.get("uid")
        or ""
    ).strip()
    uname = _clean_handle(
        node.get("unique_id")
        or node.get("uniqueId")
        or node.get("username")
        or entry.get("unique_id")
        or ""
    )
    return uid, uname


def _matches_user(
    entry_uid: str,
    entry_username: str,
    target_uid: str,
    target_username: str,
) -> bool:
    if target_uid and entry_uid and entry_uid == target_uid:
        return True
    if target_username and entry_username and entry_username == target_username:
        return True
    return False


def _is_private_liked_response(resp: dict[str, Any]) -> bool:
    """Detect TikTok API error envelopes indicating a user's liked list is private."""
    status_code = _safe_int(
        resp.get("status_code") if resp.get("status_code") is not None else resp.get("statusCode"),
        default=0,
    )
    if status_code in _PRIVATE_LIKE_STATUS_CODES:
        return True

    msg = str(
        resp.get("status_msg")
        or resp.get("statusMsg")
        or resp.get("message")
        or ""
    ).lower()
    if any(tok in msg for tok in ("private", "hidden", "permission", "denied", "not allowed", "secret")):
        return True
    return False


# ------------------------------------------------------------------
# Hybrid TikTok Provider (socially + tiktok-private-api)
# ------------------------------------------------------------------
class HybridTikTokProvider:
    """
    Async TikTok provider combining:
      1. `socially` (fast, authless public profile lookup)
      2. `tiktok-private-api` (`tiktokflow.TikTokAPI`) for private API endpoints
         (follower/following lists, video comments, liked videos, and profile fallback/enrichment).

    All synchronous SDK calls are executed via `asyncio.to_thread(...)` so
    FastAPI and Aiogram event loops are never blocked.
    """

    def __init__(
        self,
        api_key: Optional[str] = None,
        device_json: Optional[str] = None,
        profile_source: Optional[str] = None,
        timeout: float = 20.0,
    ) -> None:
        self.api_key = (
            api_key if api_key is not None else config.tiktok_api_key
        ).strip()
        self.device_json = (
            device_json if device_json is not None else config.tiktok_device_json
        ).strip()
        self.profile_source = (
            profile_source if profile_source is not None else config.tiktok_profile_source
        ).strip().lower() or "socially"
        self.timeout = timeout
        self._private_api: Any = None

    def _load_device(self) -> Any:
        if not self.device_json:
            return None
        try:
            from tiktokflow.android.device import Device

            raw = self.device_json
            if raw.startswith("{"):
                data = json.loads(raw)
                if isinstance(data, dict):
                    return Device.from_dict(data)
            elif os.path.isfile(raw):
                return Device.load(raw)
            else:
                logger.warning(
                    "TIKTOK_DEVICE_JSON path '%s' does not exist; using default Device.",
                    raw,
                )
        except Exception as exc:
            logger.warning("Failed to load TIKTOK_DEVICE_JSON (%s); using default Device.", exc)
        return None

    def _get_private_api(self) -> Any:
        """Lazily initialize `tiktokflow.TikTokAPI` (trial mode if TIKTOK_API_KEY is empty)."""
        if self._private_api is not None:
            return self._private_api

        try:
            from tiktokflow import TikTokAPI
        except ImportError as exc:
            raise TikTokProviderError(
                "tiktok-private-api is not installed. Run `pip install tiktok-private-api`."
            ) from exc

        device = self._load_device()
        # Verified against tiktokflow 0.4.5: TikTokAPI(api_key: str, *, device=None, timeout=30.0)
        # Passing api_key="" omits the X-API-Key header in RemoteSigner (trial mode).
        self._private_api = TikTokAPI(
            api_key=self.api_key or "",
            device=device,
            timeout=self.timeout,
        )
        return self._private_api

    @staticmethod
    def _map_tiktokflow_error(exc: Exception, context: str = "TikTok API") -> TikTokProviderError:
        try:
            from tiktokflow import AuthError, InvalidRequest, RateLimitError, ServerError, TikTokError
        except ImportError:
            return TikTokProviderError(f"{context} error: {exc}")

        msg = str(exc)
        lower = msg.lower()
        if isinstance(exc, RateLimitError) or "429" in lower or "rate limit" in lower:
            return TikTokRateLimitError(f"{context} rate limited: {msg}")
        if "not found" in lower or "doesn't exist" in lower or "404" in lower:
            return TikTokAccountNotFoundError(msg)
        if "private" in lower or "secret" in lower:
            return TikTokPrivateAccountError(msg)
        if isinstance(exc, (AuthError, InvalidRequest, ServerError, TikTokError)):
            return TikTokProviderError(f"{context} error: {msg}")
        return TikTokProviderError(f"{context} error: {msg}")

    # --------------------------------------------------------------
    # Internal Sync Helpers (invoked inside asyncio.to_thread)
    # --------------------------------------------------------------
    def _lookup_profile_socially_sync(self, handle: str) -> TikTokProfile:
        try:
            import socially
            from socially import PlatformError, RateLimited, RequestError, SociallyError, UserNotFound
        except ImportError as exc:
            raise TikTokProviderError(
                "socially is not installed. Run `pip install socially`."
            ) from exc

        try:
            user_obj = socially.lookup("tiktok", handle)
        except UserNotFound as exc:
            raise TikTokAccountNotFoundError(
                f"TikTok account @{handle} was not found."
            ) from exc
        except RateLimited as exc:
            raise TikTokRateLimitError(
                f"TikTok profile lookup rate limited: {exc}"
            ) from exc
        except (RequestError, PlatformError, SociallyError) as exc:
            raise TikTokProviderError(f"socially TikTok error: {exc}") from exc
        except Exception as exc:
            raise TikTokProviderError(f"socially unexpected error: {exc}") from exc

        raw = user_obj.raw if isinstance(getattr(user_obj, "raw", None), dict) else {}
        raw_user = raw.get("user") if isinstance(raw.get("user"), dict) else {}
        raw_stats = (
            raw.get("stats")
            or raw.get("statsV2")
            or {}
        )
        if not isinstance(raw_stats, dict):
            raw_stats = {}

        tt_user_id = str(
            user_obj.id or raw_user.get("id") or raw_user.get("uid") or ""
        ).strip()
        sec_uid = str(
            raw_user.get("secUid") or raw_user.get("sec_uid") or ""
        ).strip()
        username = _clean_handle(
            user_obj.username or raw_user.get("uniqueId") or handle
        )
        display_name = str(
            user_obj.display_name or raw_user.get("nickname") or username
        )
        bio = str(
            user_obj.bio
            if user_obj.bio is not None
            else (raw_user.get("signature") or "")
        )
        followers = _safe_int(
            user_obj.followers
            if user_obj.followers is not None
            else raw_stats.get("followerCount")
        )
        following = _safe_int(
            user_obj.following
            if user_obj.following is not None
            else raw_stats.get("followingCount")
        )
        likes = _safe_int(
            user_obj.likes
            if user_obj.likes is not None
            else (raw_stats.get("heartCount") or raw_stats.get("heart"))
        )
        videos = _safe_int(
            user_obj.posts
            if user_obj.posts is not None
            else raw_stats.get("videoCount")
        )
        is_private = (
            bool(user_obj.protected)
            if user_obj.protected is not None
            else bool(raw_user.get("privateAccount", False))
        )

        return TikTokProfile(
            tt_user_id=tt_user_id,
            sec_uid=sec_uid,
            username=username,
            display_name=display_name,
            bio=bio,
            followers_count=followers,
            following_count=following,
            likes_count=likes,
            video_count=videos,
            is_private=is_private,
        )

    def _lookup_profile_private_api_sync(
        self,
        *,
        username: str = "",
        user_id: str = "",
        sec_user_id: str = "",
    ) -> TikTokProfile:
        api = self._get_private_api()
        try:
            resp = api.user.info(
                username=username,
                user_id=user_id,
                sec_user_id=sec_user_id,
                web_fallback=True,
            )
        except Exception as exc:
            raise self._map_tiktokflow_error(exc, "TikTok private API user.info") from exc

        if not isinstance(resp, dict) or not resp:
            raise TikTokAccountNotFoundError(
                f"TikTok account @{username or user_id} was not found."
            )

        user_node = resp.get("user") if isinstance(resp.get("user"), dict) else resp
        stats_node = resp.get("stats") if isinstance(resp.get("stats"), dict) else {}

        tt_user_id = str(
            user_node.get("uid") or user_node.get("id") or user_id or ""
        ).strip()
        sec_uid = str(
            user_node.get("sec_uid")
            or user_node.get("secUid")
            or sec_user_id
            or ""
        ).strip()
        resolved_username = _clean_handle(
            user_node.get("unique_id")
            or user_node.get("uniqueId")
            or username
            or ""
        )
        if not tt_user_id or not resolved_username:
            raise TikTokAccountNotFoundError(
                f"TikTok account @{username or user_id} could not be resolved."
            )

        display_name = str(
            user_node.get("nickname") or resolved_username
        )
        bio = str(user_node.get("signature") or "")
        followers = _safe_int(
            user_node.get("follower_count")
            if user_node.get("follower_count") is not None
            else stats_node.get("followerCount")
        )
        following = _safe_int(
            user_node.get("following_count")
            if user_node.get("following_count") is not None
            else stats_node.get("followingCount")
        )
        likes = _safe_int(
            user_node.get("total_favorited")
            if user_node.get("total_favorited") is not None
            else (stats_node.get("heartCount") or stats_node.get("heart"))
        )
        videos = _safe_int(
            user_node.get("aweme_count")
            if user_node.get("aweme_count") is not None
            else stats_node.get("videoCount")
        )
        is_private = bool(
            user_node.get("secret")
            or user_node.get("privateAccount")
            or user_node.get("is_private")
            or False
        )

        return TikTokProfile(
            tt_user_id=tt_user_id,
            sec_uid=sec_uid,
            username=resolved_username,
            display_name=display_name,
            bio=bio,
            followers_count=followers,
            following_count=following,
            likes_count=likes,
            video_count=videos,
            is_private=is_private,
        )

    # --------------------------------------------------------------
    # Public Async API
    # --------------------------------------------------------------
    async def get_user_profile(self, username: str) -> TikTokProfile:
        """
        Fetch a normalized TikTokProfile.
        - When TIKTOK_PROFILE_SOURCE == "socially" (default): uses `socially`
          first, with automatic fallback/enrichment from `tiktok-private-api`
          if `socially` fails, rate-limits, or omits `tt_user_id`/`sec_uid`.
        - When TIKTOK_PROFILE_SOURCE == "tiktok_private_api": uses
          `tiktok-private-api` directly.
        """
        handle = _clean_handle(username)
        if not handle:
            raise TikTokAccountNotFoundError("Empty TikTok username.")

        if self.profile_source == "tiktok_private_api":
            return await asyncio.to_thread(
                self._lookup_profile_private_api_sync, username=handle
            )

        socially_profile: Optional[TikTokProfile] = None
        socially_err: Optional[Exception] = None
        try:
            socially_profile = await asyncio.to_thread(
                self._lookup_profile_socially_sync, handle
            )
        except Exception as exc:
            socially_err = exc
            logger.info(
                "socially lookup for @%s failed (%s); falling back to tiktok-private-api.",
                handle,
                exc,
            )

        if socially_profile and socially_profile.tt_user_id and socially_profile.sec_uid:
            return socially_profile

        # Fallback or enrichment via tiktok-private-api
        try:
            private_profile = await asyncio.to_thread(
                self._lookup_profile_private_api_sync,
                username=handle,
                user_id=socially_profile.tt_user_id if socially_profile else "",
                sec_user_id=socially_profile.sec_uid if socially_profile else "",
            )
            if socially_profile is None:
                return private_profile

            # Merge: fill missing tt_user_id / sec_uid / bio from private API while preserving fresh stats
            return TikTokProfile(
                tt_user_id=socially_profile.tt_user_id or private_profile.tt_user_id,
                sec_uid=socially_profile.sec_uid or private_profile.sec_uid,
                username=socially_profile.username or private_profile.username,
                display_name=socially_profile.display_name or private_profile.display_name,
                bio=socially_profile.bio if socially_profile.bio else private_profile.bio,
                followers_count=socially_profile.followers_count or private_profile.followers_count,
                following_count=socially_profile.following_count or private_profile.following_count,
                likes_count=socially_profile.likes_count or private_profile.likes_count,
                video_count=socially_profile.video_count or private_profile.video_count,
                is_private=socially_profile.is_private or private_profile.is_private,
            )
        except Exception as private_err:
            if socially_profile and socially_profile.tt_user_id:
                logger.warning(
                    "tiktok-private-api enrichment failed for @%s (%s); returning socially profile without sec_uid.",
                    handle,
                    private_err,
                )
                return socially_profile
            if isinstance(private_err, TikTokProviderError):
                raise private_err
            if isinstance(socially_err, TikTokProviderError):
                raise socially_err
            raise TikTokProviderError(
                f"Failed to fetch TikTok profile @{handle}: {private_err}"
            ) from private_err

    def _scan_followers_sync(
        self,
        target_uid: str,
        target_sec_uid: str,
        user_uid: str,
        user_username: str,
        max_pages: int = 3,
    ) -> bool:
        api = self._get_private_api()
        max_time = 0
        offset = 0
        count = 50

        for _ in range(max_pages):
            try:
                resp = api.user.follower_list(
                    target_uid,
                    max_time=max_time,
                    count=count,
                    offset=offset,
                    sec_user_id=target_sec_uid,
                    web_fallback=True,
                )
            except Exception as exc:
                raise self._map_tiktokflow_error(exc, "TikTok follower_list") from exc

            if not isinstance(resp, dict) or resp.get("_empty"):
                break

            entries = (
                resp.get("followers")
                or resp.get("userList")
                or resp.get("user_list")
                or []
            )
            if not isinstance(entries, list) or not entries:
                break

            for entry in entries:
                e_uid, e_uname = _extract_user_pair(entry)
                if _matches_user(e_uid, e_uname, user_uid, user_username):
                    return True

            has_more = bool(resp.get("has_more") or resp.get("hasMore"))
            if not has_more:
                break

            next_cursor = _safe_int(
                resp.get("min_time")
                or resp.get("maxCursor")
                or resp.get("cursor")
                or 0
            )
            if next_cursor and next_cursor != max_time:
                max_time = next_cursor
            else:
                offset += len(entries)

        return False

    def _scan_following_sync(
        self,
        user_uid: str,
        user_sec_uid: str,
        target_uid: str,
        target_username: str,
        max_pages: int = 3,
    ) -> bool:
        api = self._get_private_api()
        max_time = 0
        offset = 0
        count = 50

        for _ in range(max_pages):
            try:
                resp = api.user.following_list(
                    user_uid,
                    max_time=max_time,
                    count=count,
                    offset=offset,
                    sec_user_id=user_sec_uid,
                    web_fallback=True,
                )
            except Exception as exc:
                raise self._map_tiktokflow_error(exc, "TikTok following_list") from exc

            if not isinstance(resp, dict) or resp.get("_empty"):
                break

            entries = (
                resp.get("followings")
                or resp.get("userList")
                or resp.get("user_list")
                or []
            )
            if not isinstance(entries, list) or not entries:
                break

            for entry in entries:
                e_uid, e_uname = _extract_user_pair(entry)
                if _matches_user(e_uid, e_uname, target_uid, target_username):
                    return True

            has_more = bool(resp.get("has_more") or resp.get("hasMore"))
            if not has_more:
                break

            next_cursor = _safe_int(
                resp.get("min_time")
                or resp.get("maxCursor")
                or resp.get("cursor")
                or 0
            )
            if next_cursor and next_cursor != max_time:
                max_time = next_cursor
            else:
                offset += len(entries)

        return False

    async def check_following(
        self,
        user_account: dict[str, Any],
        target_username: str,
        target_user_id: Optional[str] = None,
        target_sec_uid: Optional[str] = None,
    ) -> bool:
        """
        Verify whether `user_account` follows `target_username`:
        - Strategy 1: Scan target's latest followers (up to 3 pages / ~150 newest followers).
        - Strategy 2: Fallback to scanning the user's own following list (up to 3 pages).
        """
        user_uid = str(user_account.get("tt_user_id") or "").strip()
        user_sec = str(user_account.get("tt_sec_uid") or "").strip()
        user_uname = _clean_handle(user_account.get("tt_username") or "")
        tgt_uname = _clean_handle(target_username)
        tgt_uid = str(target_user_id or "").strip()
        tgt_sec = str(target_sec_uid or "").strip()

        if not tgt_uname and not tgt_uid:
            return False

        # Resolve target UID/secUid if missing so Strategy 1 can query target's followers
        if (not tgt_uid or not tgt_sec) and tgt_uname:
            try:
                tgt_profile = await self.get_user_profile(tgt_uname)
                tgt_uid = tgt_uid or tgt_profile.tt_user_id
                tgt_sec = tgt_sec or tgt_profile.sec_uid
                tgt_uname = tgt_uname or tgt_profile.username
            except TikTokProviderError as exc:
                logger.warning(
                    "Could not resolve target TikTok profile @%s for follow check: %s",
                    tgt_uname,
                    exc,
                )

        # Strategy 1: Check target's latest followers (fastest for recent follows)
        if tgt_uid or tgt_sec:
            try:
                found = await asyncio.to_thread(
                    self._scan_followers_sync,
                    tgt_uid,
                    tgt_sec,
                    user_uid,
                    user_uname,
                    3,
                )
                if found:
                    return True
            except TikTokRateLimitError:
                raise
            except TikTokProviderError as exc:
                logger.info(
                    "Strategy 1 follower_list check failed for target @%s (%s); trying Strategy 2.",
                    tgt_uname,
                    exc,
                )

        # Strategy 2: Fallback to user's own following list
        if user_uid or user_sec:
            return await asyncio.to_thread(
                self._scan_following_sync,
                user_uid,
                user_sec,
                tgt_uid,
                tgt_uname,
                3,
            )

        return False

    def _scan_video_comments_sync(
        self,
        video_id: str,
        user_uid: str,
        user_username: str,
        max_pages: int = 3,
    ) -> bool:
        api = self._get_private_api()
        cursor = 0
        count = 50

        for _ in range(max_pages):
            try:
                resp = api.comment.list(
                    video_id,
                    cursor=cursor,
                    count=count,
                    web_fallback=True,
                )
            except Exception as exc:
                raise self._map_tiktokflow_error(exc, "TikTok comment.list") from exc

            if not isinstance(resp, dict) or resp.get("_empty"):
                break

            comments = resp.get("comments") or []
            if not isinstance(comments, list) or not comments:
                break

            for comment in comments:
                if not isinstance(comment, dict):
                    continue
                author = comment.get("user") if isinstance(comment.get("user"), dict) else {}
                c_uid, c_uname = _extract_user_pair(author)
                if _matches_user(c_uid, c_uname, user_uid, user_username):
                    return True

            has_more = bool(resp.get("has_more") or resp.get("hasMore"))
            if not has_more:
                break

            next_cursor = _safe_int(resp.get("cursor"), default=0)
            if next_cursor and next_cursor != cursor:
                cursor = next_cursor
            else:
                cursor += len(comments)

        return False

    async def check_video_comment(
        self, user_account: dict[str, Any], video_id: str
    ) -> bool:
        """
        Fetch latest comments on `video_id` (up to 3 pages) via `tiktok-private-api`
        and match comment author `uid` / `unique_id` against `user_account`.
        """
        vid = str(video_id or "").strip()
        user_uid = str(user_account.get("tt_user_id") or "").strip()
        user_uname = _clean_handle(user_account.get("tt_username") or "")
        if not vid or (not user_uid and not user_uname):
            return False

        return await asyncio.to_thread(
            self._scan_video_comments_sync,
            vid,
            user_uid,
            user_uname,
            3,
        )

    def _scan_video_likes_sync(
        self,
        user_uid: str,
        user_sec_uid: str,
        video_id: str,
        is_private_account: bool,
        max_pages: int = 3,
    ) -> bool:
        api = self._get_private_api()
        cursor = 0
        count = 35

        for page_idx in range(max_pages):
            try:
                resp = api.video.favorites(
                    user_id=user_uid,
                    sec_user_id=user_sec_uid,
                    max_cursor=cursor,
                    count=count,
                    web_fallback=True,
                )
            except Exception as exc:
                mapped = self._map_tiktokflow_error(exc, "TikTok video.favorites")
                if isinstance(mapped, TikTokPrivateAccountError):
                    raise TikTokPrivateAccountError(
                        "Your TikTok Liked Videos list is private. Set it to Public in TikTok Privacy settings to verify Like tasks."
                    ) from exc
                raise mapped from exc

            if not isinstance(resp, dict):
                break

            if _is_private_liked_response(resp):
                raise TikTokPrivateAccountError(
                    "Your TikTok Liked Videos list is private. Set it to Public in TikTok Privacy settings to verify Like tasks."
                )

            items = (
                resp.get("aweme_list")
                or resp.get("itemList")
                or []
            )
            if not isinstance(items, list) or not items:
                if page_idx == 0 and (is_private_account or resp.get("_empty")):
                    raise TikTokPrivateAccountError(
                        "Your TikTok Liked Videos list is private. Set it to Public in TikTok Privacy settings to verify Like tasks."
                    )
                break

            for item in items:
                if not isinstance(item, dict):
                    continue
                item_id = str(
                    item.get("aweme_id") or item.get("id") or ""
                ).strip()
                if item_id == video_id:
                    return True

            has_more = bool(resp.get("has_more") or resp.get("hasMore"))
            if not has_more:
                break

            next_cursor = _safe_int(
                resp.get("max_cursor") or resp.get("cursor") or 0
            )
            if next_cursor and next_cursor != cursor:
                cursor = next_cursor
            else:
                break

        return False

    async def check_video_like(
        self, user_account: dict[str, Any], video_id: str
    ) -> bool:
        """
        Check whether `video_id` is in the user's recent liked videos list.
        Raises `TikTokPrivateAccountError` if the user's Liked Videos list is private.
        """
        vid = str(video_id or "").strip()
        user_uid = str(user_account.get("tt_user_id") or "").strip()
        user_sec = str(user_account.get("tt_sec_uid") or "").strip()
        is_private = bool(user_account.get("is_private", False))
        if not vid or (not user_uid and not user_sec):
            return False

        return await asyncio.to_thread(
            self._scan_video_likes_sync,
            user_uid,
            user_sec,
            vid,
            is_private,
            3,
        )

    async def resolve_video_id(self, url: str) -> str:
        """
        Extract numeric TikTok `video_id` from full URLs (`tiktok.com/@user/video/123`,
        `tiktok.com/@user/photo/123`) or short redirect links (`vm.tiktok.com/...`,
        `vt.tiktok.com/...`, `tiktok.com/t/...`).
        """
        raw = (url or "").strip()
        if not raw:
            raise TikTokProviderError("Empty TikTok video URL.")

        if _NUMERIC_ID_RE.match(raw):
            return raw

        direct = _VIDEO_ID_RE.search(raw)
        if direct:
            return direct.group(1)

        target_url = raw if raw.startswith(("http://", "https://")) else f"https://{raw}"
        headers = {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/131.0.0.0 Safari/537.36"
            ),
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        }
        try:
            async with httpx.AsyncClient(
                follow_redirects=True,
                timeout=self.timeout,
                headers=headers,
            ) as client:
                resp = await client.get(target_url)
                final_url = str(resp.url)
        except httpx.HTTPError as exc:
            raise TikTokProviderError(
                f"Could not resolve TikTok short link: {exc}"
            ) from exc

        match = _VIDEO_ID_RE.search(final_url)
        if match:
            return match.group(1)

        raise TikTokProviderError(
            f"Could not extract a numeric TikTok video ID from URL: {raw}"
        )


# ------------------------------------------------------------------
# Provider Singleton Factory
# ------------------------------------------------------------------
_tiktok_provider_instance: Optional[HybridTikTokProvider] = None


def get_tiktok_provider() -> HybridTikTokProvider:
    global _tiktok_provider_instance
    if _tiktok_provider_instance is None:
        _tiktok_provider_instance = HybridTikTokProvider()
    return _tiktok_provider_instance
