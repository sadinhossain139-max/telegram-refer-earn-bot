import json
import logging
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any, Optional

from redis.asyncio import Redis

logger = logging.getLogger(__name__)

_redis_client: Optional[Redis] = None


def set_realtime_redis(redis: Optional[Redis]) -> None:
    """Attach or detach the shared async Redis client used by the real-time event bus."""
    global _redis_client
    _redis_client = redis


def get_realtime_redis() -> Optional[Redis]:
    """Return the active async Redis client, or None if Redis is unavailable."""
    return _redis_client


def user_channel(user_id: int) -> str:
    return f"rt:user:{user_id}"


GLOBAL_CHANNEL = "rt:global"


def _json_default(obj: Any) -> Any:
    if isinstance(obj, Decimal):
        return float(obj)
    if isinstance(obj, datetime):
        dt = obj if obj.tzinfo is not None else obj.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc).isoformat()
    raise TypeError(f"Object of type {type(obj).__name__} is not JSON serializable")


def _encode_event(event_type: str, payload: dict[str, Any]) -> str:
    envelope = {
        "type": event_type,
        "payload": payload,
        "ts": datetime.now(timezone.utc).isoformat(),
    }
    return json.dumps(envelope, default=_json_default, separators=(",", ":"))


async def publish_user_event(
    user_id: int, event_type: str, payload: dict[str, Any]
) -> bool:
    """
    Publish a real-time event to a specific user's Redis Pub/Sub channel (`rt:user:{user_id}`).
    Non-blocking and failure-safe: Redis hiccups are logged and never raise into bot handlers.
    """
    redis = _redis_client
    if redis is None:
        return False
    try:
        message = _encode_event(event_type, payload)
        await redis.publish(user_channel(user_id), message)
        return True
    except Exception as exc:
        logger.debug(
            "Realtime publish_user_event(%s, %s) failed: %s",
            user_id,
            event_type,
            exc,
        )
        return False


async def publish_global_event(event_type: str, payload: dict[str, Any]) -> bool:
    """
    Publish a global real-time event to Redis Pub/Sub channel (`rt:global`).
    Non-blocking and failure-safe: Redis hiccups are logged and never raise into bot handlers.
    """
    redis = _redis_client
    if redis is None:
        return False
    try:
        message = _encode_event(event_type, payload)
        await redis.publish(GLOBAL_CHANNEL, message)
        return True
    except Exception as exc:
        logger.debug(
            "Realtime publish_global_event(%s) failed: %s",
            event_type,
            exc,
        )
        return False
