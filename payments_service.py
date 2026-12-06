import re
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Any

BEP20_ADDRESS_RE = re.compile(r"^0x[a-fA-F0-9]{40}$")
BINANCE_UID_RE = re.compile(r"^\d{6,15}$")

VALID_PAYMENT_METHODS = ("xrocket", "binance_uid", "bep20")


def _to_decimal(val: Any, default: str = "0") -> Decimal:
    try:
        d = Decimal(str(val).strip())
        return d if d.is_finite() else Decimal(default)
    except (InvalidOperation, TypeError, ValueError, AttributeError):
        return Decimal(default)


def normalize_payment_method(method: Any) -> str:
    cleaned = str(method or "bep20").strip().lower()
    if cleaned in ("xrocket", "xrocket_wallet", "rocket"):
        return "xrocket"
    if cleaned in ("binance", "binance_uid", "uid"):
        return "binance_uid"
    if cleaned in ("bep20", "usdt_bep20", "bsc"):
        return "bep20"
    return cleaned


def get_payment_methods_config(settings: dict[str, str]) -> dict[str, dict[str, Any]]:
    """
    Return structured configuration for payment methods (`xrocket`, `binance_uid`, `bep20`)
    derived from the settings table.
    """
    xr_enabled = str(settings.get("xrocket_enabled", "false")).lower() == "true"
    xr_min = max(
        Decimal("0.01"),
        _to_decimal(settings.get("xrocket_min_withdraw", "0.10"), "0.10"),
    )
    xr_fee_pct = max(Decimal("0"), _to_decimal(settings.get("xrocket_fee_pct", "0"), "0"))
    xr_fee_fixed = max(Decimal("0"), _to_decimal(settings.get("xrocket_fee_fixed", "0"), "0"))
    xr_mode = str(settings.get("xrocket_payout_mode", "auto_guarded")).strip().lower()
    if xr_mode not in ("auto_guarded", "manual_approve"):
        xr_mode = "auto_guarded"

    bep20_enabled = str(settings.get("bep20_enabled", "true")).lower() == "true"
    bep20_min = max(
        Decimal("0.01"),
        _to_decimal(settings.get("bep20_min_withdraw", settings.get("min_withdraw", "1.00")), "1.00"),
    )
    bep20_fee_type = str(settings.get("bep20_fee_type", "fixed")).strip().lower()
    if bep20_fee_type not in ("fixed", "percent"):
        bep20_fee_type = "fixed"
    bep20_fee_val = max(Decimal("0"), _to_decimal(settings.get("bep20_fee_value", "0.30"), "0.30"))

    uid_enabled = str(settings.get("binance_uid_enabled", "true")).lower() == "true"
    uid_min = max(
        Decimal("0.01"),
        _to_decimal(settings.get("binance_uid_min_withdraw", "0.50"), "0.50"),
    )
    uid_fee_type = str(settings.get("binance_uid_fee_type", "fixed")).strip().lower()
    if uid_fee_type not in ("fixed", "percent"):
        uid_fee_type = "fixed"
    uid_fee_val = max(Decimal("0"), _to_decimal(settings.get("binance_uid_fee_value", "0"), "0"))

    return {
        "xrocket": {
            "method": "xrocket",
            "enabled": xr_enabled,
            "min_withdraw": float(xr_min),
            "fee_type": "percent",
            "fee_value": float(xr_fee_pct),
            "fee_pct": float(xr_fee_pct),
            "fee_fixed": float(xr_fee_fixed),
            "payout_mode": xr_mode,
            "label": "xRocket Wallet",
            "network_badge": "xRocket",
        },
        "binance_uid": {
            "method": "binance_uid",
            "enabled": uid_enabled,
            "min_withdraw": float(uid_min),
            "fee_type": uid_fee_type,
            "fee_value": float(uid_fee_val),
            "label": "Binance Pay (UID)",
            "network_badge": "Binance UID",
        },
        "bep20": {
            "method": "bep20",
            "enabled": bep20_enabled,
            "min_withdraw": float(bep20_min),
            "fee_type": bep20_fee_type,
            "fee_value": float(bep20_fee_val),
            "label": "USDT (BEP-20)",
            "network_badge": "BEP-20",
        },
    }


def validate_destination(method: str, destination: str) -> tuple[bool, str]:
    """
    Validate withdrawal destination for the given payment method.
    Returns (is_valid, error_message).
    """
    m = normalize_payment_method(method)
    dest = (destination or "").strip()

    if m == "xrocket":
        if not dest or not dest.isdigit():
            return False, "Invalid Telegram user ID for xRocket payout."
        return True, ""

    if m == "bep20":
        if not BEP20_ADDRESS_RE.match(dest):
            return (
                False,
                "Invalid BEP-20 address. Must start with 0x followed by 40 hexadecimal characters.",
            )
        return True, ""

    if m == "binance_uid":
        if not BINANCE_UID_RE.match(dest):
            return (
                False,
                "Invalid Binance UID. Must be 6 to 15 digits (numbers only).",
            )
        return True, ""

    return False, "Unsupported payment method. Choose 'xrocket', 'binance_uid', or 'bep20'."


def calculate_withdrawal_fee(amount: float, method: str, settings: dict[str, Any]) -> dict[str, float]:
    """
    Shared withdrawal fee calculator supporting xRocket (% + fixed flat fee)
    as well as Binance UID and BEP-20 fee rules.
    """
    m = normalize_payment_method(method)
    gross = round(max(0.0, float(amount or 0.0)), 4)

    if m == "xrocket":
        pct = max(0.0, float(_to_decimal(settings.get("xrocket_fee_pct", "0"), "0")))
        fixed = max(0.0, float(_to_decimal(settings.get("xrocket_fee_fixed", "0"), "0")))
        fee = round((gross * pct / 100.0) + fixed, 4)
        net = round(gross - fee, 4)
        return {
            "gross_amount": gross,
            "fee_amount": fee,
            "net_amount": net,
            "fee_pct": pct,
            "fee_fixed": fixed,
        }

    cfg_all = get_payment_methods_config(settings)
    cfg = cfg_all.get(m) or cfg_all["bep20"]
    fee_type = str(cfg.get("fee_type") or "fixed").lower()
    fee_val = max(0.0, float(cfg.get("fee_value") or 0.0))
    if fee_type == "percent":
        pct = fee_val
        fixed = 0.0
        fee = round(gross * pct / 100.0, 4)
    else:
        pct = 0.0
        fixed = fee_val
        fee = round(fixed, 4)
    net = round(gross - fee, 4)
    return {
        "gross_amount": gross,
        "fee_amount": fee,
        "net_amount": net,
        "fee_pct": pct,
        "fee_fixed": fixed,
    }


def calculate_payout_breakdown(
    method: str,
    gross_amount: Decimal,
    settings: dict[str, str],
) -> dict[str, Any]:
    """
    Compute fee_amount and net_amount for a requested withdrawal.
    Raises ValueError if method is invalid/disabled, gross < min_withdraw, or net <= 0.
    """
    m = normalize_payment_method(method)
    cfg_all = get_payment_methods_config(settings)
    if m not in cfg_all:
        raise ValueError("Unsupported payment method.")

    cfg = cfg_all[m]
    if not cfg["enabled"]:
        raise ValueError(f"{cfg['label']} withdrawals are currently disabled.")

    gross = _to_decimal(gross_amount, "0").quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)
    min_wd = _to_decimal(cfg["min_withdraw"], "0")
    fee_type = cfg["fee_type"]
    fee_val = _to_decimal(cfg["fee_value"], "0")

    if gross <= 0:
        raise ValueError("Withdrawal amount must be positive.")

    if gross < min_wd:
        raise ValueError(
            f"Minimum withdrawal for {cfg['label']} is ${min_wd:.2f} USDT."
        )

    if m == "xrocket":
        xr_pct = _to_decimal(cfg.get("fee_pct", fee_val), "0")
        xr_fixed = _to_decimal(cfg.get("fee_fixed", "0"), "0")
        fee_amount = ((gross * xr_pct / Decimal("100")) + xr_fixed).quantize(
            Decimal("0.0001"), rounding=ROUND_HALF_UP
        )
    elif fee_type == "percent":
        fee_amount = (gross * fee_val / Decimal("100")).quantize(
            Decimal("0.0001"), rounding=ROUND_HALF_UP
        )
    else:
        fee_amount = fee_val.quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)

    net_amount = (gross - fee_amount).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)

    if net_amount <= 0:
        raise ValueError("Withdrawal amount must be greater than the network/payout fee.")

    return {
        "method": m,
        "label": cfg["label"],
        "network_badge": cfg["network_badge"],
        "gross_amount": gross,
        "fee_type": fee_type,
        "fee_value": fee_val,
        "fee_amount": fee_amount,
        "net_amount": net_amount,
        "min_withdraw": min_wd,
    }


def format_fee_summary(fee_type: str, fee_value: Decimal | float) -> str:
    val = _to_decimal(fee_value, "0")
    if val <= 0:
        return "0 Fee (Free)"
    if str(fee_type).lower() == "percent":
        return f"{val:.2f}%"
    return f"${val:.2f} Fixed"


def format_method_title(method: str, fee_amount: Decimal | float | None = None) -> str:
    m = normalize_payment_method(method)
    if m == "xrocket":
        if fee_amount is not None and _to_decimal(fee_amount, "0") == 0:
            return "xRocket Wallet — 0 Fee"
        return "xRocket Wallet"
    if m == "binance_uid":
        if fee_amount is not None and _to_decimal(fee_amount, "0") == 0:
            return "Binance Pay (UID) — 0 Fee"
        return "Binance Pay (UID)"
    return "USDT (BEP-20)"
