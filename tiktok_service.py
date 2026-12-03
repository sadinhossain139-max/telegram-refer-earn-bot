import logging
import re
import secrets
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from db import Database
from realtime import publish_user_event
from tiktok_provider import (
    HybridTikTokProvider,
    TikTokAccountNotFoundError,
    TikTokPrivateAccountError,
    TikTokProviderError,
    TikTokRateLimitError,
    get_tiktok_provider,
)

logger = logging.getLogger(__name__)

TIKTOK_USERNAME_RE = re.compile(r"^[A-Za-z0-9._]{2,24}$")
TIKTOK_PROFILE_URL_RE = re.compile(
    r"(?:https?://)?(?:www\.)?tiktok\.com/@([A-Za-z0-9._]{2,24})(?:[/?#].*)?$",
    re.IGNORECASE,
)
CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
VERIFY_CODE_TTL_SECONDS = 900  # 15 minutes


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


def normalize_tiktok_username(raw: str) -> str:
    cleaned = (raw or "").strip().lstrip("@")
    if not TIKTOK_USERNAME_RE.match(cleaned):
        raise TikTokServiceError(
            "Invalid TikTok username. Use 2-24 letters, numbers, dots, or underscores (without spaces).",
            status_code=400,
        )
    return cleaned.lower()


def extract_tiktok_handle(raw: str) -> str:
    """Parse '@handle', 'handle', or 'https://tiktok.com/@handle' into a validated lowercase handle."""
    s = (raw or "").strip()
    m = TIKTOK_PROFILE_URL_RE.match(s)
    if m:
        return m.group(1).lower()
    return normalize_tiktok_username(s)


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


def _generate_bio_code() -> str:
    suffix = "".join(secrets.choice(CODE_ALPHABET) for _ in range(6))
    return f"TM-{suffix}"


async def _get_sync_interval_days(db: Database) -> int:
    raw = await db.get_setting("tt_sync_interval_days", "7")
    try:
        return max(1, int(raw))
    except (TypeError, ValueError):
        return 7


# ------------------------------------------------------------------
# Step 1: Start Bio-Code Verification
# ------------------------------------------------------------------
async def start_tiktok_connect(
    db: Database, user_id: int, raw_username: str
) -> dict[str, Any]:
    enabled = (await db.get_setting("tt_tasks_enabled", "true")).lower() == "true"
    if not enabled:
        raise TikTokServiceError("TikTok tasks are currently disabled.", status_code=403)

    username = normalize_tiktok_username(raw_username)

    allowed = await db.check_tt_connect_rate_limit(
        user_id, max_requests=5, window_seconds=600
    )
    if not allowed:
        raise TikTokServiceError(
            "Too many TikTok verification attempts. Please wait 10 minutes and try again.",
            status_code=429,
        )

    code = _generate_bio_code()
    await db.set_tt_verify_pending(
        user_id=user_id,
        username=username,
        code=code,
        ttl=VERIFY_CODE_TTL_SECONDS,
    )
    return {
        "code": code,
        "username": username,
        "expires_in": VERIFY_CODE_TTL_SECONDS,
    }


# ------------------------------------------------------------------
# Step 2: Verify Bio Code & Bind Permanent tt_user_id
# ------------------------------------------------------------------
async def verify_tiktok_connect(
    db: Database,
    user_id: int,
    provider: Optional[HybridTikTokProvider] = None,
) -> dict[str, Any]:
    lock_key = f"lock:ttverify:{user_id}"
    if not await db.acquire_lock(lock_key, ttl=10):
        raise TikTokServiceError(
            "Verification already in progress. Please wait a few seconds.",
            status_code=429,
        )

    try:
        pending = await db.get_tt_verify_pending(user_id)
        if not pending:
            raise TikTokServiceError(
                "No active TikTok verification code found or it expired. Please start again.",
                status_code=400,
            )

        username = pending["username"]
        code = pending["code"]
        tt_client = provider or get_tiktok_provider()

        try:
            profile = await tt_client.get_user_profile(username)
        except TikTokAccountNotFoundError as exc:
            raise TikTokServiceError(
                f"TikTok account @{username} was not found.",
                status_code=404,
            ) from exc
        except TikTokRateLimitError as exc:
            raise TikTokServiceError(
                "TikTok verification service is temporarily busy. Please try again in 30 seconds.",
                status_code=429,
            ) from exc
        except TikTokProviderError as exc:
            logger.warning(
                "TikTok provider error verifying user %s (@%s): %s",
                user_id,
                username,
                exc,
            )
            raise TikTokServiceError(
                str(exc)
                or "TikTok verification service is temporarily busy. Please try again in 30 seconds.",
                status_code=502,
            ) from exc

        if not profile.tt_user_id:
            raise TikTokServiceError(
                f"Could not resolve permanent TikTok ID for @{username}. Please try again shortly.",
                status_code=502,
            )

        # Enforce 1-TikTok-account-per-user via permanent numeric tt_user_id
        existing_owner = await db.get_tiktok_account_owner(profile.tt_user_id)
        if existing_owner is not None and existing_owner != user_id:
            raise TikTokServiceError(
                "This TikTok account is already linked to another user.",
                status_code=409,
            )

        # Case-insensitive substring match against live TikTok bio
        if code.lower() not in (profile.bio or "").lower():
            raise TikTokServiceError(
                f"Code {code} not found in your TikTok bio yet. Save your bio on TikTok and tap Verify again.",
                status_code=400,
            )

        # Layer 3: Permanent Payout & Social Account History Lock
        from antifraud_service import CONFLICT_IDENTITY_ERROR, check_and_lock_identity

        lock_ok, _conflict_owner = await check_and_lock_identity(
            db, user_id, "tiktok_account", profile.username
        )
        if not lock_ok:
            raise TikTokServiceError(CONFLICT_IDENTITY_ERROR, status_code=409)

        saved_row = await db.upsert_user_tiktok_account(
            user_id=user_id,
            tt_user_id=profile.tt_user_id,
            tt_sec_uid=profile.sec_uid,
            tt_username=profile.username,
            display_name=profile.display_name,
            followers_count=profile.followers_count,
            following_count=profile.following_count,
            likes_count=profile.likes_count,
            video_count=profile.video_count,
            is_private=profile.is_private,
        )
        await db.delete_tt_verify_pending(user_id)

        interval_days = await _get_sync_interval_days(db)
        serialized = serialize_tiktok_account(saved_row, sync_interval_days=interval_days)
        assert serialized is not None

        await publish_user_event(user_id, "tiktok_account_updated", serialized)
        return serialized
    finally:
        await db.release_lock(lock_key)


# ------------------------------------------------------------------
# Step 3: 7-Day Profile Sync & Automatic Freshness Check
# ------------------------------------------------------------------
async def sync_tiktok_account(
    db: Database,
    user_id: int,
    *,
    enforce_cooldown: bool = True,
    provider: Optional[HybridTikTokProvider] = None,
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
        tt_client = provider or get_tiktok_provider()
        try:
            profile = await tt_client.get_user_profile(row["tt_username"])
        except TikTokAccountNotFoundError as exc:
            raise TikTokServiceError(
                "Your linked TikTok account could not be found or may be unavailable.",
                status_code=404,
            ) from exc
        except TikTokRateLimitError as exc:
            raise TikTokServiceError(
                "TikTok verification service is temporarily busy. Please try again in 30 seconds.",
                status_code=429,
            ) from exc
        except TikTokProviderError as exc:
            logger.warning("TikTok sync failed for user %s: %s", user_id, exc)
            raise TikTokServiceError(
                str(exc)
                or "TikTok verification service is temporarily busy. Please try again in 30 seconds.",
                status_code=502,
            ) from exc

        updated_row = await db.update_user_tiktok_sync(
            user_id=user_id,
            tt_username=profile.username,
            tt_sec_uid=profile.sec_uid,
            display_name=profile.display_name,
            followers_count=profile.followers_count,
            following_count=profile.following_count,
            likes_count=profile.likes_count,
            video_count=profile.video_count,
            is_private=profile.is_private,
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
    provider: Optional[HybridTikTokProvider] = None,
) -> Optional[dict[str, Any]]:
    """
    Ensure a user's linked TikTok profile has been synced within `tt_sync_interval_days` (default 7).
    Called automatically before TikTok task verification; refreshes stats if stale.
    """
    row = await db.get_user_tiktok_account(user_id)
    if not row:
        return None

    interval_days = await _get_sync_interval_days(db)
    last_synced = _to_utc(row.get("last_synced_at"))
    now_utc = datetime.now(timezone.utc)

    if last_synced is None or (now_utc - last_synced) >= timedelta(days=interval_days):
        try:
            return await sync_tiktok_account(
                db, user_id, enforce_cooldown=False, provider=provider
            )
        except TikTokServiceError as exc:
            logger.warning(
                "Auto-sync of stale TikTok profile failed for user %s (%s); using cached row.",
                user_id,
                exc.message,
            )

    return serialize_tiktok_account(row, sync_interval_days=interval_days)


# ------------------------------------------------------------------
# TikTok Task Eligibility & Action Verification Helpers
# ------------------------------------------------------------------
TT_TASK_TYPE_LABELS: dict[str, str] = {
    "tt_follow": "Follow TikTok Account",
    "tt_comment": "Comment on TikTok Video",
    "tt_like": "Like TikTok Video",
}


def check_tiktok_task_eligibility(
    tt_account: Optional[dict[str, Any]], task: dict[str, Any]
) -> dict[str, Any]:
    """
    Evaluate whether a user's linked TikTok account satisfies a TikTok task's requirements.
    Returns {"eligible": bool, "reasons": list[str]}.
    """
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
        reasons.append(
            f"Requires at least {min_followers} TikTok followers (you have {followers})"
        )
    if min_likes > 0 and likes < min_likes:
        reasons.append(
            f"Requires at least {min_likes} TikTok likes (you have {likes})"
        )
    if min_videos > 0 and videos < min_videos:
        reasons.append(
            f"Requires at least {min_videos} TikTok videos (you have {videos})"
        )

    return {"eligible": len(reasons) == 0, "reasons": reasons}


async def verify_tiktok_task_action(
    tt_account: dict[str, Any],
    task: dict[str, Any],
    provider: Optional[HybridTikTokProvider] = None,
) -> tuple[bool, str]:
    """
    Verify a TikTok task action live via the hybrid TikTok provider.
    Returns (verified: bool, failure_message: str).
    Raises TikTokServiceError on private liked list, rate limits, or provider errors.
    """
    tt_username = str(tt_account["tt_username"]).lstrip("@").lower()
    task_type = (task.get("task_type") or "tt_follow").lower()
    tt_client = provider or get_tiktok_provider()

    try:
        if task_type == "tt_follow":
            target_handle = str(task.get("target_tt_handle") or "").lstrip("@").lower()
            target_sec_uid = (task.get("target_tt_sec_uid") or "").strip() or None
            if not target_handle and not target_sec_uid:
                raise TikTokServiceError("This TikTok task is missing a target handle.", status_code=400)
            ok = await tt_client.check_following(
                tt_account,
                target_handle,
                target_sec_uid=target_sec_uid,
            )
            if not ok:
                return (
                    False,
                    f"Follow not detected yet for @{tt_username}. Make sure you followed "
                    f"@{target_handle} from your linked TikTok account and wait 10 seconds before retrying.",
                )
            return True, ""

        if task_type == "tt_comment":
            video_id = str(task.get("target_tt_video_id") or "").strip()
            if not video_id:
                raise TikTokServiceError("This TikTok task is missing a target video ID.", status_code=400)
            ok = await tt_client.check_video_comment(tt_account, video_id)
            if not ok:
                return (
                    False,
                    f"Comment not detected yet for @{tt_username}. Make sure you commented "
                    f"from your linked TikTok account and wait 10 seconds before retrying.",
                )
            return True, ""

        if task_type == "tt_like":
            video_id = str(task.get("target_tt_video_id") or "").strip()
            if not video_id:
                raise TikTokServiceError("This TikTok task is missing a target video ID.", status_code=400)
            ok = await tt_client.check_video_like(tt_account, video_id)
            if not ok:
                return (
                    False,
                    f"Like not detected yet for @{tt_username}. Make sure you liked the video "
                    f"from your linked TikTok account and that your Liked Videos list is Public.",
                )
            return True, ""

        raise TikTokServiceError(f"Unsupported TikTok task type: {task_type}", status_code=400)
    except TikTokServiceError:
        raise
    except TikTokPrivateAccountError as exc:
        raise TikTokServiceError(str(exc), status_code=400) from exc
    except TikTokRateLimitError as exc:
        raise TikTokServiceError(
            "TikTok verification is temporarily busy. Please wait 30 seconds and retry.",
            status_code=429,
        ) from exc
    except TikTokAccountNotFoundError as exc:
        raise TikTokServiceError(
            f"Linked TikTok account @{tt_username} could not be found. Please re-sync your TikTok profile.",
            status_code=404,
        ) from exc
    except TikTokProviderError as exc:
        logger.warning(
            "TikTok provider error during task verification (@%s): %s",
            tt_username,
            exc,
        )
        raise TikTokServiceError(
            "Could not reach TikTok verification service right now. Please try again shortly.",
            status_code=502,
        ) from exc
