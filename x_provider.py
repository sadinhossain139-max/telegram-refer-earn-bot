import asyncio
import inspect
import logging
from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Any, Optional

import httpx

from config import config

logger = logging.getLogger(__name__)


# ------------------------------------------------------------------
# Normalized Models & Exceptions
# ------------------------------------------------------------------
@dataclass(slots=True)
class XProfile:
    x_user_id: str
    username: str
    display_name: str
    bio: str
    followers_count: int
    following_count: int
    created_at: Optional[datetime]


class XProviderError(Exception):
    """Base error raised by any X (Twitter) data provider."""


class XAccountNotFoundError(XProviderError):
    """Raised when an X handle or user ID does not exist or is suspended."""


class XRateLimitError(XProviderError):
    """Raised when the upstream X provider returns HTTP 429 / rate limit."""


# ------------------------------------------------------------------
# Parsing Helpers
# ------------------------------------------------------------------
def _clean_handle(username: str) -> str:
    return (username or "").strip().lstrip("@").lower()


def _parse_x_datetime(raw: Any) -> Optional[datetime]:
    if not raw:
        return None
    if isinstance(raw, datetime):
        return raw if raw.tzinfo is not None else raw.replace(tzinfo=timezone.utc)
    if isinstance(raw, (int, float)):
        try:
            ts = float(raw)
            if ts > 1e12:  # milliseconds
                ts /= 1000.0
            return datetime.fromtimestamp(ts, tz=timezone.utc)
        except Exception:
            return None

    s = str(raw).strip()
    if not s:
        return None

    # ISO-8601 (e.g. "2020-05-12T18:20:00Z" or "+00:00")
    try:
        iso = s[:-1] + "+00:00" if s.endswith("Z") else s
        dt = datetime.fromisoformat(iso)
        return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)
    except Exception:
        pass

    # Classic Twitter RFC 2822 (e.g. "Wed Oct 10 20:19:24 +0000 2018")
    try:
        dt = parsedate_to_datetime(s)
        return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)
    except Exception:
        return None


def _safe_int(val: Any, default: int = 0) -> int:
    try:
        return int(val)
    except (TypeError, ValueError):
        return default


def _extract_tweet_id(obj: Any) -> Optional[str]:
    if obj is None:
        return None
    if isinstance(obj, (str, int)):
        s = str(obj).strip()
        return s or None
    if isinstance(obj, dict):
        for key in ("id", "id_str", "rest_id", "tweet_id", "tweetId"):
            val = obj.get(key)
            if val is not None and str(val).strip():
                return str(val).strip()
    for attr in ("id", "id_str", "rest_id", "tweet_id"):
        val = getattr(obj, attr, None)
        if val is not None and str(val).strip():
            return str(val).strip()
    return None


# ------------------------------------------------------------------
# Abstract Provider Interface
# ------------------------------------------------------------------
class BaseXProvider(ABC):
    @abstractmethod
    async def get_user_profile(self, username: str) -> XProfile:
        raise NotImplementedError

    @abstractmethod
    async def get_profiles_batch(self, x_user_ids: list[str]) -> list[XProfile]:
        raise NotImplementedError

    @abstractmethod
    async def check_following(self, source_username: str, target_username: str) -> bool:
        raise NotImplementedError

    @abstractmethod
    async def check_tweet_action(
        self, user_username: str, target_tweet_id: str, action_type: str
    ) -> bool:
        raise NotImplementedError


# ------------------------------------------------------------------
# Provider A: TwitterAPI.io (Primary HTTP Provider)
# ------------------------------------------------------------------
class TwitterApiIoProvider(BaseXProvider):
    """
    Async client for https://api.twitterapi.io/twitter using httpx.AsyncClient.
    """

    def __init__(
        self,
        api_key: Optional[str] = None,
        base_url: Optional[str] = None,
        timeout: float = 15.0,
    ) -> None:
        self.api_key = (api_key if api_key is not None else config.x_api_key).strip()
        self.base_url = (
            base_url if base_url is not None else config.x_api_base_url
        ).strip().rstrip("/")
        self.timeout = timeout

    def _build_client(self) -> httpx.AsyncClient:
        if not self.api_key:
            raise XProviderError("X_API_KEY is not configured for twitterapi_io provider.")
        return httpx.AsyncClient(
            base_url=self.base_url,
            headers={
                "X-API-Key": self.api_key,
                "Accept": "application/json",
            },
            timeout=self.timeout,
        )

    async def _get(self, path: str, params: dict[str, Any]) -> dict[str, Any]:
        try:
            async with self._build_client() as client:
                resp = await client.get(path, params=params)
        except httpx.TimeoutException as exc:
            raise XProviderError(f"X API request timed out: {exc}") from exc
        except httpx.HTTPError as exc:
            raise XProviderError(f"X API network error: {exc}") from exc

        if resp.status_code == 429:
            raise XRateLimitError("X API rate limit exceeded. Please try again shortly.")
        if resp.status_code == 404:
            raise XAccountNotFoundError("X account not found.")
        if resp.status_code >= 400:
            raise XProviderError(
                f"X API returned HTTP {resp.status_code}: {resp.text[:200]}"
            )

        try:
            data = resp.json()
        except Exception as exc:
            raise XProviderError("X API returned invalid JSON.") from exc

        if isinstance(data, dict) and str(data.get("status", "")).lower() == "error":
            msg = str(data.get("msg") or data.get("message") or "Unknown X API error")
            if "not found" in msg.lower() or "unavailable" in msg.lower():
                raise XAccountNotFoundError(msg)
            if "rate limit" in msg.lower():
                raise XRateLimitError(msg)
            raise XProviderError(msg)

        return data if isinstance(data, dict) else {"data": data}

    @staticmethod
    def _parse_profile_dict(raw: dict[str, Any]) -> XProfile:
        x_user_id = str(
            raw.get("id") or raw.get("rest_id") or raw.get("userId") or ""
        ).strip()
        username = _clean_handle(
            raw.get("userName") or raw.get("username") or raw.get("screen_name") or ""
        )
        if not x_user_id or not username:
            raise XAccountNotFoundError("X profile payload is missing user id or username.")

        bio_raw = raw.get("description")
        if bio_raw is None:
            bio_raw = raw.get("bio")
        if bio_raw is None and isinstance(raw.get("profile_bio"), dict):
            bio_raw = raw["profile_bio"].get("description")

        return XProfile(
            x_user_id=x_user_id,
            username=username,
            display_name=str(raw.get("name") or username),
            bio=str(bio_raw or ""),
            followers_count=_safe_int(
                raw.get("followers")
                if raw.get("followers") is not None
                else raw.get("followersCount", raw.get("followers_count", 0))
            ),
            following_count=_safe_int(
                raw.get("following")
                if raw.get("following") is not None
                else raw.get("followingCount", raw.get("friends_count", 0))
            ),
            created_at=_parse_x_datetime(
                raw.get("createdAt") or raw.get("created_at")
            ),
        )

    async def get_user_profile(self, username: str) -> XProfile:
        handle = _clean_handle(username)
        if not handle:
            raise XAccountNotFoundError("Empty X username.")

        payload = await self._get("/user/info", {"userName": handle})
        raw = payload.get("data") if isinstance(payload.get("data"), dict) else payload
        if not isinstance(raw, dict) or raw.get("unavailable"):
            raise XAccountNotFoundError(f"X account @{handle} was not found or is suspended.")
        return self._parse_profile_dict(raw)

    async def get_profiles_batch(self, x_user_ids: list[str]) -> list[XProfile]:
        cleaned = [str(uid).strip() for uid in x_user_ids if str(uid).strip()]
        if not cleaned:
            return []

        profiles: list[XProfile] = []
        # Process in chunks of 100 to respect API query limits
        for i in range(0, len(cleaned), 100):
            chunk = cleaned[i : i + 100]
            payload = await self._get(
                "/user/batch_info_by_ids",
                {"userIds": ",".join(chunk)},
            )
            users_list = (
                payload.get("users")
                or (
                    payload.get("data", {}).get("users")
                    if isinstance(payload.get("data"), dict)
                    else None
                )
                or (payload.get("data") if isinstance(payload.get("data"), list) else [])
            )
            if not isinstance(users_list, list):
                continue
            for item in users_list:
                if isinstance(item, dict) and not item.get("unavailable"):
                    try:
                        profiles.append(self._parse_profile_dict(item))
                    except XProviderError:
                        continue
        return profiles

    async def check_following(self, source_username: str, target_username: str) -> bool:
        src = _clean_handle(source_username)
        tgt = _clean_handle(target_username)
        if not src or not tgt:
            return False

        payload = await self._get(
            "/user/check_follow_relationship",
            {"source_user_name": src, "target_user_name": tgt},
        )
        data = payload.get("data") if isinstance(payload.get("data"), dict) else payload
        return bool(data.get("following", False))

    async def check_tweet_action(
        self, user_username: str, target_tweet_id: str, action_type: str
    ) -> bool:
        handle = _clean_handle(user_username)
        target_id = str(target_tweet_id or "").strip()
        action = (action_type or "").strip().lower()
        if not handle or not target_id:
            return False

        payload = await self._get(
            "/user/last_tweets",
            {"userName": handle, "includeReplies": "true"},
        )
        data = payload.get("data") if isinstance(payload.get("data"), dict) else payload
        tweets = data.get("tweets") if isinstance(data, dict) else None
        if tweets is None and isinstance(payload.get("tweets"), list):
            tweets = payload["tweets"]
        if not isinstance(tweets, list):
            return False

        for tweet in tweets[:20]:
            if not isinstance(tweet, dict):
                continue
            if action == "x_retweet":
                rt_id = _extract_tweet_id(
                    tweet.get("retweeted_tweet") or tweet.get("retweetedTweet")
                )
                if rt_id == target_id:
                    return True
            elif action == "x_reply":
                reply_id = _extract_tweet_id(
                    tweet.get("inReplyToId")
                    or tweet.get("in_reply_to_id")
                    or tweet.get("in_reply_to_status_id_str")
                )
                if reply_id == target_id:
                    return True
            elif action == "x_quote":
                qt_id = _extract_tweet_id(
                    tweet.get("quoted_tweet") or tweet.get("quotedTweet")
                )
                if qt_id == target_id:
                    return True

        return False


# ------------------------------------------------------------------
# Provider B: Twifork (Lazy-Loaded Cookie Backup Provider)
# ------------------------------------------------------------------
class TwiforkProvider(BaseXProvider):
    """
    Backup X provider using `twifork` with cookie authentication
    (`X_COOKIE_AUTH_TOKEN` and `X_COOKIE_CT0`). Imported lazily so the server
    boots cleanly even when `twifork` is not installed.
    """

    def __init__(
        self,
        auth_token: Optional[str] = None,
        ct0: Optional[str] = None,
    ) -> None:
        self.auth_token = (
            auth_token if auth_token is not None else config.x_cookie_auth_token
        ).strip()
        self.ct0 = (ct0 if ct0 is not None else config.x_cookie_ct0).strip()
        self._client: Any = None

    async def _call(self, fn: Any, *args: Any, **kwargs: Any) -> Any:
        try:
            res = fn(*args, **kwargs)
            if inspect.isawaitable(res):
                return await res
            return res
        except Exception as exc:
            msg = str(exc)
            lower = msg.lower()
            if "429" in lower or "rate limit" in lower:
                raise XRateLimitError(msg) from exc
            if "404" in lower or "not found" in lower or "suspended" in lower:
                raise XAccountNotFoundError(msg) from exc
            raise XProviderError(f"Twifork error: {msg}") from exc

    async def _get_client(self) -> Any:
        if self._client is not None:
            return self._client

        try:
            import twifork  # type: ignore[import-not-found]
        except ImportError as exc:
            raise XProviderError(
                "twifork is not installed. Install `twifork` or set X_PROVIDER=twitterapi_io."
            ) from exc

        if not self.auth_token or not self.ct0:
            raise XProviderError(
                "X_COOKIE_AUTH_TOKEN and X_COOKIE_CT0 must be set for twifork provider."
            )

        client_cls = getattr(twifork, "Client", None) or getattr(twifork, "Twifork", None)
        if client_cls is None:
            raise XProviderError("Unsupported twifork module structure (missing Client).")

        client = client_cls("en-US") if "language" in str(inspect.signature(client_cls)) else client_cls()
        cookies = {"auth_token": self.auth_token, "ct0": self.ct0}
        if hasattr(client, "set_cookies"):
            await self._call(client.set_cookies, cookies)
        elif hasattr(client, "login_cookies"):
            await self._call(client.login_cookies, cookies)

        self._client = client
        return client

    @staticmethod
    def _obj_to_profile(u: Any) -> XProfile:
        if isinstance(u, dict):
            return TwitterApiIoProvider._parse_profile_dict(u)

        x_user_id = str(getattr(u, "id", None) or getattr(u, "rest_id", "") or "").strip()
        username = _clean_handle(
            getattr(u, "screen_name", None)
            or getattr(u, "username", None)
            or getattr(u, "user_name", "")
            or ""
        )
        if not x_user_id or not username:
            raise XAccountNotFoundError("Twifork returned incomplete X user object.")

        return XProfile(
            x_user_id=x_user_id,
            username=username,
            display_name=str(getattr(u, "name", None) or username),
            bio=str(getattr(u, "description", None) or getattr(u, "bio", "") or ""),
            followers_count=_safe_int(
                getattr(u, "followers_count", getattr(u, "followers", 0))
            ),
            following_count=_safe_int(
                getattr(
                    u,
                    "following_count",
                    getattr(u, "friends_count", getattr(u, "following", 0)),
                )
            ),
            created_at=_parse_x_datetime(
                getattr(u, "created_at", getattr(u, "createdAt", None))
            ),
        )

    async def get_user_profile(self, username: str) -> XProfile:
        handle = _clean_handle(username)
        if not handle:
            raise XAccountNotFoundError("Empty X username.")
        client = await self._get_client()
        fn = (
            getattr(client, "get_user_by_screen_name", None)
            or getattr(client, "get_user", None)
        )
        if fn is None:
            raise XProviderError("Twifork client has no get_user_by_screen_name method.")
        raw = await self._call(fn, handle)
        if not raw:
            raise XAccountNotFoundError(f"X account @{handle} not found.")
        return self._obj_to_profile(raw)

    async def get_profiles_batch(self, x_user_ids: list[str]) -> list[XProfile]:
        client = await self._get_client()
        fn = getattr(client, "get_user_by_id", None)
        if fn is None:
            return []

        results: list[XProfile] = []
        for uid in x_user_ids:
            cleaned = str(uid).strip()
            if not cleaned:
                continue
            try:
                raw = await self._call(fn, cleaned)
                if raw:
                    results.append(self._obj_to_profile(raw))
            except XAccountNotFoundError:
                continue
            await asyncio.sleep(0.15)
        return results

    async def check_following(self, source_username: str, target_username: str) -> bool:
        src = _clean_handle(source_username)
        tgt = _clean_handle(target_username)
        if not src or not tgt:
            return False

        client = await self._get_client()
        if hasattr(client, "check_follow_relationship"):
            res = await self._call(client.check_follow_relationship, src, tgt)
            if isinstance(res, dict):
                return bool(res.get("following", False))
            return bool(res)

        src_profile = await self.get_user_profile(src)
        following_fn = getattr(client, "get_user_following", None)
        if following_fn is None:
            raise XProviderError("Twifork client does not support follow relationship lookup.")
        following_list = await self._call(following_fn, src_profile.x_user_id, count=100)
        for item in following_list or []:
            uname = _clean_handle(
                item.get("screen_name", "")
                if isinstance(item, dict)
                else getattr(item, "screen_name", getattr(item, "username", ""))
            )
            if uname == tgt:
                return True
        return False

    async def check_tweet_action(
        self, user_username: str, target_tweet_id: str, action_type: str
    ) -> bool:
        handle = _clean_handle(user_username)
        target_id = str(target_tweet_id or "").strip()
        action = (action_type or "").strip().lower()
        if not handle or not target_id:
            return False

        client = await self._get_client()
        profile = await self.get_user_profile(handle)
        tweets_fn = (
            getattr(client, "get_user_tweets", None)
            or getattr(client, "get_tweets", None)
        )
        if tweets_fn is None:
            raise XProviderError("Twifork client does not support user timeline lookup.")

        tweets = await self._call(tweets_fn, profile.x_user_id, "Replies", count=20)
        for tweet in list(tweets or [])[:20]:
            if action == "x_retweet":
                rt_obj = (
                    tweet.get("retweeted_tweet")
                    if isinstance(tweet, dict)
                    else getattr(tweet, "retweeted_tweet", None)
                )
                if _extract_tweet_id(rt_obj) == target_id:
                    return True
            elif action == "x_reply":
                reply_id = (
                    tweet.get("in_reply_to_id") or tweet.get("inReplyToId")
                    if isinstance(tweet, dict)
                    else getattr(tweet, "in_reply_to", getattr(tweet, "in_reply_to_id", None))
                )
                if _extract_tweet_id(reply_id) == target_id:
                    return True
            elif action == "x_quote":
                qt_obj = (
                    tweet.get("quoted_tweet")
                    if isinstance(tweet, dict)
                    else getattr(tweet, "quote", getattr(tweet, "quoted_tweet", None))
                )
                if _extract_tweet_id(qt_obj) == target_id:
                    return True
        return False


# ------------------------------------------------------------------
# Provider Factory
# ------------------------------------------------------------------
_provider_instance: Optional[BaseXProvider] = None


def get_x_provider() -> BaseXProvider:
    global _provider_instance
    if _provider_instance is not None:
        return _provider_instance

    name = config.x_provider.lower()
    if name == "twifork":
        _provider_instance = TwiforkProvider()
    elif name == "twitterapi_io":
        _provider_instance = TwitterApiIoProvider()
    else:
        logger.warning(
            "Unknown X_PROVIDER '%s'; defaulting to 'twitterapi_io'.", name
        )
        _provider_instance = TwitterApiIoProvider()
    return _provider_instance
