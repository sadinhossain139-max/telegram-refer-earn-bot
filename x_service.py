import logging
import re
import secrets
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from db import Database
from realtime import publish_user_event
from x_provider import (
    BaseXProvider,
    XAccountNotFoundError,
    XProviderError,
    XRateLimitError,
    get_x_provider,
)

logger = logging.getLogger(__name__)

X_USERNAME_RE = re.compile(r"^[A-Za-z0-9_]{1,15}$")
CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
VERIFY_CODE_TTL_SECONDS = 900  # 15 minutes


class XServiceError(Exception):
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


def normalize_x_username(raw: str) -> str:
    cleaned = (raw or "").strip().lstrip("@")
    if not X_USERNAME_RE.match(cleaned):
        raise XServiceError(
            "Invalid X username. Use 1-15 letters, numbers, or underscores (without spaces).",
            status_code=400,
        )
    return cleaned.lower()


def compute_account_age_days(created_at: Optional[datetime]) -> int:
    dt = _to_utc(created_at)
    if dt is None:
        return 0
    delta = datetime.now(timezone.utc) - dt
    return max(0, int(delta.total_seconds() // 86400))


def serialize_x_account(
    row: Optional[dict[str, Any]], sync_interval_days: int = 7
) -> Optional[dict[str, Any]]:
    if not row:
        return None
    last_synced = _to_utc(row.get("last_synced_at")) or datetime.now(timezone.utc)
    next_sync = last_synced + timedelta(days=max(1, int(sync_interval_days)))
    now_utc = datetime.now(timezone.utc)

    return {
        "user_id": int(row["user_id"]),
        "x_user_id": str(row["x_user_id"]),
        "x_username": str(row["x_username"]),
        "display_name": row.get("display_name") or row["x_username"],
        "followers_count": int(row.get("followers_count", 0)),
        "following_count": int(row.get("following_count", 0)),
        "account_created_at": _iso_utc(row.get("account_created_at")),
        "account_age_days": compute_account_age_days(row.get("account_created_at")),
        "verified_at": _iso_utc(row.get("verified_at")),
        "last_synced_at": _iso_utc(last_synced),
        "next_sync_at": _iso_utc(next_sync),
        "can_sync_now": now_utc >= next_sync,
    }


def _generate_bio_code() -> str:
    suffix = "".join(secrets.choice(CODE_ALPHABET) for _ in range(6))
    return f"TM-{suffix}"


async def _get_sync_interval_days(db: Database) -> int:
    raw = await db.get_setting("x_sync_interval_days", "7")
    try:
        return max(1, int(raw))
    except (TypeError, ValueError):
        return 7


# ------------------------------------------------------------------
# Step 1: Start Bio-Code Verification
# ------------------------------------------------------------------
async def start_x_connect(
    db: Database, user_id: int, raw_username: str
) -> dict[str, Any]:
    enabled = (await db.get_setting("x_tasks_enabled", "true")).lower() == "true"
    if not enabled:
        raise XServiceError("X (Twitter) tasks are currently disabled.", status_code=403)

    username = normalize_x_username(raw_username)

    allowed = await db.check_x_connect_rate_limit(
        user_id, max_requests=5, window_seconds=600
    )
    if not allowed:
        raise XServiceError(
            "Too many X verification attempts. Please wait 10 minutes and try again.",
            status_code=429,
        )

    code = _generate_bio_code()
    await db.set_x_verify_pending(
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
# Step 2: Verify Bio Code & Bind Permanent x_user_id
# ------------------------------------------------------------------
async def verify_x_connect(
    db: Database,
    user_id: int,
    provider: Optional[BaseXProvider] = None,
) -> dict[str, Any]:
    lock_key = f"lock:xverify:{user_id}"
    if not await db.acquire_lock(lock_key, ttl=10):
        raise XServiceError(
            "Verification already in progress. Please wait a few seconds.",
            status_code=429,
        )

    try:
        pending = await db.get_x_verify_pending(user_id)
        if not pending:
            raise XServiceError(
                "No active verification code found or it expired. Please start again.",
                status_code=400,
            )

        username = pending["username"]
        code = pending["code"]
        x_client = provider or get_x_provider()

        try:
            profile = await x_client.get_user_profile(username)
        except XAccountNotFoundError as exc:
            raise XServiceError(
                f"X account @{username} was not found or is suspended.",
                status_code=404,
            ) from exc
        except XRateLimitError as exc:
            raise XServiceError(
                "X verification service is busy. Please retry in a minute.",
                status_code=429,
            ) from exc
        except XProviderError as exc:
            logger.warning("X provider error verifying user %s (@%s): %s", user_id, username, exc)
            raise XServiceError(
                "Could not reach X verification service right now. Please try again shortly.",
                status_code=502,
            ) from exc

        # Enforce 1-X-account-per-user via permanent numeric x_user_id
        existing_owner = await db.get_x_account_owner(profile.x_user_id)
        if existing_owner is not None and existing_owner != user_id:
            raise XServiceError(
                "This X account is already linked to another user.",
                status_code=409,
            )

        # Case-insensitive substring match against live X bio
        if code.lower() not in (profile.bio or "").lower():
            raise XServiceError(
                f"Code {code} not found in your X bio yet. Save your bio and tap Verify again.",
                status_code=400,
            )

        # Layer 3: Permanent Payout & Social Account History Lock
        from antifraud_service import CONFLICT_IDENTITY_ERROR, check_and_lock_identity

        lock_ok, _conflict_owner = await check_and_lock_identity(
            db, user_id, "x_account", profile.username
        )
        if not lock_ok:
            raise XServiceError(CONFLICT_IDENTITY_ERROR, status_code=409)

        saved_row = await db.upsert_user_x_account(
            user_id=user_id,
            x_user_id=profile.x_user_id,
            x_username=profile.username,
            display_name=profile.display_name,
            followers_count=profile.followers_count,
            following_count=profile.following_count,
            account_created_at=profile.created_at,
        )
        await db.delete_x_verify_pending(user_id)

        interval_days = await _get_sync_interval_days(db)
        serialized = serialize_x_account(saved_row, sync_interval_days=interval_days)
        assert serialized is not None

        await publish_user_event(user_id, "x_account_updated", serialized)
        return serialized
    finally:
        await db.release_lock(lock_key)


# ------------------------------------------------------------------
# Step 3: 7-Day Profile Sync & Automatic Freshness Check
# ------------------------------------------------------------------
async def sync_x_account(
    db: Database,
    user_id: int,
    *,
    enforce_cooldown: bool = True,
    provider: Optional[BaseXProvider] = None,
) -> dict[str, Any]:
    row = await db.get_user_x_account(user_id)
    if not row:
        raise XServiceError(
            "No X (Twitter) account is linked yet. Connect your X account first.",
            status_code=404,
        )

    interval_days = await _get_sync_interval_days(db)
    last_synced = _to_utc(row.get("last_synced_at")) or datetime.now(timezone.utc)
    next_sync = last_synced + timedelta(days=interval_days)
    now_utc = datetime.now(timezone.utc)

    if enforce_cooldown and now_utc < next_sync:
        raise XServiceError(
            f"Your X profile can be synced once every {interval_days} days.",
            status_code=429,
            extra={"next_sync_at": _iso_utc(next_sync)},
        )

    lock_key = f"lock:xsync:{user_id}"
    if not await db.acquire_lock(lock_key, ttl=10):
        raise XServiceError(
            "Profile sync already in progress. Please wait a moment.",
            status_code=429,
        )

    try:
        x_client = provider or get_x_provider()
        profile = None
        try:
            # Prefer permanent x_user_id lookup so username renames are tracked seamlessly
            batch = await x_client.get_profiles_batch([str(row["x_user_id"])])
            if batch:
                profile = batch[0]
            else:
                profile = await x_client.get_user_profile(row["x_username"])
        except XAccountNotFoundError as exc:
            raise XServiceError(
                "Your linked X account could not be found or may be suspended.",
                status_code=404,
            ) from exc
        except XRateLimitError as exc:
            raise XServiceError(
                "X sync service is rate limited. Please retry shortly.",
                status_code=429,
            ) from exc
        except XProviderError as exc:
            logger.warning("X sync failed for user %s: %s", user_id, exc)
            raise XServiceError(
                "Could not sync X profile right now. Please try again later.",
                status_code=502,
            ) from exc

        updated_row = await db.update_user_x_sync(
            user_id=user_id,
            x_username=profile.username,
            display_name=profile.display_name,
            followers_count=profile.followers_count,
            following_count=profile.following_count,
            account_created_at=profile.created_at,
        )
        serialized = serialize_x_account(
            updated_row or row, sync_interval_days=interval_days
        )
        assert serialized is not None

        await publish_user_event(user_id, "x_account_updated", serialized)
        return serialized
    finally:
        await db.release_lock(lock_key)


async def ensure_fresh_x_profile(
    db: Database,
    user_id: int,
    provider: Optional[BaseXProvider] = None,
) -> Optional[dict[str, Any]]:
    """
    Ensure a user's linked X profile has been synced within `x_sync_interval_days` (default 7).
    Called automatically before X task verification; refreshes stats if stale.
    """
    row = await db.get_user_x_account(user_id)
    if not row:
        return None

    interval_days = await _get_sync_interval_days(db)
    last_synced = _to_utc(row.get("last_synced_at"))
    now_utc = datetime.now(timezone.utc)

    if last_synced is None or (now_utc - last_synced) >= timedelta(days=interval_days):
        try:
            return await sync_x_account(
                db, user_id, enforce_cooldown=False, provider=provider
            )
        except XServiceError as exc:
            logger.warning(
                "Auto-sync of stale X profile failed for user %s (%s); using cached row.",
                user_id,
                exc.message,
            )

    return serialize_x_account(row, sync_interval_days=interval_days)


# ------------------------------------------------------------------
# Phase X-2: Task Parsing, Eligibility & 1-Tap Action Verification
# ------------------------------------------------------------------
X_TASK_TYPE_LABELS: dict[str, str] = {
    "x_follow": "Follow Account",
    "x_retweet": "Retweet Post",
    "x_reply": "Reply to Post",
    "x_quote": "Quote Post",
}

TWEET_URL_RE = re.compile(
    r"(?:x\.com|twitter\.com)/[^/\s]+/status/(\d+)", re.IGNORECASE
)
X_PROFILE_URL_RE = re.compile(
    r"(?:https?://)?(?:www\.)?(?:x\.com|twitter\.com)/([A-Za-z0-9_]{1,15})(?:[/?#].*)?$",
    re.IGNORECASE,
)


def extract_x_handle(raw: str) -> str:
    """Parse '@handle', 'handle', or 'https://x.com/handle' into a validated lowercase handle."""
    s = (raw or "").strip()
    m = X_PROFILE_URL_RE.match(s)
    if m:
        return m.group(1).lower()
    return normalize_x_username(s)


def extract_tweet_id(raw: str) -> Optional[str]:
    """Extract numeric tweet ID from an x.com or twitter.com status URL."""
    s = (raw or "").strip()
    m = TWEET_URL_RE.search(s)
    return m.group(1) if m else None


def check_x_task_eligibility(
    x_account: Optional[dict[str, Any]], task: dict[str, Any]
) -> dict[str, Any]:
    """
    Evaluate whether a user's linked X account satisfies an X task's requirements.
    Returns {"eligible": bool, "reasons": list[str]}.
    """
    platform = (task.get("platform") or "telegram").lower()
    if platform != "twitter":
        return {"eligible": True, "reasons": []}

    if not x_account:
        return {"eligible": False, "reasons": ["Connect your X account first"]}

    reasons: list[str] = []
    min_followers = int(task.get("min_followers") or 0)
    min_age_days = int(task.get("min_account_age_days") or 0)

    followers = int(x_account.get("followers_count") or 0)
    if min_followers > 0 and followers < min_followers:
        reasons.append(
            f"Requires at least {min_followers} X followers (you have {followers})"
        )

    if "account_age_days" in x_account and x_account["account_age_days"] is not None:
        age_days = int(x_account["account_age_days"])
    else:
        age_days = compute_account_age_days(x_account.get("account_created_at"))

    if min_age_days > 0 and age_days < min_age_days:
        reasons.append(
            f"X account must be at least {min_age_days} days old (yours is {age_days} days)"
        )

    return {"eligible": len(reasons) == 0, "reasons": reasons}


async def verify_x_task_action(
    x_account: dict[str, Any],
    task: dict[str, Any],
    provider: Optional[BaseXProvider] = None,
) -> tuple[bool, str]:
    """
    Verify an X task action live via the configured X provider.
    Returns (verified: bool, failure_message: str).
    Raises XServiceError on upstream rate limits or provider failures.
    """
    x_username = str(x_account["x_username"]).lstrip("@").lower()
    task_type = (task.get("task_type") or "x_follow").lower()
    x_client = provider or get_x_provider()

    try:
        if task_type == "x_follow":
            target_handle = str(task.get("target_x_handle") or "").lstrip("@").lower()
            if not target_handle:
                raise XServiceError("This X task is missing a target handle.", status_code=400)
            ok = await x_client.check_following(x_username, target_handle)
            if not ok:
                return (
                    False,
                    f"Follow not detected yet for @{x_username}. Make sure you followed "
                    f"@{target_handle} from your linked X account and wait 10 seconds before retrying.",
                )
            return True, ""

        if task_type in {"x_retweet", "x_reply", "x_quote"}:
            target_tweet_id = str(task.get("target_tweet_id") or "").strip()
            if not target_tweet_id:
                raise XServiceError("This X task is missing a target post ID.", status_code=400)
            ok = await x_client.check_tweet_action(x_username, target_tweet_id, task_type)
            if not ok:
                verb_map = {
                    "x_retweet": "Retweet",
                    "x_reply": "Reply",
                    "x_quote": "Quote post",
                }
                verb = verb_map.get(task_type, "Action")
                return (
                    False,
                    f"{verb} not detected yet for @{x_username}. Make sure you completed it "
                    f"from your linked X account and wait 10 seconds before retrying.",
                )
            return True, ""

        raise XServiceError(f"Unsupported X task type: {task_type}", status_code=400)
    except XServiceError:
        raise
    except XRateLimitError as exc:
        raise XServiceError(
            "X verification is temporarily busy. Please wait 30 seconds and retry.",
            status_code=429,
        ) from exc
    except XAccountNotFoundError as exc:
        raise XServiceError(
            f"Linked X account @{x_username} could not be found. Please re-sync your X profile.",
            status_code=404,
        ) from exc
    except XProviderError as exc:
        logger.warning("X provider error during task verification (@%s): %s", x_username, exc)
        raise XServiceError(
            "Could not reach X verification service right now. Please try again shortly.",
            status_code=502,
        ) from exc

