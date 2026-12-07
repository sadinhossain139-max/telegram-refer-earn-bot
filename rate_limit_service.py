import json
import logging
import math
import secrets
import time
from typing import Any, Optional

logger = logging.getLogger(__name__)

_MEM_STORE: dict[str, tuple[str, float]] = {}

VALID_BIND_PROVIDERS = ("x", "tiktok", "instagram")
_CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"


def _mem_cleanup() -> None:
    now = time.time()
    expired = [k for k, (_, exp) in _MEM_STORE.items() if exp <= now]
    for k in expired:
        _MEM_STORE.pop(k, None)


def _mem_get(key: str) -> Optional[str]:
    _mem_cleanup()
    item = _MEM_STORE.get(key)
    if not item:
        return None
    val, exp = item
    if exp <= time.time():
        _MEM_STORE.pop(key, None)
        return None
    return val


def _mem_ttl(key: str) -> int:
    _mem_cleanup()
    item = _MEM_STORE.get(key)
    if not item:
        return 0
    _, exp = item
    rem = int(math.ceil(exp - time.time()))
    return max(0, rem)


def _mem_set(key: str, val: str, ttl: int, nx: bool = False) -> bool:
    _mem_cleanup()
    if nx and key in _MEM_STORE:
        return False
    _MEM_STORE[key] = (val, time.time() + max(1, int(ttl)))
    return True


def _mem_del(key: str) -> None:
    _MEM_STORE.pop(key, None)


async def _kv_get(db: Any, key: str) -> tuple[Optional[str], int]:
    redis = getattr(db, "redis", None)
    if redis is not None:
        try:
            pipe = redis.pipeline()
            pipe.get(key)
            pipe.ttl(key)
            val, ttl = await pipe.execute()
            if val is not None:
                return str(val), max(0, int(ttl or 0))
            return None, 0
        except Exception as exc:
            logger.debug("Redis _kv_get(%s) failed, using memory fallback: %s", key, exc)
    val = _mem_get(key)
    return val, _mem_ttl(key) if val is not None else 0


async def _kv_set(db: Any, key: str, val: str, ttl: int, nx: bool = False) -> bool:
    ttl_i = max(1, int(ttl))
    redis = getattr(db, "redis", None)
    if redis is not None:
        try:
            if nx:
                ok = await redis.set(key, val, ex=ttl_i, nx=True)
                return bool(ok)
            await redis.set(key, val, ex=ttl_i)
            return True
        except Exception as exc:
            logger.debug("Redis _kv_set(%s) failed, using memory fallback: %s", key, exc)
    return _mem_set(key, val, ttl_i, nx=nx)


async def _kv_del(db: Any, key: str) -> None:
    redis = getattr(db, "redis", None)
    if redis is not None:
        try:
            await redis.delete(key)
        except Exception as exc:
            logger.debug("Redis _kv_del(%s) failed: %s", key, exc)
    _mem_del(key)


async def _kv_ttl(db: Any, key: str) -> int:
    redis = getattr(db, "redis", None)
    if redis is not None:
        try:
            t = await redis.ttl(key)
            return max(0, int(t or 0)) if t and int(t) > 0 else 0
        except Exception as exc:
            logger.debug("Redis _kv_ttl(%s) failed: %s", key, exc)
    return _mem_ttl(key)


def _generate_bind_code() -> str:
    suffix = "".join(secrets.choice(_CODE_ALPHABET) for _ in range(5))
    return f"TM-{suffix}"


# =====================================================================
# A. Persistent 15-Minute Social Bind Sessions & Verify Cooldowns
# =====================================================================
def _bind_key(provider: str, user_id: int) -> str:
    return f"tm:bind:{provider}:{int(user_id)}"


def _bind_cd_key(provider: str, user_id: int) -> str:
    return f"tm:bind_cd:{provider}:{int(user_id)}"


async def get_bind_session(db: Any, provider: str, user_id: int) -> Optional[dict[str, Any]]:
    raw, ttl = await _kv_get(db, _bind_key(provider, user_id))
    if not raw or ttl <= 0:
        return None
    try:
        data = json.loads(raw)
    except Exception:
        return None
    now = int(time.time())
    return {
        "provider": provider,
        "code": str(data.get("code") or ""),
        "username": data.get("username"),
        "created_at": int(data.get("created_at") or now),
        "expires_at": int(data.get("expires_at") or (now + ttl)),
        "expires_in_seconds": ttl,
        "attempts": int(data.get("attempts") or 0),
        "is_existing": True,
    }


async def get_or_create_bind_session(
    db: Any,
    provider: str,
    user_id: int,
    username: Optional[str] = None,
    ttl_seconds: int = 900,
) -> dict[str, Any]:
    """
    Return existing active bind session WITHOUT regenerating code.
    Only updates username if provided while preserving the exact same code & remaining TTL.
    """
    p = provider.strip().lower()
    clean_uname = (username or "").strip().lstrip("@") or None
    existing = await get_bind_session(db, p, user_id)
    if existing and existing.get("code"):
        if clean_uname and clean_uname != existing.get("username"):
            existing["username"] = clean_uname
            rem_ttl = max(1, int(existing["expires_in_seconds"]))
            payload = {
                "code": existing["code"],
                "username": clean_uname,
                "created_at": existing["created_at"],
                "expires_at": existing["expires_at"],
                "attempts": existing["attempts"],
            }
            await _kv_set(db, _bind_key(p, user_id), json.dumps(payload), rem_ttl)
        return existing

    ttl_i = max(60, int(ttl_seconds or 900))
    now = int(time.time())
    code = _generate_bind_code()
    payload = {
        "code": code,
        "username": clean_uname,
        "created_at": now,
        "expires_at": now + ttl_i,
        "attempts": 0,
    }
    await _kv_set(db, _bind_key(p, user_id), json.dumps(payload), ttl_i)
    return {
        "provider": p,
        "code": code,
        "username": clean_uname,
        "created_at": now,
        "expires_at": now + ttl_i,
        "expires_in_seconds": ttl_i,
        "attempts": 0,
        "is_existing": False,
    }


async def clear_bind_session(db: Any, provider: str, user_id: int) -> None:
    p = provider.strip().lower()
    await _kv_del(db, _bind_key(p, user_id))
    await _kv_del(db, _bind_cd_key(p, user_id))


async def get_bind_verify_cooldown(db: Any, provider: str, user_id: int) -> int:
    p = provider.strip().lower()
    return await _kv_ttl(db, _bind_cd_key(p, user_id))


async def record_bind_verify_failure(
    db: Any,
    provider: str,
    user_id: int,
    cooldown_seconds: int = 60,
    max_attempts: int = 5,
) -> dict[str, Any]:
    p = provider.strip().lower()
    cd_ttl = max(5, int(cooldown_seconds or 60))
    await _kv_set(db, _bind_cd_key(p, user_id), "1", cd_ttl)

    sess = await get_bind_session(db, p, user_id)
    attempts = 1
    if sess:
        attempts = int(sess.get("attempts") or 0) + 1
        rem_ttl = max(1, int(sess["expires_in_seconds"]))
        payload = {
            "code": sess["code"],
            "username": sess.get("username"),
            "created_at": sess["created_at"],
            "expires_at": sess["expires_at"],
            "attempts": attempts,
        }
        await _kv_set(db, _bind_key(p, user_id), json.dumps(payload), rem_ttl)

    return {
        "retry_after_seconds": cd_ttl,
        "attempts": attempts,
        "max_attempts": max_attempts,
        "attempts_exhausted": attempts >= max_attempts,
    }


# =====================================================================
# B. Server-Enforced Task Start Countdown
# =====================================================================
def _task_start_key(user_id: int, task_id: int) -> str:
    return f"tm:task_start:{int(user_id)}:{int(task_id)}"


async def record_task_start(
    db: Any,
    user_id: int,
    task_id: int,
    required_seconds: int = 30,
) -> dict[str, Any]:
    """
    Record task start using SET NX EX 3600 so clicking Start twice
    does NOT reset the user's already-elapsed countdown.
    """
    req = max(0, int(required_seconds or 0))
    now = time.time()
    key = _task_start_key(user_id, task_id)
    payload = json.dumps({"started_at": now, "required_seconds": req})
    await _kv_set(db, key, payload, ttl=3600, nx=True)

    raw, _ = await _kv_get(db, key)
    started_at = now
    if raw:
        try:
            data = json.loads(raw)
            started_at = float(data.get("started_at") or now)
        except Exception:
            started_at = now

    unlock_at = started_at + req
    rem = max(0, int(math.ceil(unlock_at - time.time())))
    return {
        "started": True,
        "started_at": int(started_at),
        "required_seconds": req,
        "unlock_at": int(math.ceil(unlock_at)),
        "remaining_seconds": rem,
        "can_submit": rem == 0,
    }


async def check_task_start_ready(
    db: Any,
    user_id: int,
    task_id: int,
    required_seconds: int = 30,
) -> dict[str, Any]:
    req = max(0, int(required_seconds or 0))
    raw, _ = await _kv_get(db, _task_start_key(user_id, task_id))
    if not raw:
        return {
            "started": False,
            "needs_start": True,
            "can_submit": False,
            "remaining_seconds": req,
            "required_seconds": req,
        }
    try:
        data = json.loads(raw)
        started_at = float(data.get("started_at") or 0)
    except Exception:
        started_at = 0.0

    unlock_at = started_at + req
    rem = max(0, int(math.ceil(unlock_at - time.time())))
    return {
        "started": True,
        "needs_start": False,
        "can_submit": rem == 0,
        "remaining_seconds": rem,
        "required_seconds": req,
        "unlock_at": int(math.ceil(unlock_at)),
    }


async def clear_task_start(db: Any, user_id: int, task_id: int) -> None:
    await _kv_del(db, _task_start_key(user_id, task_id))


# =====================================================================
# C. Failed Task Verification Cooldown & Burst Lock
# =====================================================================
def _task_fail_cd_key(user_id: int, task_id: int) -> str:
    return f"tm:task_fail_cd:{int(user_id)}:{int(task_id)}"


async def set_task_fail_cooldown(
    db: Any,
    user_id: int,
    task_id: int,
    cooldown_seconds: int = 120,
) -> int:
    ttl_i = max(5, int(cooldown_seconds or 120))
    await _kv_set(db, _task_fail_cd_key(user_id, task_id), "1", ttl=ttl_i)
    return ttl_i


async def get_task_fail_cooldown(db: Any, user_id: int, task_id: int) -> int:
    return await _kv_ttl(db, _task_fail_cd_key(user_id, task_id))


async def clear_task_fail_cooldown(db: Any, user_id: int, task_id: int) -> None:
    await _kv_del(db, _task_fail_cd_key(user_id, task_id))


async def acquire_verify_burst_lock(db: Any, user_id: int, ttl_seconds: int = 5) -> bool:
    key = f"tm:verify_burst:{int(user_id)}"
    return await _kv_set(db, key, "1", ttl=max(1, int(ttl_seconds or 5)), nx=True)
