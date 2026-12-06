import { useEffect, useMemo, useState } from "react";
import confetti from "canvas-confetti";
import { AnimatePresence, motion } from "framer-motion";
import {
  AlertCircle,
  ArrowUpRight,
  Check,
  CheckCircle2,
  Clock,
  Copy,
  Edit3,
  Loader2,
  Lock,
  Save,
  ShieldCheck,
  Sparkles,
  Wallet,
  X,
  XCircle,
} from "lucide-react";
import { api } from "../lib/api";
import {
  copyToClipboard,
  haptic,
  openExternalLink,
  openTelegramLink,
  setupBackButton,
} from "../lib/tg";
import { formatShortDate } from "../lib/time";
import { BinanceLogo, Bep20Logo } from "../components/BrandIcons";
import { Icon3D } from "../components/Icon3D";
import { RollingNumber } from "../components/RollingNumber";

const BEP20_RE = /^0x[a-fA-F0-9]{40}$/;
const BINANCE_UID_RE = /^\d{6,15}$/;

const DEFAULT_PAYMENT_METHODS = {
  xrocket: {
    method: "xrocket",
    enabled: false,
    min_withdraw: 0.1,
    fee_type: "percent",
    fee_value: 0,
    fee_pct: 0,
    fee_fixed: 0,
    payout_mode: "auto_guarded",
    label: "xRocket Wallet",
    network_badge: "xRocket",
  },
  binance_uid: {
    method: "binance_uid",
    enabled: true,
    min_withdraw: 0.5,
    fee_type: "fixed",
    fee_value: 0,
    label: "Binance Pay (UID)",
    network_badge: "Binance UID",
  },
  bep20: {
    method: "bep20",
    enabled: true,
    min_withdraw: 1.0,
    fee_type: "fixed",
    fee_value: 0.3,
    label: "USDT (BEP-20)",
    network_badge: "BEP-20",
  },
};

function safeFixed(val, decimals = 4) {
  const n = Number(val || 0);
  return Number.isFinite(n) ? n.toFixed(decimals) : (0).toFixed(decimals);
}

function shortWallet(addr) {
  if (!addr || addr.length <= 12) return addr || "";
  return `${addr.slice(0, 6)}...${addr.slice(-4)}`;
}

function formatCompactNumber(val, maxDecimals = 4) {
  const n = Number(val || 0);
  if (!Number.isFinite(n)) return "0";
  return Number(n.toFixed(maxDecimals)).toString();
}

function formatMethodFeePill(cfg) {
  if (cfg?.method === "xrocket") {
    const pct = Math.max(0, Number(cfg?.fee_pct ?? cfg?.fee_value ?? 0));
    const fixed = Math.max(0, Number(cfg?.fee_fixed ?? 0));
    if (pct <= 0 && fixed <= 0) return "0 FEE";
    const parts = [];
    if (pct > 0) parts.push(`${formatCompactNumber(pct, 2)}%`);
    if (fixed > 0) parts.push(`$${formatCompactNumber(fixed, 4)}`);
    return `${parts.join(" + ")} FEE`;
  }
  const fv = Number(cfg?.fee_value || 0);
  if (fv <= 0) return "0 FEE";
  if (String(cfg?.fee_type || "fixed").toLowerCase() === "percent") {
    return `Fee: ${safeFixed(fv, 1)}%`;
  }
  return `Fee: $${safeFixed(fv, 2)}`;
}

function computeFee(gross, cfg) {
  if (!Number.isFinite(gross) || gross <= 0 || !cfg) return 0;
  if (cfg.method === "xrocket") {
    const pct = Math.max(0, Number(cfg.fee_pct ?? cfg.fee_value ?? 0));
    const fixed = Math.max(0, Number(cfg.fee_fixed ?? 0));
    if (pct <= 0 && fixed <= 0) return 0;
    return Number((((gross * pct) / 100) + fixed).toFixed(4));
  }
  const fv = Number(cfg.fee_value || 0);
  if (fv <= 0) return 0;
  if (String(cfg.fee_type || "fixed").toLowerCase() === "percent") {
    return Number(((gross * fv) / 100).toFixed(4));
  }
  return Number(fv.toFixed(4));
}

export function PayoutPage({
  user,
  settings,
  paymentMethods = null,
  withdrawals = [],
  onWalletUpdated,
  onWithdrawalCreated,
  onToast,
  animationsEnabled = true,
}) {
  const pmConfig = useMemo(() => {
    const src = paymentMethods || settings?.payment_methods || DEFAULT_PAYMENT_METHODS;
    const xrSrc = src?.xrocket || {};
    const xrEnabled =
      settings?.xrocket_enabled !== undefined
        ? Boolean(settings.xrocket_enabled)
        : Boolean(xrSrc.enabled);
    const xrMin =
      settings?.xrocket_min_withdraw !== undefined
        ? Number(settings.xrocket_min_withdraw)
        : Number(xrSrc.min_withdraw ?? DEFAULT_PAYMENT_METHODS.xrocket.min_withdraw);
    const xrFeePct =
      settings?.xrocket_fee_pct !== undefined
        ? Number(settings.xrocket_fee_pct)
        : Number(xrSrc.fee_pct ?? xrSrc.fee_value ?? 0);
    const xrFeeFixed =
      settings?.xrocket_fee_fixed !== undefined
        ? Number(settings.xrocket_fee_fixed)
        : Number(xrSrc.fee_fixed ?? 0);
    const xrMode =
      settings?.xrocket_payout_mode || xrSrc.payout_mode || "auto_guarded";

    const safePct = Number.isFinite(xrFeePct) && xrFeePct > 0 ? xrFeePct : 0;
    const safeFixedFee = Number.isFinite(xrFeeFixed) && xrFeeFixed > 0 ? xrFeeFixed : 0;

    return {
      xrocket: {
        ...DEFAULT_PAYMENT_METHODS.xrocket,
        ...xrSrc,
        enabled: xrEnabled,
        min_withdraw: Number.isFinite(xrMin) ? xrMin : 0.1,
        fee_type: "percent",
        fee_value: safePct,
        fee_pct: safePct,
        fee_fixed: safeFixedFee,
        payout_mode: xrMode,
      },
      binance_uid: { ...DEFAULT_PAYMENT_METHODS.binance_uid, ...(src?.binance_uid || {}) },
      bep20: { ...DEFAULT_PAYMENT_METHODS.bep20, ...(src?.bep20 || {}) },
    };
  }, [paymentMethods, settings]);

  const enabledMethods = useMemo(() => {
    const list = [];
    if (pmConfig.xrocket.enabled) list.push("xrocket");
    if (pmConfig.binance_uid.enabled) list.push("binance_uid");
    if (pmConfig.bep20.enabled) list.push("bep20");
    return list;
  }, [pmConfig]);

  const [selectedMethod, setSelectedMethod] = useState(() =>
    pmConfig.xrocket.enabled
      ? "xrocket"
      : pmConfig.binance_uid.enabled
      ? "binance_uid"
      : "bep20"
  );

  // Auto-switch if currently selected method becomes disabled
  useEffect(() => {
    if (enabledMethods.length > 0 && !enabledMethods.includes(selectedMethod)) {
      setSelectedMethod(enabledMethods[0]);
    }
  }, [enabledMethods, selectedMethod]);

  const activeCfg = pmConfig[selectedMethod] || pmConfig.bep20;
  const isXrocket = selectedMethod === "xrocket";
  const isUid = selectedMethod === "binance_uid";

  const tgUserIdStr = String(user?.user_id || user?.id || "");
  const savedDestination = isXrocket
    ? tgUserIdStr
    : isUid
    ? user?.binance_uid || ""
    : user?.wallet_bep20 || "";

  const [destInput, setDestInput] = useState(savedDestination);
  const [editingDest, setEditingDest] = useState(!isXrocket && !savedDestination);
  const [savingDest, setSavingDest] = useState(false);
  const [copiedDest, setCopiedDest] = useState(false);
  const [copiedRefId, setCopiedRefId] = useState(null);

  const [amountInput, setAmountInput] = useState("");
  const [confirmOpen, setConfirmOpen] = useState(false);
  const [submittingWd, setSubmittingWd] = useState(false);

  // Sync destination input when switching payment method or after saving
  useEffect(() => {
    setDestInput(savedDestination);
    setEditingDest(!isXrocket && !savedDestination);
  }, [selectedMethod, savedDestination, isXrocket]);

  // Telegram BackButton closes confirmation drawer or destination edit form
  useEffect(() => {
    if (confirmOpen) {
      return setupBackButton(true, () => setConfirmOpen(false));
    }
    if (!isXrocket && editingDest && savedDestination) {
      return setupBackButton(true, () => {
        setDestInput(savedDestination);
        setEditingDest(false);
      });
    }
    return undefined;
  }, [confirmOpen, editingDest, savedDestination, isXrocket]);

  const balance = Number(user?.balance || 0);
  const minWithdraw = Number(
    activeCfg?.min_withdraw || (isXrocket ? 0.1 : isUid ? 0.5 : 1.0)
  );

  const pendingTotal = useMemo(
    () =>
      withdrawals
        .filter((w) => w.status === "pending" || w.status === "processing")
        .reduce((acc, w) => acc + Number(w.amount || 0), 0),
    [withdrawals]
  );

  const trimmedDest = destInput.trim();
  const isDestValid = isXrocket
    ? Boolean(tgUserIdStr)
    : isUid
    ? BINANCE_UID_RE.test(trimmedDest)
    : BEP20_RE.test(trimmedDest);
  const showDestValidation = !isXrocket && trimmedDest.length > 0;

  const numericAmount = Number(amountInput);
  const hasAmountInput = amountInput.trim().length > 0;
  const parsedGross =
    Number.isFinite(numericAmount) && numericAmount > 0 ? numericAmount : 0;
  const liveFee = computeFee(parsedGross, activeCfg);
  const liveNet = Math.max(0, Number((parsedGross - liveFee).toFixed(4)));

  let amountError = "";
  if (hasAmountInput) {
    if (!Number.isFinite(numericAmount) || numericAmount <= 0) {
      amountError = "Enter a valid positive USDT amount.";
    } else if (numericAmount < minWithdraw) {
      amountError = `Minimum for ${activeCfg.label} is $${safeFixed(minWithdraw, 2)} USDT.`;
    } else if (numericAmount > balance) {
      amountError = `Exceeds available balance ($${safeFixed(balance, 4)} USDT).`;
    } else if (liveNet <= 0) {
      amountError = "Amount must be greater than the withdrawal fee.";
    }
  }

  const isAmountValid =
    hasAmountInput &&
    Number.isFinite(numericAmount) &&
    numericAmount >= minWithdraw &&
    numericAmount <= balance &&
    liveNet > 0;

  const handleCopyDestination = async () => {
    if (!savedDestination) return;
    const ok = await copyToClipboard(savedDestination);
    if (ok) {
      haptic("success");
      setCopiedDest(true);
      onToast?.({
        type: "success",
        title: isUid ? "Binance UID Copied" : "Wallet Copied",
        message: isUid
          ? "Binance UID copied to clipboard."
          : "BEP-20 address copied to clipboard.",
      });
      setTimeout(() => setCopiedDest(false), 1800);
    }
  };

  const handleCopyRef = async (wdId, refText) => {
    if (!refText) return;
    const ok = await copyToClipboard(refText);
    if (ok) {
      haptic("success");
      setCopiedRefId(wdId);
      onToast?.({
        type: "success",
        title: "Reference Copied",
        message: `Transfer reference copied to clipboard.`,
      });
      setTimeout(() => setCopiedRefId(null), 1800);
    }
  };

  const handleSaveDestination = async (e) => {
    e.preventDefault();
    if (!isDestValid) {
      haptic("error");
      onToast?.({
        type: "error",
        title: isUid ? "Invalid Binance UID" : "Invalid BEP-20 Address",
        message: isUid
          ? "Binance UID must be 6 to 15 numeric digits."
          : "Address must start with 0x followed by 40 hex characters.",
      });
      return;
    }

    setSavingDest(true);
    try {
      const res = await api.saveWallet(selectedMethod, trimmedDest);
      haptic("success");
      onWalletUpdated?.({
        method: selectedMethod,
        address: trimmedDest,
        wallet_bep20: res?.wallet_bep20,
        binance_uid: res?.binance_uid,
      });
      setEditingDest(false);
      onToast?.({
        type: "success",
        title: isUid ? "Binance UID Saved" : "BEP-20 Wallet Saved",
        message: isUid
          ? "Your Binance Pay UID is ready for 0-fee payouts."
          : "Your BEP-20 payout address is ready.",
      });
    } catch (err) {
      haptic("error");
      onToast?.({
        type: "error",
        title: "Save Failed",
        message: err?.message || "Could not save payout destination.",
      });
    } finally {
      setSavingDest(false);
    }
  };

  const handleQuickFill = (ratio) => {
    haptic("selection");
    if (balance <= 0) {
      setAmountInput("");
      return;
    }
    const val = ratio >= 1 ? balance : Math.floor(balance * ratio * 10000) / 10000;
    setAmountInput(val > 0 ? val.toFixed(4) : "");
  };

  const handleOpenConfirm = (e) => {
    e.preventDefault();
    if (enabledMethods.length === 0) {
      haptic("error");
      return;
    }
    if (!savedDestination) {
      haptic("error");
      setEditingDest(true);
      onToast?.({
        type: "warning",
        title: isUid ? "Binance UID Required" : "Wallet Required",
        message: isUid
          ? "Please save your Binance UID first."
          : "Please save your BEP-20 wallet address first.",
      });
      return;
    }
    if (!isAmountValid) {
      haptic("error");
      onToast?.({
        type: "error",
        title: "Invalid Amount",
        message: amountError || `Enter an amount between $${safeFixed(minWithdraw, 2)} and $${safeFixed(balance, 4)}.`,
      });
      return;
    }
    haptic("medium");
    setConfirmOpen(true);
  };

  const handleConfirmWithdrawal = async () => {
    if (submittingWd) return;
    setSubmittingWd(true);
    try {
      const res = await api.requestWithdrawal(numericAmount, selectedMethod);
      const wdStatus = String(res?.withdrawal?.status || "pending").toLowerCase();
      haptic("success");
      if (animationsEnabled) {
        try {
          confetti({
            particleCount: wdStatus === "paid" ? 90 : 55,
            spread: wdStatus === "paid" ? 80 : 65,
            origin: { y: 0.72 },
            colors: ["#26A17B", "#34D399", "#F3BA2F", "#FFFFFF"],
            disableForReducedMotion: true,
          });
        } catch (_) {
          // Ignore confetti failure
        }
      }
      setConfirmOpen(false);
      setAmountInput("");
      onWithdrawalCreated?.(res);
      if (wdStatus === "paid" || wdStatus === "approved") {
        onToast?.({
          type: "success",
          title: "Instant Payout Sent! ⚡",
          message: `$${safeFixed(liveNet, 4)} USDT sent directly to your Telegram @xRocket wallet.`,
        });
      } else if (wdStatus === "processing") {
        onToast?.({
          type: "success",
          title: "xRocket Payout Processing",
          message: `$${safeFixed(liveNet, 4)} USDT is being delivered to your @xRocket wallet.`,
        });
      } else {
        onToast?.({
          type: "success",
          title: "Withdrawal Submitted!",
          message: `$${safeFixed(liveNet, 4)} USDT (${activeCfg.network_badge}) submitted for review.`,
        });
      }
    } catch (err) {
      haptic("error");
      onToast?.({
        type: "error",
        title: "Withdrawal Failed",
        message: err?.message || "Could not submit withdrawal.",
      });
    } finally {
      setSubmittingWd(false);
    }
  };

  return (
    <div className="space-y-4">
      {/* 1. 3D Wallet Activity Hero Header */}
      <section className="tm-hero-gradient p-5">
        <div className="pointer-events-none absolute -top-12 -right-10 w-36 h-36 rounded-full bg-gold/18 blur-3xl" />
        <div className="pointer-events-none absolute -bottom-10 -left-10 w-32 h-32 rounded-full bg-mint/15 blur-2xl" />

        <div className="relative z-10 flex items-center justify-between gap-3">
          <div className="flex items-center gap-3.5 min-w-0">
            <div className="relative shrink-0 flex items-center justify-center">
              <div className="pointer-events-none absolute inset-0 rounded-full bg-gold/25 blur-lg scale-110" />
              <Icon3D
                name="usdt-coin"
                alt="USDT Balance"
                float
                glow="gold"
                className="relative z-10 w-16 h-16"
              />
            </div>

            <div className="min-w-0">
              <p className="text-[10px] font-bold uppercase tracking-wider text-emerald-200/80">
                Withdrawable Balance
              </p>
              <div className="mt-0.5 flex items-baseline gap-1.5 flex-wrap">
                <RollingNumber
                  value={balance}
                  decimals={4}
                  prefix="$"
                  animate={animationsEnabled}
                  className="text-3xl font-extrabold text-white tabular-nums"
                />
                <span className="text-xs font-extrabold text-mint">USDT</span>
              </div>
              <div className="mt-1.5 flex items-center gap-1.5 flex-wrap">
                {pmConfig.xrocket.enabled && (
                  <span className="px-2 py-0.5 rounded-full bg-[#0B1215]/70 border border-mint/45 text-[9px] font-bold text-mint">
                    xRocket ⚡
                  </span>
                )}
                {pmConfig.binance_uid.enabled && (
                  <span className="px-2 py-0.5 rounded-full bg-[#0B1215]/70 border border-gold/30 text-[9px] font-bold text-gold">
                    Binance UID
                  </span>
                )}
                {pmConfig.bep20.enabled && (
                  <span className="px-2 py-0.5 rounded-full bg-[#0B1215]/70 border border-mint/30 text-[9px] font-bold text-mint">
                    BEP-20
                  </span>
                )}
              </div>
            </div>
          </div>

          <div className="text-right shrink-0 px-2.5 py-1.5 rounded-2xl bg-[#0B1215]/70 border border-white/10">
            <p className="text-[9px] font-bold uppercase tracking-wider text-slate-400">
              In Pending
            </p>
            <p className="font-mono text-xs font-extrabold text-gold mt-0.5 tabular-nums">
              ${safeFixed(pendingTotal, 4)}
            </p>
          </div>
        </div>
      </section>

      {/* 2. Multi-Payment Method Selector */}
      {enabledMethods.length === 0 ? (
        <section className="tm-glass-card p-5 text-center space-y-2 border-gold/30">
          <Lock className="w-7 h-7 text-gold mx-auto" />
          <h3 className="text-sm font-bold text-white">Withdrawals Temporarily Paused</h3>
          <p className="text-xs text-slate-400">
            All payout methods are currently paused by admin. Please check back shortly.
          </p>
        </section>
      ) : (
        <>
          <section className="space-y-2">
            <div className="flex items-center justify-between px-0.5">
              <h2 className="text-xs font-bold uppercase tracking-wider text-slate-400">
                Select Payout Method
              </h2>
              <span className="text-[10px] font-semibold text-mint">
                {enabledMethods.length === 1
                  ? "1 Method Active"
                  : `${enabledMethods.length} Methods Active`}
              </span>
            </div>

            <div
              className={`grid gap-2.5 ${
                enabledMethods.length >= 2 ? "grid-cols-2" : "grid-cols-1"
              }`}
            >
              {pmConfig.xrocket.enabled && (() => {
                const active = selectedMethod === "xrocket";
                const feeZero =
                  Number(pmConfig.xrocket.fee_pct || 0) <= 0 &&
                  Number(pmConfig.xrocket.fee_fixed || 0) <= 0;
                const spanFull = enabledMethods.length === 3;
                return (
                  <button
                    type="button"
                    onClick={() => {
                      if (!active) {
                        haptic("light");
                        setSelectedMethod("xrocket");
                      }
                    }}
                    className={`tm-glass-card p-3.5 text-left transition-all active:scale-[0.98] relative overflow-hidden ${
                      spanFull ? "col-span-2" : ""
                    } ${
                      active
                        ? "border-mint/80 ring-1 ring-mint/45 shadow-[0_0_26px_rgba(52,211,153,0.28)]"
                        : "hover:border-white/25"
                    }`}
                  >
                    <div className="flex items-center justify-between gap-2">
                      <div className="flex items-center gap-2.5 min-w-0">
                        <Icon3D
                          name="telegram-3d"
                          alt="xRocket Wallet"
                          glow="none"
                          className="w-8 h-8 shrink-0"
                        />
                        <div className="min-w-0">
                          <p className="text-xs font-extrabold text-white truncate">
                            xRocket Wallet
                          </p>
                          <p className="text-[10px] text-slate-400 mt-0.5 truncate">
                            Instant &bull; Min ${safeFixed(pmConfig.xrocket.min_withdraw, 2)}
                          </p>
                        </div>
                      </div>
                      <div className="flex items-center gap-1 shrink-0">
                        <span
                          className={`px-2 py-0.5 rounded-full text-[9px] font-extrabold tracking-wide ${
                            feeZero
                              ? "bg-mint/20 border border-mint/50 text-mint shadow-[0_0_12px_rgba(52,211,153,0.25)]"
                              : "bg-gold/15 border border-gold/40 text-gold"
                          }`}
                        >
                          {feeZero ? "INSTANT • 0 FEE" : `INSTANT • ${formatMethodFeePill(pmConfig.xrocket)}`}
                        </span>
                      </div>
                    </div>
                  </button>
                );
              })()}

              {pmConfig.binance_uid.enabled && (() => {
                const active = selectedMethod === "binance_uid";
                const feeZero = Number(pmConfig.binance_uid.fee_value || 0) <= 0;
                return (
                  <button
                    type="button"
                    onClick={() => {
                      if (!active) {
                        haptic("light");
                        setSelectedMethod("binance_uid");
                      }
                    }}
                    className={`tm-glass-card p-3.5 text-left transition-all active:scale-[0.98] relative overflow-hidden ${
                      active
                        ? "border-mint/70 ring-1 ring-mint/35 shadow-[0_0_24px_rgba(52,211,153,0.22)]"
                        : "hover:border-white/25"
                    }`}
                  >
                    <div className="flex items-center justify-between gap-1.5 mb-2">
                      <div className="w-8 h-8 rounded-xl bg-[#0B1215] border border-gold/30 flex items-center justify-center shrink-0">
                        <BinanceLogo className="w-5 h-5" />
                      </div>
                      <span
                        className={`px-2 py-0.5 rounded-full text-[9px] font-extrabold tracking-wide ${
                          feeZero
                            ? "bg-mint/20 border border-mint/45 text-mint"
                            : "bg-gold/15 border border-gold/35 text-gold"
                        }`}
                      >
                        {formatMethodFeePill(pmConfig.binance_uid)}
                      </span>
                    </div>
                    <p className="text-xs font-extrabold text-white truncate">
                      Binance UID
                    </p>
                    <p className="text-[10px] text-slate-400 mt-0.5 truncate">
                      Instant &bull; Min ${safeFixed(pmConfig.binance_uid.min_withdraw, 2)}
                    </p>
                  </button>
                );
              })()}

              {pmConfig.bep20.enabled && (() => {
                const active = selectedMethod === "bep20";
                const feeZero = Number(pmConfig.bep20.fee_value || 0) <= 0;
                return (
                  <button
                    type="button"
                    onClick={() => {
                      if (!active) {
                        haptic("light");
                        setSelectedMethod("bep20");
                      }
                    }}
                    className={`tm-glass-card p-3.5 text-left transition-all active:scale-[0.98] relative overflow-hidden ${
                      active
                        ? "border-gold/70 ring-1 ring-gold/35 shadow-[0_0_24px_rgba(243,186,47,0.22)]"
                        : "hover:border-white/25"
                    }`}
                  >
                    <div className="flex items-center justify-between gap-1.5 mb-2">
                      <Icon3D
                        name="usdt-coin"
                        alt="USDT BEP-20"
                        glow="none"
                        className="w-7 h-7 shrink-0"
                      />
                      <span
                        className={`px-2 py-0.5 rounded-full text-[9px] font-extrabold tracking-wide ${
                          feeZero
                            ? "bg-mint/20 border border-mint/45 text-mint"
                            : "bg-gold/15 border border-gold/35 text-gold"
                        }`}
                      >
                        {formatMethodFeePill(pmConfig.bep20)}
                      </span>
                    </div>
                    <p className="text-xs font-extrabold text-white truncate">
                      USDT (BEP-20)
                    </p>
                    <p className="text-[10px] text-slate-400 mt-0.5 truncate">
                      BSC Network &bull; Min ${safeFixed(pmConfig.bep20.min_withdraw, 2)}
                    </p>
                  </button>
                );
              })()}
            </div>
          </section>

          {/* 3. Dynamic Destination Account Card */}
          {isXrocket ? (
            <section className="tm-glass-card p-4 space-y-2.5 border-mint/35">
              <div className="flex items-center justify-between gap-2">
                <div className="flex items-center gap-2.5 min-w-0">
                  <Icon3D
                    name="verified-shield"
                    alt="xRocket Direct Wallet"
                    glow="none"
                    className="w-6 h-6 shrink-0"
                  />
                  <div className="min-w-0">
                    <h3 className="text-sm font-bold text-white leading-tight">
                      Telegram @xRocket Wallet
                    </h3>
                    <p className="text-[11px] text-slate-400">
                      Sent directly to your Telegram @xRocket wallet
                    </p>
                  </div>
                </div>
                <span className="px-2 py-0.5 rounded-full bg-mint/15 border border-mint/40 text-[9px] font-extrabold text-mint shrink-0">
                  AUTO-LINKED
                </span>
              </div>

              <div className="p-3 rounded-2xl bg-[#0B1215]/85 border border-emerald-400/20 flex items-center justify-between gap-2">
                <div className="min-w-0">
                  <p className="text-[10px] text-slate-400 font-semibold">
                    Recipient Telegram Account
                  </p>
                  <p className="font-mono text-xs font-bold text-emerald-200 truncate mt-0.5">
                    {user?.username ? `@${user.username} • ` : ""}ID: {tgUserIdStr}
                  </p>
                </div>
                <CheckCircle2 className="w-4 h-4 text-mint shrink-0" />
              </div>
            </section>
          ) : (
          <section className="tm-glass-card p-4 space-y-3">
            <div className="flex items-center justify-between gap-2">
              <div className="flex items-center gap-2">
                {isUid ? (
                  <BinanceLogo className="w-4 h-4 shrink-0" />
                ) : (
                  <Bep20Logo className="w-4 h-4 shrink-0" />
                )}
                <h3 className="text-sm font-bold text-white">
                  {isUid ? "Binance Pay UID" : "USDT (BEP-20) Wallet"}
                </h3>
              </div>

              {savedDestination && !editingDest && (
                <button
                  type="button"
                  onClick={() => {
                    haptic("light");
                    setDestInput(savedDestination);
                    setEditingDest(true);
                  }}
                  className="inline-flex items-center gap-1 px-2.5 py-1 rounded-full bg-white/5 border border-white/10 text-[11px] font-semibold text-slate-300 hover:text-white"
                >
                  <Edit3 className="w-3 h-3" />
                  <span>Edit</span>
                </button>
              )}
            </div>

            {savedDestination && !editingDest ? (
              <div className="p-3 rounded-2xl bg-[#0B1215]/85 border border-emerald-400/20 flex items-center justify-between gap-2">
                <div className="min-w-0">
                  <p className="text-[10px] text-slate-400 font-semibold">
                    {isUid ? "Saved Binance UID" : "Saved BSC Address"}
                  </p>
                  <p className="font-mono text-xs font-bold text-emerald-200 truncate mt-0.5">
                    {isUid ? `UID: ${savedDestination}` : savedDestination}
                  </p>
                </div>
                <button
                  type="button"
                  onClick={handleCopyDestination}
                  className="px-3 py-1.5 rounded-full bg-[#111C21] border border-emerald-400/25 text-xs font-bold text-slate-200 flex items-center gap-1 shrink-0 active:scale-95 transition-transform"
                >
                  {copiedDest ? (
                    <>
                      <Check className="w-3.5 h-3.5 text-mint" />
                      <span className="text-mint">Copied</span>
                    </>
                  ) : (
                    <>
                      <Copy className="w-3.5 h-3.5 text-emerald-300" />
                      <span>Copy</span>
                    </>
                  )}
                </button>
              </div>
            ) : (
              <form onSubmit={handleSaveDestination} className="space-y-2.5">
                <div className="relative">
                  <input
                    type="text"
                    inputMode={isUid ? "numeric" : "text"}
                    value={destInput}
                    onChange={(e) => setDestInput(e.target.value)}
                    placeholder={isUid ? "Enter Binance UID (e.g. 284910472)" : "0x... (42-character BEP-20 address)"}
                    className={`w-full px-3.5 py-3 rounded-xl bg-[#0B1215] border text-xs font-mono text-white placeholder-slate-500 focus:outline-none transition-colors ${
                      showDestValidation
                        ? isDestValid
                          ? "border-mint/60"
                          : "border-red-500/60"
                        : "border-white/15 focus:border-mint/50"
                    }`}
                  />
                </div>

                <div className="flex items-center justify-between gap-2 text-[11px]">
                  {showDestValidation ? (
                    isDestValid ? (
                      <span className="text-mint flex items-center gap-1 font-semibold">
                        <CheckCircle2 className="w-3.5 h-3.5" />
                        <span>{isUid ? "Valid Binance UID" : "Valid BEP-20 address"}</span>
                      </span>
                    ) : (
                      <span className="text-red-400 flex items-center gap-1">
                        <AlertCircle className="w-3.5 h-3.5" />
                        <span>
                          {isUid
                            ? "Must be 6–15 numeric digits"
                            : "Must start with 0x + 40 hex chars"}
                        </span>
                      </span>
                    )
                  ) : (
                    <span className="text-slate-400">
                      {isUid
                        ? "Find your UID in Binance App → Profile"
                        : "BSC (BEP-20) USDT wallet address only"}
                    </span>
                  )}
                </div>

                <div className="flex items-center gap-2">
                  <button
                    type="submit"
                    disabled={savingDest || !isDestValid}
                    className="flex-1 tm-btn-3d-emerald py-2.5 px-4 text-xs flex items-center justify-center gap-1.5 disabled:opacity-50"
                  >
                    {savingDest ? (
                      <>
                        <Loader2 className="w-3.5 h-3.5 animate-spin" />
                        <span>Saving...</span>
                      </>
                    ) : (
                      <>
                        <Save className="w-3.5 h-3.5" />
                        <span>{isUid ? "Save Binance UID" : "Save BEP-20 Wallet"}</span>
                      </>
                    )}
                  </button>
                  {savedDestination && (
                    <button
                      type="button"
                      onClick={() => {
                        haptic("light");
                        setDestInput(savedDestination);
                        setEditingDest(false);
                      }}
                      className="px-3.5 py-2.5 rounded-full bg-white/5 border border-white/10 text-xs font-bold text-slate-300"
                    >
                      Cancel
                    </button>
                  )}
                </div>
              </form>
            )}
          </section>
          )}

          {/* 4. Withdraw Form with Live Fee Breakdown */}
          <section className="tm-glass-card p-4 space-y-3.5">
            <div className="flex items-center justify-between gap-2">
              <div className="flex items-center gap-2.5">
                <Icon3D
                  name="crypto-wallet"
                  alt="Request Payout"
                  float
                  glow="gold"
                  className="w-12 h-12 shrink-0"
                />
                <div>
                  <h3 className="text-sm font-extrabold text-white">Request Payout</h3>
                  <p className="text-[11px] text-slate-400">
                    {isXrocket
                      ? "Instant automated Telegram @xRocket settlement"
                      : "Fast manual & on-chain USDT settlement"}
                  </p>
                </div>
              </div>
              <span className="text-[11px] font-semibold text-slate-400 shrink-0">
                Min: <span className="font-mono text-gold">${safeFixed(minWithdraw, 2)}</span>
              </span>
            </div>

            <form onSubmit={handleOpenConfirm} className="space-y-3">
              {/* Amount Input */}
              <div className="relative">
                <input
                  type="number"
                  step="any"
                  min="0"
                  value={amountInput}
                  onChange={(e) => setAmountInput(e.target.value)}
                  placeholder={`0.0000 (Min $${safeFixed(minWithdraw, 2)})`}
                  className={`w-full pl-4 pr-16 py-3.5 rounded-xl bg-[#0B1215] border font-mono text-base font-bold text-white placeholder-slate-600 focus:outline-none transition-colors ${
                    amountError
                      ? "border-red-500/60"
                      : "border-white/15 focus:border-mint/60"
                  }`}
                />
                <span className="absolute right-3.5 top-1/2 -translate-y-1/2 text-xs font-extrabold text-mint">
                  USDT
                </span>
              </div>

              {/* Quick-fill Chips */}
              <div className="grid grid-cols-4 gap-1.5">
                {[
                  { label: "25%", ratio: 0.25 },
                  { label: "50%", ratio: 0.5 },
                  { label: "75%", ratio: 0.75 },
                  { label: "MAX", ratio: 1 },
                ].map((chip) => (
                  <button
                    key={chip.label}
                    type="button"
                    onClick={() => handleQuickFill(chip.ratio)}
                    className="py-1.5 rounded-full bg-[#0B1215]/85 border border-emerald-400/20 hover:border-mint/50 text-[11px] font-extrabold text-emerald-200 active:scale-95 transition-all"
                  >
                    {chip.label}
                  </button>
                ))}
              </div>

              {/* Live Fee Breakdown Box */}
              <div className="p-3.5 rounded-2xl bg-[#0B1215]/85 border border-white/10 space-y-2 text-xs">
                <div className="flex items-center justify-between">
                  <span className="text-slate-400">Withdraw Amount:</span>
                  <span className="font-mono font-bold text-slate-200">
                    ${safeFixed(parsedGross, 4)}
                  </span>
                </div>
                <div className="flex items-center justify-between">
                  <span className="text-slate-400">Payout Fee:</span>
                  {liveFee <= 0 ? (
                    <span className="font-mono font-extrabold text-mint">
                      FREE ($0.00)
                    </span>
                  ) : (
                    <span className="font-mono font-bold text-gold">
                      -${safeFixed(liveFee, 4)}
                    </span>
                  )}
                </div>
                <div className="pt-2 border-t border-white/10 flex items-center justify-between">
                  <span className="font-bold text-white">You Receive:</span>
                  <span className="font-mono text-sm font-extrabold text-mint">
                    ${safeFixed(liveNet, 4)} USDT
                  </span>
                </div>
              </div>

              {amountError && (
                <div className="flex items-center gap-1.5 text-xs text-red-400 font-medium px-1">
                  <AlertCircle className="w-3.5 h-3.5 shrink-0" />
                  <span>{amountError}</span>
                </div>
              )}

              <button
                type="submit"
                disabled={!isAmountValid || !savedDestination}
                className="w-full tm-btn-3d-emerald py-3.5 px-4 text-sm font-extrabold flex items-center justify-center gap-2 disabled:opacity-45"
              >
                <ShieldCheck className="w-4 h-4" />
                <span>
                  {isXrocket
                    ? "Withdraw Instant via xRocket ⚡"
                    : `Withdraw via ${activeCfg.network_badge}`}
                </span>
              </button>
            </form>
          </section>
        </>
      )}

      {/* 5. Verified On-Chain Payouts & Withdrawal History Showcase */}
      <section className="tm-glass-card p-4 space-y-3.5 border-mint/25">
        <div className="flex items-center justify-between gap-2.5">
          <div className="flex items-center gap-2.5 min-w-0">
            <Icon3D
              name="verified-shield"
              alt="Verified On-Chain Payouts"
              className="w-9 h-9 shrink-0"
            />
            <div className="min-w-0">
              <h3 className="text-sm font-extrabold text-white leading-tight">
                Verified On-Chain Payouts
              </h3>
              <p className="text-[11px] text-slate-400 leading-snug">
                {withdrawals.length} {withdrawals.length === 1 ? "receipt" : "receipts"} &bull; Instant &amp; BSC proofs
              </p>
            </div>
          </div>

          <span className="shrink-0 inline-flex items-center gap-1 px-2.5 py-1 rounded-full bg-emeraldBrand/20 border border-mint/45 text-[10px] font-extrabold text-mint shadow-[0_0_14px_rgba(52,211,153,0.28)]">
            <span className="w-1.5 h-1.5 rounded-full bg-mint animate-pulse" />
            <span>Live Proofs</span>
          </span>
        </div>

        {/* Official Payouts Channel CTA (reusing existing settings.payout_channel_url) */}
        {settings?.payout_channel_url && (
          <button
            type="button"
            onClick={() => {
              haptic("light");
              openTelegramLink(settings.payout_channel_url);
            }}
            className="w-full tm-btn-3d-emerald py-2.5 px-4 text-xs flex items-center justify-center gap-1.5"
          >
            <ShieldCheck className="w-4 h-4 shrink-0" />
            <span>Open Official Payouts Channel</span>
            <ArrowUpRight className="w-3.5 h-3.5 shrink-0" />
          </button>
        )}

        {withdrawals.length === 0 ? (
          <div className="p-5 rounded-2xl bg-[#0B1215]/70 border border-white/5 text-center space-y-1.5">
            <Sparkles className="w-5 h-5 text-mint/70 mx-auto" />
            <p className="text-xs font-bold text-slate-200">No Withdrawals Yet</p>
            <p className="text-[11px] text-slate-400">
              Complete tasks and request your first USDT payout above.
            </p>
          </div>
        ) : (
          <div className="space-y-2.5">
            {withdrawals.map((w) => {
              const method = String(w.payment_method || "bep20").toLowerCase();
              const isRowXrocket = method === "xrocket";
              const isRowUid = method === "binance_uid";
              const gross = Number(w.amount || 0);
              const fee = Number(w.fee_amount || 0);
              const net =
                w.net_amount !== undefined && w.net_amount !== null
                  ? Number(w.net_amount)
                  : Math.max(0, gross - fee);
              const dest = w.wallet_address || w.wallet_bep20 || "";

              const statusMeta =
                w.status === "approved" || w.status === "paid"
                  ? {
                      label: "Paid",
                      cls: "bg-emeraldBrand/20 text-mint border-mint/45 shadow-[0_0_12px_rgba(52,211,153,0.28)]",
                      Icon: CheckCircle2,
                    }
                  : w.status === "processing"
                  ? {
                      label: "Processing",
                      cls: "bg-cyan-500/15 text-cyan-300 border-cyan-400/40",
                      Icon: Loader2,
                    }
                  : w.status === "rejected"
                  ? {
                      label: "Refunded",
                      cls: "bg-red-500/15 text-red-300 border-red-500/35",
                      Icon: XCircle,
                    }
                  : {
                      label: "Pending",
                      cls: "bg-gold/15 text-gold border-gold/45 shadow-[0_0_12px_rgba(243,186,47,0.25)]",
                      Icon: Clock,
                    };
              const StatusIcon = statusMeta.Icon;

              return (
                <div
                  key={w.id}
                  className="p-3.5 rounded-2xl bg-[#0B1215]/80 border border-emerald-400/15 space-y-2.5"
                >
                  <div className="flex items-start justify-between gap-2">
                    <div className="space-y-1 min-w-0">
                      <div className="flex items-center gap-1.5 flex-wrap">
                        <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full bg-[#111C21] border border-white/10 text-[10px] font-bold text-slate-200">
                          {isRowXrocket ? (
                            <Icon3D name="telegram-3d" alt="xRocket" glow="none" className="w-3.5 h-3.5" />
                          ) : isRowUid ? (
                            <BinanceLogo className="w-3 h-3" />
                          ) : (
                            <Bep20Logo className="w-3 h-3" />
                          )}
                          <span>
                            {isRowXrocket ? "xRocket ⚡" : isRowUid ? "Binance UID" : "BEP-20"}
                          </span>
                        </span>

                        {fee > 0 ? (
                          <span className="px-1.5 py-0.5 rounded-md bg-gold/10 border border-gold/25 text-[9px] font-bold text-gold">
                            Fee ${safeFixed(fee, 2)}
                          </span>
                        ) : (
                          <span className="px-1.5 py-0.5 rounded-md bg-mint/15 border border-mint/30 text-[9px] font-bold text-mint">
                            0 Fee
                          </span>
                        )}
                      </div>

                      <p className="font-mono text-sm font-extrabold text-white tabular-nums">
                        ${safeFixed(net, 4)}{" "}
                        <span className="text-[11px] font-semibold text-emerald-300/80">
                          net
                        </span>
                      </p>
                      <p className="text-[10px] font-mono text-slate-400 truncate">
                        {isRowXrocket
                          ? `TG ID: ${dest}`
                          : isRowUid
                          ? `UID: ${dest}`
                          : shortWallet(dest)}
                        {w.created_at ? ` • ${formatShortDate(w.created_at)}` : ""}
                      </p>
                    </div>

                    <div className="flex flex-col items-end gap-1.5 shrink-0">
                      <span
                        className={`inline-flex items-center gap-1 px-2.5 py-1 rounded-full border text-[10px] font-bold ${statusMeta.cls}`}
                      >
                        <StatusIcon
                          className={`w-3 h-3 ${w.status === "processing" ? "animate-spin" : ""}`}
                        />
                        <span>{statusMeta.label}</span>
                      </span>

                      {w.tx_hash && !isRowUid && !isRowXrocket && (
                        <button
                          type="button"
                          onClick={() => {
                            haptic("light");
                            openExternalLink(`https://bscscan.com/tx/${w.tx_hash}`);
                          }}
                          className="inline-flex items-center gap-1 px-2.5 py-1 rounded-full bg-emeraldBrand/15 border border-mint/45 hover:bg-emeraldBrand/25 text-[10px] font-extrabold text-mint shadow-[0_0_12px_rgba(52,211,153,0.18)] active:scale-95 transition-all"
                        >
                          <span>Verify on BscScan</span>
                          <ArrowUpRight className="w-3 h-3" />
                        </button>
                      )}
                    </div>
                  </div>

                  {/* Rejection Reason Note */}
                  {w.status === "rejected" && w.reject_reason && (
                    <div className="py-2 px-3 rounded-xl bg-red-500/10 border border-red-500/25 text-[11px] text-red-200">
                      <span className="font-bold text-red-300">Reason:</span> {w.reject_reason}
                    </div>
                  )}

                  {/* Binance / xRocket Payout Ref (copyable) */}
                  {w.tx_hash && (isRowUid || isRowXrocket) && (
                    <button
                      type="button"
                      onClick={() => handleCopyRef(w.id, w.tx_hash)}
                      className="w-full py-2 px-3 rounded-xl bg-[#111C21]/90 border border-white/10 hover:border-mint/35 text-[11px] font-mono text-emerald-200 flex items-center justify-between gap-2 active:scale-[0.99] transition-all"
                    >
                      <span className="truncate">Ref: {w.tx_hash}</span>
                      {copiedRefId === w.id ? (
                        <Check className="w-3.5 h-3.5 text-mint shrink-0" />
                      ) : (
                        <Copy className="w-3.5 h-3.5 text-slate-400 shrink-0" />
                      )}
                    </button>
                  )}
                </div>
              );
            })}
          </div>
        )}
      </section>

      {/* 6. Confirmation Bottom-Sheet Drawer */}
      <AnimatePresence>
        {confirmOpen && (
          <motion.div
            initial={{ opacity: 0 }}
            animate={{ opacity: 1 }}
            exit={{ opacity: 0 }}
            className="fixed inset-0 z-50 bg-black/70 backdrop-blur-sm flex items-end justify-center"
            onClick={() => !submittingWd && setConfirmOpen(false)}
          >
            <motion.div
              initial={{ y: "100%" }}
              animate={{ y: 0 }}
              exit={{ y: "100%" }}
              transition={{ type: "spring", stiffness: 360, damping: 32 }}
              onClick={(e) => e.stopPropagation()}
              className="w-full max-w-md rounded-t-3xl bg-gradient-to-b from-[#16252C] to-[#0B1215] border-t border-emerald-400/30 p-5 pb-safe space-y-4 shadow-[0_-16px_48px_rgba(0,0,0,0.7)]"
            >
              <div className="flex items-center justify-between">
                <div className="flex items-center gap-2.5">
                  <Icon3D
                    name="verified-shield"
                    alt="Verified Payout"
                    className="w-8 h-8"
                  />
                  <h3 className="text-base font-extrabold text-white">
                    Confirm Withdrawal
                  </h3>
                </div>
                <button
                  type="button"
                  disabled={submittingWd}
                  onClick={() => setConfirmOpen(false)}
                  className="p-1.5 rounded-xl bg-white/5 text-slate-400 hover:text-white"
                >
                  <X className="w-4 h-4" />
                </button>
              </div>

              <div className="p-4 rounded-2xl bg-[#0B1215]/90 border border-white/10 space-y-2.5 text-xs">
                <div className="flex items-center justify-between gap-2">
                  <span className="text-slate-400">Method</span>
                  <span className="font-bold text-white">{activeCfg.label}</span>
                </div>
                <div className="flex items-center justify-between gap-2">
                  <span className="text-slate-400">
                    {isXrocket
                      ? "Telegram Account"
                      : isUid
                      ? "Binance UID"
                      : "BEP-20 Address"}
                  </span>
                  <span className="font-mono font-bold text-emerald-200 truncate max-w-[200px]">
                    {isXrocket
                      ? `${user?.username ? `@${user.username} • ` : ""}ID: ${tgUserIdStr}`
                      : isUid
                      ? savedDestination
                      : shortWallet(savedDestination)}
                  </span>
                </div>
                <div className="flex items-center justify-between gap-2">
                  <span className="text-slate-400">Gross Amount</span>
                  <span className="font-mono font-bold text-slate-200">
                    ${safeFixed(parsedGross, 4)} USDT
                  </span>
                </div>
                <div className="flex items-center justify-between gap-2">
                  <span className="text-slate-400">Fee</span>
                  {liveFee <= 0 ? (
                    <span className="font-mono font-extrabold text-mint">
                      FREE ($0.00)
                    </span>
                  ) : (
                    <span className="font-mono font-bold text-gold">
                      -${safeFixed(liveFee, 4)} USDT
                    </span>
                  )}
                </div>
                <div className="pt-2.5 border-t border-white/10 flex items-center justify-between gap-2">
                  <span className="font-bold text-white">Net to Receive</span>
                  <span className="font-mono text-base font-extrabold text-mint">
                    ${safeFixed(liveNet, 4)} USDT
                  </span>
                </div>
              </div>

              <div className="grid grid-cols-2 gap-2.5">
                <button
                  type="button"
                  disabled={submittingWd}
                  onClick={() => setConfirmOpen(false)}
                  className="py-3 px-4 rounded-full bg-white/5 border border-white/10 text-xs font-bold text-slate-300"
                >
                  Cancel
                </button>
                <button
                  type="button"
                  disabled={submittingWd}
                  onClick={handleConfirmWithdrawal}
                  className="tm-btn-3d-emerald py-3 px-4 text-xs font-extrabold flex items-center justify-center gap-1.5 disabled:opacity-60"
                >
                  {submittingWd ? (
                    <>
                      <Loader2 className="w-4 h-4 animate-spin" />
                      <span>Submitting...</span>
                    </>
                  ) : (
                    <>
                      <Check className="w-4 h-4" />
                      <span>Confirm Payout</span>
                    </>
                  )}
                </button>
              </div>
            </motion.div>
          </motion.div>
        )}
      </AnimatePresence>
    </div>
  );
}
