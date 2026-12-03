import hashlib
import hmac
import ipaddress
import logging
import time
import uuid
from datetime import datetime, timezone
from typing import Any, Optional

import httpx

from config import config
from db import Database

logger = logging.getLogger(__name__)

DEVICE_COOKIE_NAME = "tm_did"
DEVICE_COOKIE_MAX_AGE = 365 * 24 * 3600  # 1 year
VPN_CACHE_TTL_SECONDS = 24 * 3600  # 24 hours
VPN_CACHE_PREFIX = "af:vpn:"
BLOCKED_DEVICE_CLAIMS_PREFIX = "af:blocked_claims:"

# In-memory fallback caches when Redis is unavailable
_vpn_cache_fallback: dict[str, tuple[bool, float]] = {}
_blocked_claims_fallback: dict[str, int] = {}

CONFLICT_IDENTITY_ERROR = (
    "This wallet / UID / social account is already permanently linked to another Task Mine account."
)


# ------------------------------------------------------------------
# Layer 1 — Signed Persistent Device Token (`device_id`)
# ------------------------------------------------------------------
def _device_signing_secret() -> bytes:
    raw = f"{config.bot_token}:{config.webhook_secret}:taskmine_device_lock_v1"
    return hashlib.sha256(raw.encode("utf-8")).digest()


def _sign_device_body(body: str) -> str:
    return hmac.new(
        _device_signing_secret(),
        body.encode("ascii"),
        hashlib.sha256,
    ).hexdigest()[:24]


def generate_device_id() -> str:
    """Issue a new server-signed persistent device token: `tm_dev_<uuid>.<hmac>`."""
    body = f"tm_dev_{uuid.uuid4().hex}"
    sig = _sign_device_body(body)
    return f"{body}.{sig}"


def verify_device_id(token: Optional[str]) -> Optional[str]:
    """Validate signature on a device token. Returns normalized token or None."""
    if not token or not isinstance(token, str):
        return None
    cleaned = token.strip()
    if not cleaned.startswith("tm_dev_") or "." not in cleaned:
        return None
    parts = cleaned.split(".", 1)
    if len(parts) != 2:
        return None
    body, sig = parts
    if len(body) < 15 or len(body) > 80 or len(sig) != 24:
        return None
    expected = _sign_device_body(body)
    if not hmac.compare_digest(expected, sig):
        return None
    return cleaned


async def resolve_or_issue_device_id(
    db: Database,
    cookie_token: Optional[str],
    header_token: Optional[str],
) -> tuple[str, bool]:
    """
    Validate cookie (`tm_did`) and header (`X-Device-Id`) tokens.
    If both are valid and differ, prefer the earliest valid token already registered
    in `user_devices` so evasion by clearing one store cannot reset identity.
    Returns `(device_id, needs_cookie_set)`.
    """
    valid_cookie = verify_device_id(cookie_token)
    valid_header = verify_device_id(header_token)

    if valid_cookie and valid_header:
        if valid_cookie == valid_header:
            return valid_cookie, False
        earliest = await db.get_earliest_registered_device_id([valid_cookie, valid_header])
        chosen = earliest or valid_cookie
        return chosen, (chosen != valid_cookie)

    if valid_cookie:
        return valid_cookie, False

    if valid_header:
        return valid_header, True

    return generate_device_id(), True


# ------------------------------------------------------------------
# Layer 4 — Lightweight Cached VPN / Datacenter Proxy Check
# ------------------------------------------------------------------
def _is_public_ip(ip_address: str) -> bool:
    try:
        ip_obj = ipaddress.ip_address(ip_address.strip())
        return not (
            ip_obj.is_private
            or ip_obj.is_loopback
            or ip_obj.is_reserved
            or ip_obj.is_multicast
            or ip_obj.is_link_local
        )
    except ValueError:
        return False


async def check_ip_vpn_proxy(db: Database, ip_address: Optional[str]) -> bool:
    """
    Check if an IP is a VPN/Proxy/Datacenter via ip-api.com with 24h Redis cache
    and strict 2s timeout. Always fails open (returns False) on timeout or error.
    """
    if not ip_address:
        return False
    ip_clean = ip_address.strip()
    if not _is_public_ip(ip_clean):
        return False

    cache_key = f"{VPN_CACHE_PREFIX}{ip_clean}"

    # 1. Check Redis cache
    if db.redis:
        try:
            cached = await db.redis.get(cache_key)
            if cached is not None:
                return cached == "1"
        except Exception as exc:
            logger.debug("VPN Redis cache get failed for %s: %s", ip_clean, exc)
    else:
        entry = _vpn_cache_fallback.get(ip_clean)
        if entry and entry[1] > time.monotonic():
            return entry[0]

    # 2. Live lookup with 2s timeout (fail-open)
    is_vpn = False
    try:
        async with httpx.AsyncClient(timeout=2.0) as client:
            resp = await client.get(
                f"http://ip-api.com/json/{ip_clean}",
                params={"fields": "status,proxy,hosting"},
            )
            if resp.status_code == 200:
                payload = resp.json()
                if payload.get("status") == "success":
                    is_vpn = bool(payload.get("proxy")) or bool(payload.get("hosting"))
    except Exception as exc:
        logger.debug("VPN check fail-open for %s: %s", ip_clean, exc)
        return False

    # 3. Cache result for 24h
    if db.redis:
        try:
            await db.redis.set(cache_key, "1" if is_vpn else "0", ex=VPN_CACHE_TTL_SECONDS)
        except Exception:
            pass
    else:
        if len(_vpn_cache_fallback) > 5000:
            _vpn_cache_fallback.clear()
        _vpn_cache_fallback[ip_clean] = (is_vpn, time.monotonic() + VPN_CACHE_TTL_SECONDS)

    return is_vpn


# ------------------------------------------------------------------
# Blocked Device Claims Daily Counter
# ------------------------------------------------------------------
def _today_utc_str() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


async def increment_blocked_device_claims_today(db: Database) -> None:
    day = _today_utc_str()
    key = f"{BLOCKED_DEVICE_CLAIMS_PREFIX}{day}"
    if db.redis:
        try:
            val = await db.redis.incr(key)
            if val == 1:
                await db.redis.expire(key, 48 * 3600)
            return
        except Exception:
            pass
    _blocked_claims_fallback[day] = _blocked_claims_fallback.get(day, 0) + 1


async def get_blocked_device_claims_today(db: Database) -> int:
    day = _today_utc_str()
    key = f"{BLOCKED_DEVICE_CLAIMS_PREFIX}{day}"
    if db.redis:
        try:
            raw = await db.redis.get(key)
            if raw is not None:
                return int(raw)
        except Exception:
            pass
    return _blocked_claims_fallback.get(day, 0)


# ------------------------------------------------------------------
# Layer 1 + 2 + 4 — Session Evaluation on Auth / Bootstrap
# ------------------------------------------------------------------
def _clean_hardware_hash(raw: Optional[str]) -> Optional[str]:
    if not raw or not isinstance(raw, str):
        return None
    cleaned = raw.strip().lower()
    if len(cleaned) < 8 or len(cleaned) > 128:
        return None
    return cleaned


async def evaluate_user_session(
    db: Database,
    user_id: int,
    device_id: str,
    hardware_hash: Optional[str] = None,
    ip_address: Optional[str] = None,
    user_agent: Optional[str] = None,
) -> dict[str, Any]:
    """
    Record `(user_id, device_id, hardware_hash, ip_address, user_agent)` in `user_devices`,
    evaluate Multi-Layer Anti-Fraud signals (Device Cluster, IP + Hardware/Referral,
    Self-Referral Hardware, VPN/Proxy), and update `users` trust/risk fields safely.
    Never overwrites an Admin `'whitelisted'` account.
    """
    hw_clean = _clean_hardware_hash(hardware_hash)
    ip_clean = (ip_address or "").strip() or None
    ua_clean = (user_agent or "").strip()[:300] or None

    # Always record device touch & primary_device_id / hardware_hash
    try:
        await db.upsert_user_device(
            user_id=user_id,
            device_id=device_id,
            hardware_hash=hw_clean,
            ip_address=ip_clean,
            user_agent=ua_clean,
        )
    except Exception as exc:
        logger.warning("upsert_user_device failed for user %s: %s", user_id, exc)
        return {"device_id": device_id, "trust_status": "organic", "risk_score": 0}

    settings = await db.get_all_settings()
    if settings.get("antifraud_enabled", "true").lower() != "true":
        user = await db.get_user(user_id)
        return {
            "device_id": device_id,
            "trust_status": (user or {}).get("trust_status") or "organic",
            "risk_score": int((user or {}).get("risk_score") or 0),
        }

    user = await db.get_user(user_id)
    if not user:
        return {"device_id": device_id, "trust_status": "organic", "risk_score": 0}

    current_trust = (user.get("trust_status") or "organic").lower()
    referrer_id = user.get("referrer_id")

    computed_risk = 0
    should_mark_duplicate = False
    detected_reason: Optional[str] = None
    primary_user_id: Optional[int] = user.get("primary_user_id")
    is_vpn_flagged = bool(user.get("is_vpn_flagged", False))

    layer_device_ok = True
    layer_hardware_ok = True
    layer_network_ok = True

    # --- Layer 1: Persistent Device Token Cluster ---
    try:
        device_users = await db.get_users_for_device(device_id)
        if device_users:
            earliest_uid = int(device_users[0])
            if earliest_uid != int(user_id):
                computed_risk += 60
                should_mark_duplicate = True
                layer_device_ok = False
                detected_reason = "shared_device"
                primary_user_id = earliest_uid
    except Exception as exc:
        logger.debug("Layer 1 device cluster check failed for %s: %s", user_id, exc)

    # --- Layer 2: Hardware Fingerprint & Same-Phone Self-Referral Check ---
    if referrer_id:
        try:
            same_device_with_ref = await db.users_share_device(user_id, int(referrer_id))
            same_hw_with_ref = (
                await db.user_has_hardware_hash(int(referrer_id), hw_clean)
                if hw_clean
                else False
            )
            if same_device_with_ref or same_hw_with_ref:
                computed_risk += 55
                should_mark_duplicate = True
                layer_hardware_ok = False
                if same_device_with_ref:
                    layer_device_ok = False
                detected_reason = "self_referral_same_phone"
                primary_user_id = int(referrer_id)
        except Exception as exc:
            logger.debug("Layer 2 self-referral phone check failed for %s: %s", user_id, exc)

    # --- Layer 3: Network, Shared IP (24h) & VPN/Proxy Check ---
    if (
        ip_clean
        and _is_public_ip(ip_clean)
        and settings.get("antifraud_ip_duplicate_detection", "true").lower() == "true"
    ):
        try:
            recent_ip_rows = await db.get_recent_ip_device_peers(ip_clean, exclude_user_id=user_id, hours=24)
            if recent_ip_rows:
                peer_ids = {int(r["user_id"]) for r in recent_ip_rows}
                earliest_ip_uid = int(recent_ip_rows[0]["user_id"])
                hw_match = bool(
                    hw_clean
                    and any((r.get("hardware_hash") or "").lower() == hw_clean for r in recent_ip_rows)
                )
                ref_link = bool(
                    (referrer_id and int(referrer_id) in peer_ids)
                    or any(r.get("referrer_id") == int(user_id) for r in recent_ip_rows)
                )

                if hw_match or ref_link:
                    computed_risk += 50
                    should_mark_duplicate = True
                    layer_network_ok = False
                    if hw_match:
                        layer_hardware_ok = False
                    if not detected_reason:
                        detected_reason = "shared_ip"
                    if not primary_user_id:
                        primary_user_id = earliest_ip_uid
                else:
                    # Same IP alone with different hardware (e.g., family Wi-Fi)
                    computed_risk += 20
                    # Mark duplicate only if >2 distinct accounts share IP within 24h (>= 2 other peers)
                    if len(peer_ids) >= 2:
                        should_mark_duplicate = True
                        layer_network_ok = False
                        if not detected_reason:
                            detected_reason = "shared_ip"
                        if not primary_user_id:
                            primary_user_id = earliest_ip_uid
        except Exception as exc:
            logger.debug("Layer 3 IP check failed for %s: %s", user_id, exc)

    if (
        ip_clean
        and _is_public_ip(ip_clean)
        and settings.get("antifraud_vpn_check_enabled", "true").lower() == "true"
    ):
        try:
            vpn_hit = await check_ip_vpn_proxy(db, ip_clean)
            if vpn_hit:
                is_vpn_flagged = True
                computed_risk += 30
                should_mark_duplicate = True
                layer_network_ok = False
                if not detected_reason:
                    detected_reason = "vpn_proxy"
        except Exception as exc:
            logger.debug("Layer 3 VPN check failed for %s: %s", user_id, exc)

    # Persist risk/trust updates idempotently (never downgrade 'whitelisted')
    new_trust = current_trust
    if should_mark_duplicate and current_trust != "whitelisted":
        new_trust = "duplicate"

    effective_reason = detected_reason or user.get("duplicate_reason")

    try:
        await db.update_user_antifraud_state(
            user_id=user_id,
            trust_status=new_trust if new_trust != current_trust else None,
            duplicate_reason=detected_reason if (should_mark_duplicate and current_trust != "whitelisted") else None,
            primary_user_id=primary_user_id if (should_mark_duplicate and current_trust != "whitelisted") else None,
            min_risk_score=min(100, computed_risk),
            is_vpn_flagged=is_vpn_flagged,
        )
    except Exception as exc:
        logger.warning("update_user_antifraud_state failed for %s: %s", user_id, exc)

    is_organic = new_trust != "duplicate"
    if is_organic:
        layers = {
            "device": True,
            "hardware": True,
            "network": True,
            "referral": True,
        }
        reason_label = "Verified Organic Device"
    else:
        if effective_reason == "shared_device":
            layer_device_ok = False
        elif effective_reason in ("self_referral_same_phone", "self_referral_hw"):
            layer_hardware_ok = False
        elif effective_reason in ("shared_ip", "vpn_proxy"):
            layer_network_ok = False
        layers = {
            "device": layer_device_ok,
            "hardware": layer_hardware_ok,
            "network": layer_network_ok,
            "referral": False,
        }
        reason_map = {
            "shared_device": "Duplicate Device Detected — This device is already linked to another Task Mine account.",
            "self_referral_same_phone": "Duplicate Device Detected — Self-referral from the same phone hardware is not allowed.",
            "self_referral_hw": "Duplicate Device Detected — Matching phone hardware detected with referrer.",
            "shared_ip": "Duplicate Network Detected — Multiple accounts registered from this network.",
            "vpn_proxy": "VPN / Proxy Detected — Please disable VPN or datacenter proxies.",
            "shared_payout": "Duplicate Identity Detected — Payout wallet or social account is linked to another user.",
        }
        reason_label = reason_map.get(
            str(effective_reason or ""),
            "Duplicate Device Detected — Referral rewards and organic-only tasks are disabled.",
        )

    return {
        "device_id": device_id,
        "trust_status": new_trust,
        "duplicate_reason": effective_reason,
        "reason_label": reason_label,
        "risk_score": min(100, max(int(user.get("risk_score") or 0), computed_risk)),
        "is_vpn_flagged": is_vpn_flagged,
        "layers": layers,
    }


# ------------------------------------------------------------------
# Layer 3 — Permanent Payout & Social Account History Lock
# ------------------------------------------------------------------
def normalize_identity_value(identity_type: str, identity_value: str) -> str:
    cleaned = (identity_value or "").strip()
    if identity_type in ("x_account", "tiktok_account"):
        cleaned = cleaned.lstrip("@").strip()
    return cleaned.lower()


async def check_and_lock_identity(
    db: Database,
    user_id: int,
    identity_type: str,
    identity_value: str,
) -> tuple[bool, Optional[int]]:
    """
    Check `payout_identity_locks` for `(identity_type, normalized_value)`.
    - If locked to a different `owner_user_id`:
      increments risk_score += 40, marks current account `'duplicate'` (`'shared_payout'`)
      unless `'whitelisted'`, and returns `(False, owner_user_id)`.
    - If unused (or owned by `user_id`):
      inserts permanent lock row and returns `(True, None)`.
    """
    settings = await db.get_all_settings()
    if (
        settings.get("antifraud_enabled", "true").lower() != "true"
        or settings.get("antifraud_payout_history_lock", "true").lower() != "true"
    ):
        return True, None

    norm_val = normalize_identity_value(identity_type, identity_value)
    if not norm_val:
        return True, None

    owner_id = await db.claim_or_get_payout_identity_lock(
        identity_type=identity_type,
        identity_value=norm_val,
        user_id=user_id,
    )
    if owner_id is not None and int(owner_id) != int(user_id):
        try:
            await db.flag_shared_payout_conflict(
                user_id=user_id,
                conflict_owner_id=int(owner_id),
            )
        except Exception as exc:
            logger.warning("flag_shared_payout_conflict failed for %s: %s", user_id, exc)
        return False, int(owner_id)

    return True, None


# ------------------------------------------------------------------
# Referral & Commission Anti-Fraud Guard
# ------------------------------------------------------------------
async def should_block_referral_bonus(
    db: Database,
    referee_id: int,
    referrer_id: Optional[int] = None,
) -> tuple[bool, Optional[str]]:
    """
    Determine whether referral signup bonus or lifetime task commission should be blocked
    for `referee_id`. Respects Admin `'whitelisted'` overrides.
    """
    settings = await db.get_all_settings()
    if (
        settings.get("antifraud_enabled", "true").lower() != "true"
        or settings.get("antifraud_block_dup_referrals", "true").lower() != "true"
    ):
        return False, None

    referee = await db.get_user(referee_id)
    if not referee:
        return False, None

    trust_status = (referee.get("trust_status") or "organic").lower()
    if trust_status == "whitelisted":
        return False, None

    if trust_status == "duplicate":
        reason = referee.get("duplicate_reason") or "duplicate_account"
        return True, reason

    eff_referrer_id = int(referrer_id or referee.get("referrer_id") or 0)
    if eff_referrer_id > 0:
        try:
            if await db.users_share_device(referee_id, eff_referrer_id):
                return True, "shared_device_referral"
            if await db.users_share_hardware_and_ip(referee_id, eff_referrer_id):
                return True, "self_referral_hw_ip"
        except Exception as exc:
            logger.debug("Referral device/hw check failed for %s -> %s: %s", eff_referrer_id, referee_id, exc)

    return False, None


# ------------------------------------------------------------------
# Per-Task Organic Filter & 1-Claim-Per-Device Guard
# ------------------------------------------------------------------
async def check_task_antifraud_eligibility(
    db: Database,
    user: dict[str, Any],
    task: dict[str, Any],
    device_id: Optional[str] = None,
) -> tuple[bool, Optional[str]]:
    """
    Server-side guard executed before verifying/claiming a task.
    Returns `(allowed, error_message)`.
    """
    settings = await db.get_all_settings()
    if settings.get("antifraud_enabled", "true").lower() != "true":
        return True, None

    if bool(task.get("allow_duplicates", False)):
        return True, None

    trust_status = (user.get("trust_status") or "organic").lower()
    if trust_status == "duplicate":
        return False, "This task is restricted to verified organic accounts."

    eff_device_id = device_id or user.get("primary_device_id")
    if (
        settings.get("antifraud_one_claim_per_device", "true").lower() == "true"
        and eff_device_id
    ):
        claimed_by = await db.get_task_device_claim_owner(int(task["id"]), eff_device_id)
        if claimed_by is not None and int(claimed_by) != int(user["user_id"]):
            await increment_blocked_device_claims_today(db)
            return False, "This task has already been completed on this device."

    return True, None
