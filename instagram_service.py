import logging
import re
import time
from typing import Any, Optional
from urllib.parse import urlparse

import httpx

import rate_limit_service as rls

logger = logging.getLogger(__name__)

HIKERAPI_BASE_URL = "https://api.hikerapi.com"
_TIMEOUT = 15.0


def _clean_ig_username(raw: str) -> str:
    s = (raw or "").strip()
    if "instagram.com/" in s.lower():
        try:
            path = urlparse(s if s.startswith("http") else f"https://{s}").path
            parts = [p for p in path.split("/") if p]
            if parts and parts[0].lower() not in ("p", "reel", "reels", "stories", "tv", "explore"):
                s = parts[0]
        except Exception:
            pass
    s = s.lstrip("@").split("?")[0].split("/")[0].strip().lower()
    return re.sub(r"[^a-z0-9._]", "", s)


def _headers(api_key: str) -> dict[str, str]:
    return {
        "x-access-key": api_key.strip(),
        "accept": "application/json",
    }


def _normalize_ig_user(raw_data: Any) -> Optional[dict[str, Any]]:
    if not isinstance(raw_data, dict):
        return None
    u = raw_data.get("user") if isinstance(raw_data.get("user"), dict) else raw_data
    if not isinstance(u, dict):
        return None
    pk = u.get("pk") or u.get("id") or u.get("user_id")
    username = u.get("username")
    if not pk or not username:
        return None
    return {
        "ig_user_id": str(pk),
        "username": str(username).strip().lstrip("@").lower(),
        "full_name": str(u.get("full_name") or "").strip(),
        "biography": str(u.get("biography") or ""),
        "is_private": bool(u.get("is_private", False)),
        "follower_count": int(u.get("follower_count") or 0),
        "following_count": int(u.get("following_count") or 0),
        "media_count": int(u.get("media_count") or 0),
        "is_verified": bool(u.get("is_verified", False)),
        "profile_pic_url": str(u.get("profile_pic_url") or u.get("hd_profile_pic_url_info", {}).get("url") or "").strip() or None,
    }


async def fetch_ig_user_by_username(api_key: str, username: str) -> Optional[dict[str, Any]]:
    clean = _clean_ig_username(username)
    if not clean or not api_key.strip():
        return None
    url = f"{HIKERAPI_BASE_URL}/v2/user/by/username"
    try:
        async with httpx.AsyncClient(timeout=_TIMEOUT) as client:
            resp = await client.get(url, headers=_headers(api_key), params={"username": clean})
        if resp.status_code != 200:
            logger.warning("HikerAPI /v2/user/by/username(%s) HTTP %s", clean, resp.status_code)
            return None
        return _normalize_ig_user(resp.json())
    except Exception as exc:
        logger.warning("HikerAPI fetch_ig_user_by_username(%s) error: %s", clean, exc)
        return None


async def verify_ig_bind(db: Any, user_id: int, raw_username: str) -> dict[str, Any]:
    settings = await db.get_all_settings()
    if str(settings.get("instagram_enabled", "false")).strip().lower() != "true":
        return {"ok": False, "error": "Instagram verification is currently disabled by admin."}

    api_key = (settings.get("hikerapi_api_key") or "").strip()
    if not api_key:
        return {"ok": False, "error": "Instagram HikerAPI key is not configured."}

    cd_rem = await rls.get_bind_verify_cooldown(db, "instagram", user_id)
    if cd_rem > 0:
        return {
            "ok": False,
            "rate_limited": True,
            "retry_after_seconds": cd_rem,
            "error": f"Please wait {cd_rem}s before retrying Instagram verification.",
        }

    sess = await rls.get_bind_session(db, "instagram", user_id)
    if not sess or not sess.get("code"):
        return {
            "ok": False,
            "error": "Your 15-minute verification code expired. Please generate a new code.",
        }

    clean_username = _clean_ig_username(raw_username or sess.get("username") or "")
    if not clean_username:
        return {"ok": False, "error": "Please enter a valid Instagram username."}

    cooldown_sec = int(settings.get("social_bind_verify_cooldown_seconds", "60") or 60)

    ig_user = await fetch_ig_user_by_username(api_key, clean_username)
    if not ig_user:
        fail_info = await rls.record_bind_verify_failure(db, "instagram", user_id, cooldown_sec)
        return {
            "ok": False,
            "retry_after_seconds": fail_info["retry_after_seconds"],
            "error": f"Instagram account @{clean_username} not found or HikerAPI unavailable.",
        }

    if ig_user["is_private"]:
        fail_info = await rls.record_bind_verify_failure(db, "instagram", user_id, cooldown_sec)
        return {
            "ok": False,
            "retry_after_seconds": fail_info["retry_after_seconds"],
            "error": "Your Instagram profile must be Public to connect & verify tasks.",
        }

    code = str(sess["code"]).upper()
    if code not in ig_user["biography"].upper():
        fail_info = await rls.record_bind_verify_failure(db, "instagram", user_id, cooldown_sec)
        return {
            "ok": False,
            "retry_after_seconds": fail_info["retry_after_seconds"],
            "error": f"Code {code} was not found in @{clean_username}'s Instagram bio.",
        }

    min_followers = int(settings.get("instagram_min_followers", "0") or 0)
    min_posts = int(settings.get("instagram_min_posts", "0") or 0)
    if ig_user["follower_count"] < min_followers:
        fail_info = await rls.record_bind_verify_failure(db, "instagram", user_id, cooldown_sec)
        return {
            "ok": False,
            "retry_after_seconds": fail_info["retry_after_seconds"],
            "error": f"Your Instagram account needs at least {min_followers} followers.",
        }
    if ig_user["media_count"] < min_posts:
        fail_info = await rls.record_bind_verify_failure(db, "instagram", user_id, cooldown_sec)
        return {
            "ok": False,
            "retry_after_seconds": fail_info["retry_after_seconds"],
            "error": f"Your Instagram account needs at least {min_posts} posts.",
        }

    existing_owner = await db.get_instagram_account_by_ig_id(ig_user["ig_user_id"])
    if existing_owner and int(existing_owner["user_id"]) != int(user_id):
        return {
            "ok": False,
            "error": "This Instagram account is already linked to another Task Mine user.",
        }

    saved = await db.upsert_user_instagram_account(
        user_id=user_id,
        ig_user_id=ig_user["ig_user_id"],
        username=ig_user["username"],
        full_name=ig_user["full_name"],
        follower_count=ig_user["follower_count"],
        following_count=ig_user["following_count"],
        media_count=ig_user["media_count"],
        is_private=ig_user["is_private"],
        is_verified=ig_user["is_verified"],
        profile_pic_url=ig_user["profile_pic_url"],
    )
    await rls.clear_bind_session(db, "instagram", user_id)
    return {"ok": True, "account": saved}


async def verify_ig_follow_task(
    api_key: str,
    worker_ig_user_id: str,
    target_username: str,
) -> bool:
    target_clean = _clean_ig_username(target_username)
    if not target_clean or not worker_ig_user_id or not api_key.strip():
        return False

    url = f"{HIKERAPI_BASE_URL}/v1/user/following/search"
    try:
        async with httpx.AsyncClient(timeout=_TIMEOUT) as client:
            resp = await client.get(
                url,
                headers=_headers(api_key),
                params={"user_id": str(worker_ig_user_id), "query": target_clean},
            )
        if resp.status_code != 200:
            logger.warning("HikerAPI following/search HTTP %s", resp.status_code)
            return False
        data = resp.json()
        users = data.get("users") if isinstance(data, dict) else (data if isinstance(data, list) else [])
        if not isinstance(users, list):
            return False
        for u in users:
            if isinstance(u, dict) and str(u.get("username") or "").strip().lower() == target_clean:
                return True
        return False
    except Exception as exc:
        logger.warning("HikerAPI verify_ig_follow_task error: %s", exc)
        return False


async def resolve_ig_media_pk(api_key: str, post_url: str) -> Optional[str]:
    clean_url = (post_url or "").strip()
    if not clean_url or not api_key.strip():
        return None
    url = f"{HIKERAPI_BASE_URL}/v2/media/by/url"
    try:
        async with httpx.AsyncClient(timeout=_TIMEOUT) as client:
            resp = await client.get(url, headers=_headers(api_key), params={"url": clean_url})
        if resp.status_code != 200:
            logger.warning("HikerAPI /v2/media/by/url HTTP %s", resp.status_code)
            return None
        data = resp.json()
        if isinstance(data, dict):
            media = data.get("media_or_ad") or data.get("media") or data
            if isinstance(media, dict):
                pk = media.get("pk") or media.get("id")
                if pk:
                    return str(pk).split("_")[0]
        return None
    except Exception as exc:
        logger.warning("HikerAPI resolve_ig_media_pk error: %s", exc)
        return None


async def verify_ig_comment_task(
    api_key: str,
    media_pk: str,
    worker_ig_user_id: str,
    worker_username: str,
    required_keyword: Optional[str] = None,
) -> bool:
    if not media_pk or not api_key.strip():
        return False
    url = f"{HIKERAPI_BASE_URL}/v2/media/comments"
    worker_uname_l = (worker_username or "").strip().lstrip("@").lower()
    kw_l = (required_keyword or "").strip().lower()
    try:
        async with httpx.AsyncClient(timeout=_TIMEOUT) as client:
            resp = await client.get(url, headers=_headers(api_key), params={"id": str(media_pk)})
        if resp.status_code != 200:
            logger.warning("HikerAPI /v2/media/comments HTTP %s", resp.status_code)
            return False
        data = resp.json()
        comments = []
        if isinstance(data, dict):
            comments = data.get("comments") or data.get("items") or []
        elif isinstance(data, list):
            comments = data
        if not isinstance(comments, list):
            return False

        for c in comments:
            if not isinstance(c, dict):
                continue
            cu = c.get("user") if isinstance(c.get("user"), dict) else {}
            cu_pk = str(cu.get("pk") or cu.get("id") or "")
            cu_uname = str(cu.get("username") or "").strip().lstrip("@").lower()
            if (worker_ig_user_id and cu_pk == str(worker_ig_user_id)) or (worker_uname_l and cu_uname == worker_uname_l):
                if kw_l:
                    txt = str(c.get("text") or "").lower()
                    if kw_l not in txt:
                        continue
                return True
        return False
    except Exception as exc:
        logger.warning("HikerAPI verify_ig_comment_task error: %s", exc)
        return False


async def test_hikerapi_connection(api_key: str) -> dict[str, Any]:
    if not (api_key or "").strip():
        return {"ok": False, "error": "HikerAPI key is empty."}
    t0 = time.monotonic()
    u = await fetch_ig_user_by_username(api_key, "instagram")
    ms = int((time.monotonic() - t0) * 1000)
    if not u:
        return {"ok": False, "latency_ms": ms, "error": "Could not fetch @instagram profile (check API key)."}
    return {
        "ok": True,
        "latency_ms": ms,
        "sample_username": u["username"],
        "follower_count": u["follower_count"],
    }
