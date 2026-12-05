import base64
import hashlib
import hmac
import json
import logging
import time
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any, Optional
from urllib.parse import urlsplit

from aiogram import Bot
from fastapi import APIRouter, Depends, Header, HTTPException, Request
from pydantic import BaseModel, Field

from config import config
from db import Database
from order_service import (
    OrderServiceError,
    calculate_order_quote,
    notify_admins_new_paid_order,
    notify_client_payment_submitted,
    verify_main_bot_admin,
)
from verify_web import validate_telegram_init_data
from xrocket_service import (
    create_xrocket_deposit_invoice,
    get_order_deposit_config,
    verify_deposit_invoice_live,
)

logger = logging.getLogger(__name__)

ORDER_JWT_TTL_SECONDS = 3600  # 60 minutes
ORDER_JWT_SCOPE = "order_client"


# ------------------------------------------------------------------
# Independent HS256 JWT for Order Marketplace Clients
# ------------------------------------------------------------------
def _order_jwt_secret() -> bytes:
    token_part = config.order_bot_token or config.bot_token
    raw = f"{token_part}:{config.webhook_secret}:taskmine_order_jwt"
    return hashlib.sha256(raw.encode("utf-8")).digest()


def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64url_decode(data: str) -> bytes:
    padding = "=" * (-len(data) % 4)
    return base64.urlsafe_b64decode(data + padding)


def create_order_jwt(user_id: int, ttl_seconds: int = ORDER_JWT_TTL_SECONDS) -> str:
    now = int(time.time())
    header = {"alg": "HS256", "typ": "JWT"}
    payload = {
        "sub": int(user_id),
        "scope": ORDER_JWT_SCOPE,
        "iat": now,
        "exp": now + ttl_seconds,
    }
    header_b64 = _b64url_encode(json.dumps(header, separators=(",", ":")).encode("utf-8"))
    payload_b64 = _b64url_encode(json.dumps(payload, separators=(",", ":")).encode("utf-8"))
    signing_input = f"{header_b64}.{payload_b64}".encode("ascii")
    sig = hmac.new(_order_jwt_secret(), signing_input, hashlib.sha256).digest()
    return f"{header_b64}.{payload_b64}.{_b64url_encode(sig)}"


def verify_order_jwt(token: str) -> Optional[int]:
    try:
        parts = token.strip().split(".")
        if len(parts) != 3:
            return None
        header_b64, payload_b64, sig_b64 = parts
        signing_input = f"{header_b64}.{payload_b64}".encode("ascii")
        expected_sig = hmac.new(_order_jwt_secret(), signing_input, hashlib.sha256).digest()
        received_sig = _b64url_decode(sig_b64)
        if not hmac.compare_digest(expected_sig, received_sig):
            return None

        header = json.loads(_b64url_decode(header_b64))
        if header.get("alg") != "HS256":
            return None

        payload = json.loads(_b64url_decode(payload_b64))
        if payload.get("scope") != ORDER_JWT_SCOPE:
            return None
        if int(payload.get("exp", 0)) <= int(time.time()):
            return None

        return int(payload["sub"])
    except Exception:
        return None


def _iso_utc(dt: Optional[datetime]) -> Optional[str]:
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).isoformat()


def _serialize_client(client: dict[str, Any]) -> dict[str, Any]:
    return {
        "user_id": int(client["user_id"]),
        "username": client.get("username") or "",
        "first_name": client.get("first_name") or "",
        "deposit_balance": float(Decimal(client.get("deposit_balance") or 0)),
        "total_deposited": float(Decimal(client.get("total_deposited") or 0)),
        "total_spent": float(Decimal(client.get("total_spent") or 0)),
        "total_orders": int(client.get("total_orders") or 0),
        "is_banned": bool(client.get("is_banned", False)),
    }


def _serialize_package(pkg: dict[str, Any]) -> dict[str, Any]:
    price_1k = Decimal(pkg.get("price_per_1k") or 0)
    unit = price_1k / Decimal("1000")
    presets_raw = str(pkg.get("presets_csv") or "100,250,500,1000,2500,5000")
    presets = [int(x.strip()) for x in presets_raw.split(",") if x.strip().isdigit()]
    return {
        "id": int(pkg["id"]),
        "slug": pkg["slug"],
        "platform": pkg["platform"],
        "action_type": pkg["action_type"],
        "title": pkg["title"],
        "description": pkg.get("description") or "",
        "price_per_1k": float(price_1k),
        "unit_price": float(unit),
        "default_worker_reward": float(Decimal(pkg.get("default_worker_reward") or 0)),
        "min_qty": int(pkg.get("min_qty") or 50),
        "max_qty": int(pkg.get("max_qty") or 50000),
        "presets_csv": presets_raw,
        "presets": presets,
        "is_active": bool(pkg.get("is_active", True)),
        "sort_order": int(pkg.get("sort_order") or 0),
    }


def _serialize_order(o: dict[str, Any]) -> dict[str, Any]:
    qty = int(o.get("quantity") or 0)
    max_slots = int(o.get("max_slots") or qty)
    completed = int(o.get("completed_count") or 0)
    progress_pct = round(min(100.0, (completed * 100.0) / max_slots), 1) if max_slots > 0 else 0.0
    return {
        "id": int(o["id"]),
        "order_code": o.get("order_code") or f"ORD-{1000 + int(o['id'])}",
        "package_id": o.get("package_id"),
        "package_title": o.get("package_title") or "",
        "platform": o.get("platform") or "",
        "action_type": o.get("action_type") or "",
        "task_title": o.get("task_title") or "",
        "target_url": o.get("target_url") or "",
        "target_chat_id": o.get("target_chat_id") or "",
        "target_username": o.get("target_username") or "",
        "instructions": o.get("instructions") or "",
        "quantity": qty,
        "quality_tier": o.get("quality_tier") or "organic",
        "retention_hours": int(o.get("retention_hours") or 0),
        "extra_options": o.get("extra_options") or {},
        "base_price_usdt": float(Decimal(o.get("base_price_usdt") or 0)),
        "addon_price_usdt": float(Decimal(o.get("addon_price_usdt") or 0)),
        "final_price_usdt": float(Decimal(o.get("final_price_usdt") or 0)),
        "payment_method": o.get("payment_method") or "",
        "payment_reference": o.get("payment_reference") or "",
        "status": o.get("status") or "awaiting_payment",
        "admin_note": o.get("admin_note") or "",
        "published_task_id": o.get("published_task_id"),
        "completed_count": completed,
        "max_slots": max_slots,
        "progress_pct": progress_pct,
        "paid_at": _iso_utc(o.get("paid_at")),
        "reviewed_at": _iso_utc(o.get("reviewed_at")),
        "created_at": _iso_utc(o.get("created_at")),
    }


# ------------------------------------------------------------------
# Request Models
# ------------------------------------------------------------------
class OrderAuthRequest(BaseModel):
    init_data: str


class OrderQuoteRequest(BaseModel):
    package_id: int
    quantity: int = Field(..., ge=1)
    quality_tier: str = "organic"
    retention_hours: int = 24
    extra_options: dict[str, Any] = Field(default_factory=dict)


class VerifyBotAdminRequest(BaseModel):
    target: Optional[str] = None
    target_url: Optional[str] = None


class CreateOrderRequest(BaseModel):
    package_id: int
    task_title: str = Field(..., min_length=3, max_length=120)
    target_url: str = Field(..., min_length=3, max_length=500)
    target_chat_id: Optional[str] = None
    target_username: Optional[str] = None
    instructions: Optional[str] = Field(default=None, max_length=500)
    quantity: int = Field(..., ge=1)
    quality_tier: str = "organic"
    retention_hours: int = 24
    extra_options: dict[str, Any] = Field(default_factory=dict)


class SubmitPaymentRequest(BaseModel):
    payment_method: str
    payment_reference: str = Field(..., min_length=4, max_length=160)


class CreateDepositRequest(BaseModel):
    amount_usdt: float = Field(..., gt=0)


# ------------------------------------------------------------------
# FastAPI Router Factory
# ------------------------------------------------------------------
def create_order_router(
    main_bot: Bot, order_bot: Optional[Bot], db: Database
) -> APIRouter:
    router = APIRouter(prefix="/api/order", tags=["Order Marketplace"])
    _cached_main_bot_username: dict[str, str] = {"username": ""}

    async def _get_main_bot_username() -> str:
        if _cached_main_bot_username["username"]:
            return _cached_main_bot_username["username"]
        try:
            me = await main_bot.get_me()
            if me and me.username:
                _cached_main_bot_username["username"] = me.username
        except Exception as exc:
            logger.debug("Could not fetch main_bot username: %s", exc)
        return _cached_main_bot_username["username"]

    async def get_current_client_id(
        authorization: Optional[str] = Header(default=None),
    ) -> int:
        if not authorization or not authorization.lower().startswith("bearer "):
            raise HTTPException(status_code=401, detail="Missing authorization token")
        token = authorization[7:].strip()
        uid = verify_order_jwt(token)
        if not uid:
            raise HTTPException(status_code=401, detail="Invalid or expired session token")
        client = await db.get_order_client(uid)
        if not client:
            raise HTTPException(status_code=401, detail="Client account not found")
        if client.get("is_banned"):
            raise HTTPException(status_code=403, detail="Your advertiser account is restricted.")
        return uid

    @router.post("/auth")
    async def order_auth(body: OrderAuthRequest) -> dict[str, Any]:
        if not config.order_bot_token:
            raise HTTPException(
                status_code=503,
                detail="Order Marketplace bot is not configured on this server.",
            )
        validated = validate_telegram_init_data(body.init_data, config.order_bot_token)
        tg_user = validated["user"]
        uid = int(validated["user_id"])

        client = await db.upsert_order_client(
            user_id=uid,
            username=tg_user.get("username"),
            first_name=tg_user.get("first_name"),
        )
        if client.get("is_banned"):
            raise HTTPException(status_code=403, detail="Your advertiser account is restricted.")

        token = create_order_jwt(uid)
        return {
            "ok": True,
            "token": token,
            "client": _serialize_client(client),
        }

    @router.get("/bootstrap")
    async def order_bootstrap(client_id: int = Depends(get_current_client_id)) -> dict[str, Any]:
        client = await db.get_order_client(client_id)
        if not client:
            raise HTTPException(status_code=404, detail="Client not found")

        packages = await db.list_order_packages(active_only=True)
        settings = await db.get_all_settings()
        my_orders = await db.list_client_orders_by_client(client_id, limit=50)
        orders_summary = {
            "total": len(my_orders),
            "awaiting_payment": sum(1 for o in my_orders if o.get("status") == "awaiting_payment"),
            "pending_review": sum(1 for o in my_orders if o.get("status") == "pending_review"),
            "live": sum(1 for o in my_orders if o.get("status") == "live"),
            "completed": sum(1 for o in my_orders if o.get("status") == "completed"),
        }
        main_bot_username = await _get_main_bot_username()

        organic_pct = float(Decimal(settings.get("order_organic_surcharge_pct", "25") or 25))
        ret_48 = float(Decimal(settings.get("order_tg_ret_48h_pct", "15") or 15))
        ret_72 = float(Decimal(settings.get("order_tg_ret_72h_pct", "30") or 30))
        ret_168 = float(Decimal(settings.get("order_tg_ret_168h_pct", "60") or 60))
        x_age_90 = float(Decimal(settings.get("order_x_age_90d_pct", "20") or 20))
        x_age_180 = float(Decimal(settings.get("order_x_age_180d_pct", "35") or 35))
        min_f_50 = float(Decimal(settings.get("order_min_followers_50_pct", "20") or 20))
        min_f_200 = float(Decimal(settings.get("order_min_followers_200_pct", "40") or 40))
        push_fee = float(Decimal(settings.get("order_priority_push_fee_usdt", "2.00") or 2))

        deposit_config = await get_order_deposit_config(db)

        return {
            "ok": True,
            "portal_enabled": settings.get("order_portal_enabled", "true").lower() == "true",
            "client": _serialize_client(client),
            "packages": [_serialize_package(p) for p in packages],
            "pricing_rules": {
                "organic_surcharge_pct": organic_pct,
                "order_organic_surcharge_pct": organic_pct,
                "tg_ret_48h_pct": ret_48,
                "tg_ret_72h_pct": ret_72,
                "tg_ret_168h_pct": ret_168,
                "x_age_90d_pct": x_age_90,
                "x_age_180d_pct": x_age_180,
                "min_followers_50_pct": min_f_50,
                "min_followers_200_pct": min_f_200,
                "priority_push_fee_usdt": push_fee,
            },
            "payment_info": {
                "bep20_address": settings.get("order_payment_bep20_address", ""),
                "binance_uid": settings.get("order_payment_binance_uid", ""),
                "note": settings.get("order_payment_note", ""),
            },
            "deposit_config": deposit_config,
            "main_bot_username": main_bot_username,
            "order_bot_username": config.order_bot_username,
            "orders_count": orders_summary["total"],
            "orders_summary": orders_summary,
        }

    @router.post("/quote")
    async def order_quote(
        body: OrderQuoteRequest,
        _client_id: int = Depends(get_current_client_id),
    ) -> dict[str, Any]:
        try:
            quote = await calculate_order_quote(
                db=db,
                package_id=body.package_id,
                quantity=body.quantity,
                quality_tier=body.quality_tier,
                retention_hours=body.retention_hours,
                extra_options=body.extra_options,
            )
            return {"ok": True, "quote": quote}
        except OrderServiceError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.message)

    @router.post("/verify-bot-admin")
    async def order_verify_bot_admin(
        body: VerifyBotAdminRequest,
        _client_id: int = Depends(get_current_client_id),
    ) -> dict[str, Any]:
        raw_target = (body.target_url or body.target or "").strip()
        return await verify_main_bot_admin(main_bot, raw_target)

    @router.post("/create")
    async def order_create(
        body: CreateOrderRequest,
        client_id: int = Depends(get_current_client_id),
    ) -> dict[str, Any]:
        settings = await db.get_all_settings()
        if settings.get("order_portal_enabled", "true").lower() != "true":
            raise HTTPException(
                status_code=503,
                detail="Order Marketplace is temporarily paused by Admin. Please try again later.",
            )

        try:
            quote = await calculate_order_quote(
                db=db,
                package_id=body.package_id,
                quantity=body.quantity,
                quality_tier=body.quality_tier,
                retention_hours=body.retention_hours,
                extra_options=body.extra_options,
            )
        except OrderServiceError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.message)

        extra = dict(body.extra_options or {})
        target_chat_id = (body.target_chat_id or "").strip() or None
        target_username = (body.target_username or "").strip().lstrip("@") or None

        # Enforce live main-bot admin check for Telegram public channel/group join orders
        if quote["platform"] == "telegram":
            check_target = target_chat_id or target_username or body.target_url
            check = await verify_main_bot_admin(main_bot, check_target)
            if not check.get("is_admin"):
                raise HTTPException(
                    status_code=400,
                    detail=check.get("message")
                    or "Main Task Mine bot must be added as an Administrator to your channel/group before ordering.",
                )
            target_chat_id = check.get("chat_id") or target_chat_id
            target_username = check.get("username") or target_username
            extra["bot_admin_verified"] = True

        order = await db.create_client_order(
            client_user_id=client_id,
            package_id=quote["package_id"],
            platform=quote["platform"],
            action_type=quote["action_type"],
            task_title=body.task_title.strip(),
            target_url=body.target_url.strip(),
            quantity=quote["quantity"],
            quality_tier=quote["quality_tier"],
            retention_hours=quote["retention_hours"],
            extra_options=extra,
            base_price_usdt=Decimal(str(quote["base_price_usdt"])),
            addon_price_usdt=Decimal(str(quote["addon_price_usdt"])),
            final_price_usdt=Decimal(str(quote["final_price_usdt"])),
            default_worker_reward=Decimal(str(quote["default_worker_reward"])),
            target_chat_id=target_chat_id,
            target_username=target_username,
            instructions=(body.instructions or "").strip() or None,
        )

        return {
            "ok": True,
            "order": _serialize_order(order),
            "invoice": {
                "order_id": int(order["id"]),
                "order_code": order["order_code"],
                "base_price_usdt": quote["base_price_usdt"],
                "addon_price_usdt": quote["addon_price_usdt"],
                "final_price_usdt": quote["final_price_usdt"],
                "addons": quote["addons"],
                "bep20_address": settings.get("order_payment_bep20_address", ""),
                "binance_uid": settings.get("order_payment_binance_uid", ""),
                "payment_note": settings.get("order_payment_note", ""),
            },
        }

    @router.post("/{order_id}/submit-payment")
    async def order_submit_payment(
        order_id: int,
        body: SubmitPaymentRequest,
        client_id: int = Depends(get_current_client_id),
    ) -> dict[str, Any]:
        method = (body.payment_method or "").strip().lower()
        if method not in ("bep20", "binance_uid"):
            raise HTTPException(
                status_code=400,
                detail="Payment method must be 'bep20' or 'binance_uid'.",
            )
        ref = body.payment_reference.strip()
        if len(ref) < 4:
            raise HTTPException(
                status_code=400,
                detail="Please provide a valid TxHash or Binance Pay Order ID.",
            )

        updated = await db.submit_client_order_payment(
            order_id=int(order_id),
            client_user_id=client_id,
            payment_method=method,
            payment_reference=ref,
        )
        if not updated:
            raise HTTPException(
                status_code=404,
                detail="Order not found or payment was already submitted.",
            )

        # Notify all Admins on MAIN BOT + receipt to Client on ORDER BOT
        await notify_admins_new_paid_order(main_bot, db, updated)
        await notify_client_payment_submitted(order_bot, updated)

        return {
            "ok": True,
            "order": _serialize_order(updated),
            "message": "Payment submitted! Our team will review and publish your campaign shortly.",
        }

    @router.get("/my-orders")
    async def order_my_orders(
        client_id: int = Depends(get_current_client_id),
    ) -> dict[str, Any]:
        orders = await db.list_client_orders_by_client(client_id, limit=50)
        return {
            "ok": True,
            "orders": [_serialize_order(o) for o in orders],
        }

    # --------------------------------------------------------------
    # Phase F-2: Instant xRocket Deposits & 1-Tap Balance Checkout
    # --------------------------------------------------------------
    @router.post("/deposits/create")
    async def order_create_deposit(
        body: CreateDepositRequest,
        request: Request,
        client_id: int = Depends(get_current_client_id),
    ) -> dict[str, Any]:
        client = await db.get_order_client(client_id)
        if not client:
            raise HTTPException(status_code=404, detail="Client not found")

        raw_origin = (config.webhook_url or "").strip()
        parsed_origin = urlsplit(raw_origin) if raw_origin else None
        if parsed_origin and parsed_origin.scheme and parsed_origin.netloc:
            base_url = f"{parsed_origin.scheme}://{parsed_origin.netloc}"
        else:
            req_parsed = urlsplit(str(request.base_url))
            base_url = (
                f"{req_parsed.scheme}://{req_parsed.netloc}"
                if req_parsed.scheme and req_parsed.netloc
                else str(request.base_url).rstrip("/")
            )

        res = await create_xrocket_deposit_invoice(
            db=db,
            client_user_id=client_id,
            username=client.get("username"),
            amount_usdt=Decimal(str(body.amount_usdt)),
            base_url=base_url,
        )
        if not res.get("ok"):
            raise HTTPException(
                status_code=400,
                detail=res.get("error") or "Could not create xRocket deposit invoice.",
            )
        return res

    @router.post("/deposits/{invoice_id}/check")
    async def order_check_deposit(
        invoice_id: int,
        client_id: int = Depends(get_current_client_id),
    ) -> dict[str, Any]:
        res = await verify_deposit_invoice_live(
            db=db,
            order_bot=order_bot,
            main_bot=main_bot,
            invoice_id=int(invoice_id),
            client_user_id=client_id,
        )
        if not res.get("ok"):
            raise HTTPException(
                status_code=400,
                detail=res.get("error") or "Could not check invoice status.",
            )
        return res

    @router.get("/deposits/history")
    async def order_deposit_history(
        client_id: int = Depends(get_current_client_id),
    ) -> dict[str, Any]:
        client = await db.get_order_client(client_id)
        invoices = await db.list_client_deposit_invoices(client_id, limit=20)
        txs = await db.list_client_balance_transactions(client_id, limit=30)
        return {
            "ok": True,
            "deposit_balance": float(Decimal((client or {}).get("deposit_balance") or 0)),
            "total_deposited": float(Decimal((client or {}).get("total_deposited") or 0)),
            "invoices": [
                {
                    "id": int(inv["id"]),
                    "client_invoice_id": inv["client_invoice_id"],
                    "amount_usdt": float(Decimal(inv.get("amount_usdt") or 0)),
                    "bonus_usdt": float(Decimal(inv.get("bonus_usdt") or 0)),
                    "asset": inv.get("currency") or "USDT",
                    "currency": inv.get("currency") or "USDT",
                    "pay_url": inv.get("payment_link") or "",
                    "payment_link": inv.get("payment_link") or "",
                    "status": inv.get("status") or "active",
                    "expires_at": _iso_utc(inv.get("expires_at")),
                    "paid_at": _iso_utc(inv.get("paid_at")),
                    "created_at": _iso_utc(inv.get("created_at")),
                }
                for inv in invoices
            ],
            "transactions": [
                {
                    "id": int(tx["id"]),
                    "tx_type": tx.get("tx_type") or "",
                    "amount_usdt": float(Decimal(tx.get("amount_usdt") or 0)),
                    "balance_after": float(Decimal(tx.get("balance_after") or 0)),
                    "reference_id": tx.get("reference_id") or "",
                    "note": tx.get("note") or "",
                    "created_at": _iso_utc(tx.get("created_at")),
                }
                for tx in txs
            ],
        }

    @router.post("/{order_id}/pay-with-balance")
    async def order_pay_with_balance(
        order_id: int,
        client_id: int = Depends(get_current_client_id),
    ) -> dict[str, Any]:
        lock_key = f"order_pay:{int(order_id)}"
        acquired = await db.acquire_lock(lock_key, ttl=10)
        if not acquired:
            raise HTTPException(
                status_code=409,
                detail="Payment for this order is already being processed. Please wait.",
            )
        try:
            res = await db.pay_client_order_with_balance_atomic(
                order_id=int(order_id),
                client_user_id=client_id,
            )
        finally:
            await db.release_lock(lock_key)

        if not res.get("ok"):
            err_code = res.get("error") or "payment_failed"
            status_code = 404 if err_code == "order_not_found" else 400
            raise HTTPException(
                status_code=status_code,
                detail=res.get("message") or "Could not pay order from deposit balance.",
            )

        updated = res["order"]
        await notify_admins_new_paid_order(main_bot, db, updated)
        await notify_client_payment_submitted(order_bot, updated)

        return {
            "ok": True,
            "order": _serialize_order(updated),
            "paid_amount_usdt": res["paid_amount_usdt"],
            "new_deposit_balance": res["new_deposit_balance"],
            "payment_reference": res["payment_reference"],
            "message": "Paid instantly from Deposit Balance! Admin has been notified to launch your campaign.",
        }

    return router
