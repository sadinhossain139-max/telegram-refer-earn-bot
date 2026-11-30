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


TT_CACHED_DEVICE_KEY = "tt:cached_device_json"
_REHYDRATION_SCRIPT_RE = re.compile(
    r'<script[^>]+id=["\']__UNIVERSAL_DATA_FOR_REHYDRATION__["\'][^>]*>(.*?)</script>',
    re.IGNORECASE | re.DOTALL,
)
_WEB_NOT_FOUND_STATUS_CODES = {10221, 10202}
_BUSY_ERROR_MSG = (
    "TikTok verification service is temporarily busy. Please try again in 30 seconds."
)


# ------------------------------------------------------------------
# Hybrid TikTok Provider (socially + web rehydration + tiktok-private-api)
# ------------------------------------------------------------------
class HybridTikTokProvider:
    """
    Async TikTok provider combining:
      1. `socially` (fast, authless public profile lookup)
      2. Direct TikTok Web Rehydration HTML parser (`__UNIVERSAL_DATA_FOR_REHYDRATION__`)
      3. `tiktok-private-api` (`tiktokflow.TikTokAPI`) with Redis-cached auto-registered
         device for mobile search/info, follower/following lists, video comments, and likes.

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
        self._device_init_lock: Optional[asyncio.Lock] = None

    def _get_init_lock(self) -> asyncio.Lock:
        if self._device_init_lock is None:
            self._device_init_lock = asyncio.Lock()
        return self._device_init_lock

    @staticmethod
    def _parse_device_json(raw: str, source_label: str) -> Any:
        if not raw:
            return None
        try:
            from tiktokflow.android.device import Device

            text = raw.strip()
            if text.startswith("{"):
                data = json.loads(text)
                if isinstance(data, dict):
                    return Device.from_dict(data)
            elif os.path.isfile(text):
                return Device.load(text)
            else:
                logger.warning(
                    "%s path '%s' does not exist; ignoring.",
                    source_label,
                    text,
                )
        except Exception as exc:
            logger.warning("Failed to load %s (%s); ignoring.", source_label, exc)
        return None

    def _register_device_sync(self) -> Any:
        from tiktokflow import DEFAULT_SIGNING_SERVER, SIGNING_SERVER_ENV
        from tiktokflow.android.register import register_device
        from tiktokflow.android.remote_signer import RemoteSigner

        signing_server = os.environ.get(SIGNING_SERVER_ENV) or DEFAULT_SIGNING_SERVER
        signer = RemoteSigner(
            signing_server,
            self.api_key,
            timeout=min(self.timeout, 10.0),
        )
        return register_device(
            signer=signer,
            timeout=self.timeout,
            persist_cookies=True,
        )

    async def _ensure_private_api(self) -> Any:
        """
        Lazily initialize `tiktokflow.TikTokAPI`:
          1. Load device from `TIKTOK_DEVICE_JSON` env var if provided.
          2. Else check Redis key `tt:cached_device_json`.
          3. If neither exists and `TIKTOK_API_KEY` is set, auto-register a device
             once via `register_device(...)` and persist it in Redis (no expiry).
        """
        if self._private_api is not None:
            return self._private_api

        async with self._get_init_lock():
            if self._private_api is not None:
                return self._private_api

            try:
                from tiktokflow import TikTokAPI
            except ImportError as exc:
                raise TikTokProviderError(
                    "tiktok-private-api is not installed. Run `pip install tiktok-private-api`."
                ) from exc

            from realtime import get_realtime_redis

            redis = get_realtime_redis()
            device: Any = None

            # 1. Explicit TIKTOK_DEVICE_JSON env var
            if self.device_json:
                device = self._parse_device_json(self.device_json, "TIKTOK_DEVICE_JSON")

            # 2. Cached device JSON in Redis
            if device is None and redis is not None:
                try:
                    cached_raw = await redis.get(TT_CACHED_DEVICE_KEY)
                    if cached_raw:
                        device = self._parse_device_json(
                            str(cached_raw), f"Redis:{TT_CACHED_DEVICE_KEY}"
                        )
                        if device is not None:
                            logger.info(
                                "Loaded cached tiktokflow Device from Redis (device_id=%s).",
                                getattr(device, "device_id", ""),
                            )
                except Exception as exc:
                    logger.warning(
                        "Failed reading cached TikTok device from Redis (%s).", exc
                    )

            # 3. Auto-register once if TIKTOK_API_KEY is configured
            if device is None and self.api_key:
                try:
                    logger.info(
                        "No cached TikTok device found; auto-registering tiktokflow Device..."
                    )
                    device = await asyncio.to_thread(self._register_device_sync)
                    logger.info(
                        "Auto-registered tiktokflow Device successfully (device_id=%s, install_id=%s).",
                        getattr(device, "device_id", ""),
                        getattr(device, "install_id", ""),
                    )
                    if redis is not None:
                        try:
                            device_payload = json.dumps(
                                device.to_dict(), separators=(",", ":")
                            )
                            await redis.set(TT_CACHED_DEVICE_KEY, device_payload)
                            logger.info(
                                "Saved auto-registered tiktokflow Device to Redis (%s).",
                                TT_CACHED_DEVICE_KEY,
                            )
                        except Exception as cache_exc:
                            logger.warning(
                                "Failed saving TikTok device to Redis (%s).", cache_exc
                            )
                except Exception as reg_exc:
                    logger.warning(
                        "Auto-registration of tiktokflow Device failed (%s); falling back to default Device.",
                        reg_exc,
                    )
                    device = None

            # Verified against tiktokflow 0.4.5: TikTokAPI(api_key: str, *, device=None, timeout=30.0)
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
        if "private" in lower or "secret" in lower:
            return TikTokPrivateAccountError(msg)
        if isinstance(exc, (AuthError, InvalidRequest, ServerError, TikTokError)):
            return TikTokProviderError(f"{context} error: {msg}")
        return TikTokProviderError(f"{context} error: {msg}")

    # --------------------------------------------------------------
    # Layer 1: socially (sync, invoked inside asyncio.to_thread)
    # --------------------------------------------------------------
    def _lookup_profile_socially_sync(self, handle: str) -> TikTokProfile:
        try:
            import socially
        except ImportError as exc:
            raise TikTokProviderError(
                "socially is not installed. Run `pip install socially`."
            ) from exc

        try:
            user_obj = socially.lookup("tiktok", handle)
        except Exception as exc:
            raise TikTokProviderError(
                f"socially lookup error ({type(exc).__name__}): {exc}"
            ) from exc

        raw = user_obj.raw if isinstance(getattr(user_obj, "raw", None), dict) else {}
        raw_user = raw.get("user") if isinstance(raw.get("user"), dict) else {}
        raw_stats = raw.get("stats") or raw.get("statsV2") or {}
        if not isinstance(raw_stats, dict):
            raw_stats = {}

        tt_user_id = str(
            getattr(user_obj, "id", None)
            or raw_user.get("id")
            or raw_user.get("uid")
            or ""
        ).strip()
        resolved_username = _clean_handle(
            getattr(user_obj, "username", None)
            or raw_user.get("uniqueId")
            or raw_user.get("unique_id")
            or ""
        )
        if not tt_user_id or not resolved_username:
            raise TikTokProviderError(
                f"socially returned incomplete profile (id={tt_user_id!r}, username={resolved_username!r})"
            )

        sec_uid = str(
            raw_user.get("secUid") or raw_user.get("sec_uid") or ""
        ).strip()
        display_name = str(
            getattr(user_obj, "display_name", None)
            or raw_user.get("nickname")
            or resolved_username
        )
        bio = str(
            user_obj.bio
            if getattr(user_obj, "bio", None) is not None
            else (raw_user.get("signature") or "")
        )
        followers = _safe_int(
            user_obj.followers
            if getattr(user_obj, "followers", None) is not None
            else raw_stats.get("followerCount")
        )
        following = _safe_int(
            user_obj.following
            if getattr(user_obj, "following", None) is not None
            else raw_stats.get("followingCount")
        )
        likes = _safe_int(
            user_obj.likes
            if getattr(user_obj, "likes", None) is not None
            else (raw_stats.get("heartCount") or raw_stats.get("heart"))
        )
        videos = _safe_int(
            user_obj.posts
            if getattr(user_obj, "posts", None) is not None
            else raw_stats.get("videoCount")
        )
        is_private = (
            bool(user_obj.protected)
            if getattr(user_obj, "protected", None) is not None
            else bool(raw_user.get("privateAccount", False))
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
    # Layer 2: Direct Web Rehydration Parser (async httpx)
    # --------------------------------------------------------------
    async def _lookup_profile_web_rehydration(self, handle: str) -> TikTokProfile:
        url = f"https://www.tiktok.com/@{handle}"
        headers = {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/134.0.0.0 Safari/537.36"
            ),
            "Accept": (
                "text/html,application/xhtml+xml,application/xml;q=0.9,"
                "image/avif,image/webp,*/*;q=0.8"
            ),
            "Accept-Language": "en-US,en;q=0.9",
            "Sec-Fetch-Dest": "document",
            "Sec-Fetch-Mode": "navigate",
            "Sec-Fetch-Site": "none",
            "Upgrade-Insecure-Requests": "1",
        }

        try:
            async with httpx.AsyncClient(
                follow_redirects=True,
                timeout=12.0,
                headers=headers,
            ) as client:
                resp = await client.get(url)
        except httpx.HTTPError as exc:
            raise TikTokProviderError(f"web rehydration HTTP error: {exc}") from exc

        html = resp.text or ""
        if "_wafchallengeid" in html.lower() or resp.status_code in (403, 429, 503):
            raise TikTokProviderError(
                f"web rehydration blocked/WAF (http={resp.status_code}, len={len(html)})"
            )

        match = _REHYDRATION_SCRIPT_RE.search(html)
        if not match:
            raise TikTokProviderError(
                f"web rehydration missing __UNIVERSAL_DATA_FOR_REHYDRATION__ script (http={resp.status_code}, len={len(html)})"
            )

        try:
            data = json.loads(match.group(1))
        except json.JSONDecodeError as exc:
            raise TikTokProviderError(
                f"web rehydration JSON decode error: {exc}"
            ) from exc

        default_scope = data.get("__DEFAULT_SCOPE__")
        if not isinstance(default_scope, dict):
            raise TikTokProviderError("web rehydration missing __DEFAULT_SCOPE__")

        user_detail = default_scope.get("webapp.user-detail")
        if not isinstance(user_detail, dict):
            raise TikTokProviderError("web rehydration missing webapp.user-detail")

        status_code = _safe_int(user_detail.get("statusCode"), default=0)
        if status_code in _WEB_NOT_FOUND_STATUS_CODES:
            raise TikTokAccountNotFoundError(
                f"TikTok account @{handle} was not found."
            )

        user_info = user_detail.get("userInfo")
        if not isinstance(user_info, dict):
            status_msg = user_detail.get("statusMsg") or ""
            raise TikTokProviderError(
                f"web rehydration missing userInfo (statusCode={status_code}, statusMsg={status_msg!r})"
            )

        user_node = user_info.get("user")
        if not isinstance(user_node, dict):
            raise TikTokProviderError(
                f"web rehydration missing userInfo.user (statusCode={status_code})"
            )

        stats_node = user_info.get("stats") or user_info.get("statsV2") or {}
        if not isinstance(stats_node, dict):
            stats_node = {}

        tt_user_id = str(
            user_node.get("id") or user_node.get("uid") or ""
        ).strip()
        resolved_username = _clean_handle(
            user_node.get("uniqueId") or user_node.get("unique_id") or ""
        )
        if not tt_user_id or not resolved_username:
            raise TikTokProviderError(
                f"web rehydration returned incomplete user (id={tt_user_id!r}, uniqueId={resolved_username!r}, statusCode={status_code})"
            )

        sec_uid = str(
            user_node.get("secUid") or user_node.get("sec_uid") or ""
        ).strip()
        display_name = str(user_node.get("nickname") or resolved_username)
        bio = str(user_node.get("signature") or "")
        is_private = bool(user_node.get("privateAccount", False))
        followers = _safe_int(stats_node.get("followerCount"))
        following = _safe_int(stats_node.get("followingCount"))
        likes = _safe_int(
            stats_node.get("heartCount")
            if stats_node.get("heartCount") is not None
            else stats_node.get("heart")
        )
        videos = _safe_int(stats_node.get("videoCount"))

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
    # Layer 3: tiktokflow Mobile Search + User Info (sync in thread)
    # --------------------------------------------------------------
    @staticmethod
    def _extract_search_user_candidates(resp: dict[str, Any]) -> list[dict[str, Any]]:
        """Collect all user-info dicts from tiktokflow search.users() / search.general() / user_suggestions()."""
        candidates: list[dict[str, Any]] = []

        def _append_node(node: Any) -> None:
            if not isinstance(node, dict):
                return
            if isinstance(node.get("user_info"), dict):
                candidates.append(node["user_info"])
            elif isinstance(node.get("user"), dict):
                candidates.append(node["user"])
            elif node.get("unique_id") or node.get("uniqueId") or node.get("uid"):
                candidates.append(node)

        for item in resp.get("data") or []:
            if not isinstance(item, dict):
                continue
            for entry in item.get("user_list") or []:
                _append_node(entry)
            aweme = item.get("aweme_info")
            if isinstance(aweme, dict) and isinstance(aweme.get("author"), dict):
                candidates.append(aweme["author"])

        for entry in resp.get("user_list") or []:
            _append_node(entry)

        for entry in resp.get("sug_list") or []:
            if not isinstance(entry, dict):
                continue
            _append_node(entry)
            extra = entry.get("extra_info")
            if isinstance(extra, dict):
                _append_node(extra)

        return candidates

    @staticmethod
    def _build_profile_from_mobile_nodes(
        primary: dict[str, Any],
        fallback: Optional[dict[str, Any]] = None,
        stats_node: Optional[dict[str, Any]] = None,
    ) -> TikTokProfile:
        fb = fallback or {}
        st = stats_node or {}

        tt_user_id = str(
            primary.get("uid")
            or primary.get("id")
            or fb.get("uid")
            or fb.get("id")
            or ""
        ).strip()
        sec_uid = str(
            primary.get("sec_uid")
            or primary.get("secUid")
            or fb.get("sec_uid")
            or fb.get("secUid")
            or ""
        ).strip()
        resolved_username = _clean_handle(
            primary.get("unique_id")
            or primary.get("uniqueId")
            or fb.get("unique_id")
            or fb.get("uniqueId")
            or ""
        )
        display_name = str(
            primary.get("nickname")
            or fb.get("nickname")
            or resolved_username
        )
        bio = str(
            primary.get("signature")
            if primary.get("signature") is not None
            else (fb.get("signature") or "")
        )
        followers = _safe_int(
            primary.get("follower_count")
            if primary.get("follower_count") is not None
            else (
                st.get("followerCount")
                if st.get("followerCount") is not None
                else fb.get("follower_count")
            )
        )
        following = _safe_int(
            primary.get("following_count")
            if primary.get("following_count") is not None
            else (
                st.get("followingCount")
                if st.get("followingCount") is not None
                else fb.get("following_count")
            )
        )
        likes = _safe_int(
            primary.get("total_favorited")
            if primary.get("total_favorited") is not None
            else (
                st.get("heartCount")
                if st.get("heartCount") is not None
                else (
                    st.get("heart")
                    if st.get("heart") is not None
                    else fb.get("total_favorited")
                )
            )
        )
        videos = _safe_int(
            primary.get("aweme_count")
            if primary.get("aweme_count") is not None
            else (
                st.get("videoCount")
                if st.get("videoCount") is not None
                else fb.get("aweme_count")
            )
        )
        is_private = bool(
            primary.get("secret")
            or primary.get("privateAccount")
            or primary.get("is_private")
            or fb.get("secret")
            or fb.get("privateAccount")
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

    def _lookup_profile_mobile_search_sync(self, api: Any, handle: str) -> TikTokProfile:
        try:
            search_resp = api.search.users(handle, count=10)
        except Exception as exc:
            raise self._map_tiktokflow_error(exc, "TikTok mobile search.users") from exc

        if not isinstance(search_resp, dict) or not search_resp or search_resp.get("_empty"):
            raise TikTokProviderError(
                f"TikTok mobile search returned empty response for @{handle}: {search_resp!r}"
            )

        status_code = search_resp.get("status_code")
        if status_code is not None and _safe_int(status_code, default=-1) != 0:
            raise TikTokProviderError(
                f"TikTok mobile search error (status_code={status_code}, "
                f"status_msg={search_resp.get('status_msg')!r})"
            )

        has_valid_container = any(
            k in search_resp for k in ("data", "user_list", "sug_list")
        )
        if not has_valid_container:
            raise TikTokProviderError(
                f"TikTok mobile search returned unexpected payload keys: {list(search_resp.keys())}"
            )

        candidates = self._extract_search_user_candidates(search_resp)
        matched: Optional[dict[str, Any]] = None
        for cand in candidates:
            cand_uname = _clean_handle(
                cand.get("unique_id") or cand.get("uniqueId") or ""
            )
            if cand_uname == handle:
                matched = cand
                break

        if matched is None:
            # Mobile search succeeded cleanly with status_code == 0 and no exact match
            raise TikTokAccountNotFoundError(
                f"TikTok account @{handle} was not found."
            )

        matched_uid = str(matched.get("uid") or matched.get("id") or "").strip()
        matched_sec_uid = str(
            matched.get("sec_uid") or matched.get("secUid") or ""
        ).strip()

        info_resp: dict[str, Any] = {}
        if matched_uid or matched_sec_uid:
            try:
                raw_info = api.user.info(
                    user_id=matched_uid,
                    sec_user_id=matched_sec_uid,
                    web_fallback=False,
                )
                if isinstance(raw_info, dict) and not raw_info.get("_empty"):
                    info_resp = raw_info
            except Exception as exc:
                logger.warning(
                    "Layer 3 user.info enrichment failed for @%s (uid=%s): %s",
                    handle,
                    matched_uid,
                    exc,
                )

        user_node = (
            info_resp.get("user")
            if isinstance(info_resp.get("user"), dict)
            else (info_resp if info_resp else matched)
        )
        stats_node = (
            info_resp.get("stats") if isinstance(info_resp.get("stats"), dict) else {}
        )

        profile = self._build_profile_from_mobile_nodes(
            primary=user_node,
            fallback=matched,
            stats_node=stats_node,
        )
        if not profile.tt_user_id or not profile.username:
            raise TikTokProviderError(
                f"TikTok mobile profile incomplete for @{handle} (uid={profile.tt_user_id!r})"
            )
        return profile

    # --------------------------------------------------------------
    # Public Async API
    # --------------------------------------------------------------
    async def get_user_profile(self, username: str) -> TikTokProfile:
        """
        3-Layer TikTok profile lookup chain:
          - Layer 1: `socially` (authless)
          - Layer 2: Direct Web Rehydration HTML parser (`__UNIVERSAL_DATA_FOR_REHYDRATION__`)
          - Layer 3: `tiktokflow` Mobile Search (`api.search.users`) + `api.user.info`

        Raises `TikTokAccountNotFoundError` ONLY when TikTok explicitly confirms the
        account does not exist (statusCode 10221/10202) OR Layer 3 mobile search
        succeeds cleanly with zero exact `unique_id` match.
        Otherwise raises `TikTokProviderError` with a user-friendly busy message.
        """
        handle = _clean_handle(username)
        if not handle:
            raise TikTokAccountNotFoundError("Empty TikTok username.")

        layer_errors: list[str] = []

        # Layer 1: socially (skipped only if profile_source == "tiktok_private_api")
        if self.profile_source != "tiktok_private_api":
            try:
                profile = await asyncio.to_thread(
                    self._lookup_profile_socially_sync, handle
                )
                if profile.tt_user_id and profile.username:
                    return profile
                msg = f"incomplete profile (id={profile.tt_user_id!r}, username={profile.username!r})"
                layer_errors.append(f"L1(socially): {msg}")
                logger.warning(
                    "TikTok Layer 1 (socially) incomplete for @%s: %s; trying Layer 2.",
                    handle,
                    msg,
                )
            except Exception as exc:
                layer_errors.append(f"L1(socially): {exc}")
                logger.warning(
                    "TikTok Layer 1 (socially) failed for @%s: %s; trying Layer 2.",
                    handle,
                    exc,
                )

            # Layer 2: Direct Web Rehydration Parser
            try:
                profile = await self._lookup_profile_web_rehydration(handle)
                if profile.tt_user_id and profile.username:
                    return profile
                msg = f"incomplete profile (id={profile.tt_user_id!r}, username={profile.username!r})"
                layer_errors.append(f"L2(web): {msg}")
                logger.warning(
                    "TikTok Layer 2 (web rehydration) incomplete for @%s: %s; trying Layer 3.",
                    handle,
                    msg,
                )
            except TikTokAccountNotFoundError:
                logger.info(
                    "TikTok Layer 2 (web rehydration) explicitly confirmed @%s does not exist.",
                    handle,
                )
                raise
            except Exception as exc:
                layer_errors.append(f"L2(web): {exc}")
                logger.warning(
                    "TikTok Layer 2 (web rehydration) failed for @%s: %s; trying Layer 3.",
                    handle,
                    exc,
                )

        # Layer 3: tiktok-private-api / tiktokflow Mobile Search + Info
        try:
            api = await self._ensure_private_api()
            profile = await asyncio.to_thread(
                self._lookup_profile_mobile_search_sync, api, handle
            )
            if profile.tt_user_id and profile.username:
                return profile
            layer_errors.append("L3(mobile): incomplete profile")
            logger.warning(
                "TikTok Layer 3 (mobile search+info) returned incomplete profile for @%s.",
                handle,
            )
        except TikTokAccountNotFoundError:
            logger.info(
                "TikTok Layer 3 (mobile search) succeeded with no exact match for @%s.",
                handle,
            )
            raise
        except Exception as exc:
            layer_errors.append(f"L3(mobile): {exc}")
            logger.warning(
                "TikTok Layer 3 (mobile search+info) failed for @%s: %s",
                handle,
                exc,
            )

        logger.error(
            "All TikTok profile lookup layers failed for @%s | %s",
            handle,
            " | ".join(layer_errors),
        )
        raise TikTokProviderError(_BUSY_ERROR_MSG)

    def _scan_followers_sync(
        self,
        api: Any,
        target_uid: str,
        target_sec_uid: str,
        user_uid: str,
        user_username: str,
        max_pages: int = 3,
    ) -> bool:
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
        api: Any,
        user_uid: str,
        user_sec_uid: str,
        target_uid: str,
        target_username: str,
        max_pages: int = 3,
    ) -> bool:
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

        api = await self._ensure_private_api()

        # Strategy 1: Check target's latest followers (fastest for recent follows)
        if tgt_uid or tgt_sec:
            try:
                found = await asyncio.to_thread(
                    self._scan_followers_sync,
                    api,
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
                api,
                user_uid,
                user_sec,
                tgt_uid,
                tgt_uname,
                3,
            )

        return False

    def _scan_video_comments_sync(
        self,
        api: Any,
        video_id: str,
        user_uid: str,
        user_username: str,
        max_pages: int = 3,
    ) -> bool:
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

        api = await self._ensure_private_api()
        return await asyncio.to_thread(
            self._scan_video_comments_sync,
            api,
            vid,
            user_uid,
            user_uname,
            3,
        )

    def _scan_video_likes_sync(
        self,
        api: Any,
        user_uid: str,
        user_sec_uid: str,
        video_id: str,
        is_private_account: bool,
        max_pages: int = 3,
    ) -> bool:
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

        api = await self._ensure_private_api()
        return await asyncio.to_thread(
            self._scan_video_likes_sync,
            api,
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
