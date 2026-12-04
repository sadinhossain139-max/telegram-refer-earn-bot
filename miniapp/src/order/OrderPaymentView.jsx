import { useEffect, useState } from "react";
import confetti from "canvas-confetti";
import {
  AlertCircle,
  ArrowLeft,
  Check,
  CheckCircle2,
  Copy,
  Loader2,
  Sparkles,
  Wallet,
  Zap,
} from "lucide-react";
import { Icon3D } from "../components/Icon3D";
import { payOrderWithBalance, submitOrderPayment } from "../lib/orderApi";
import { copyToClipboard, haptic, setupBackButton } from "../lib/tg";

export default function OrderPaymentView({
  order,
  invoice,
  paymentInfo,
  depositBalance = 0,
  depositConfig,
  onBalanceUpdated,
  onOpenTopUp,
  onBack,
  onPaymentSubmitted,
  onGoToMyOrders,
  onToast,
}) {
  const bep20Address = invoice?.bep20_address || paymentInfo?.bep20_address || "";
  const binanceUid = invoice?.binance_uid || paymentInfo?.binance_uid || "";
  const paymentNote =
    invoice?.payment_note ||
    paymentInfo?.note ||
    "Send exact USDT amount via BEP-20 (BSC) or Binance Pay UID, then paste your TxHash or Order ID.";

  const orderCode = order?.order_code || invoice?.order_code || `ORD-${order?.id || ""}`;
  const finalAmount = Number(order?.final_price_usdt ?? invoice?.final_price_usdt ?? 0);
  const availBalance = Number(depositBalance || 0);
  const hasEnoughBalance = availBalance >= finalAmount && finalAmount > 0;
  const shortfall = Math.max(0.01, Number((finalAmount - availBalance).toFixed(2)));
  const xrocketDepositEnabled = depositConfig?.enabled !== false;

  const [method, setMethod] = useState(
    hasEnoughBalance ? "deposit_balance" : bep20Address ? "bep20" : "deposit_balance"
  );
  const [reference, setReference] = useState("");
  const [copiedTarget, setCopiedTarget] = useState(false);
  const [copiedAmount, setCopiedAmount] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [submittedOrder, setSubmittedOrder] = useState(null);
  const [paidViaBalance, setPaidViaBalance] = useState(false);
  const [errorMsg, setErrorMsg] = useState("");

  useEffect(() => {
    return setupBackButton(true, onBack);
  }, [onBack]);

  const activeDestination = method === "bep20" ? bep20Address : binanceUid;

  const handleCopy = async (text, which) => {
    if (!text) return;
    const ok = await copyToClipboard(text);
    if (ok) {
      haptic("success");
      if (which === "dest") {
        setCopiedTarget(true);
        setTimeout(() => setCopiedTarget(false), 1800);
      } else {
        setCopiedAmount(true);
        setTimeout(() => setCopiedAmount(false), 1800);
      }
      onToast?.("Copied!", "success");
    }
  };

  const handlePayWithBalance = async () => {
    setErrorMsg("");
    if (!hasEnoughBalance) {
      haptic("warning");
      onOpenTopUp?.(shortfall);
      return;
    }

    setSubmitting(true);
    haptic("medium");
    try {
      const res = await payOrderWithBalance(order.id);
      haptic("success");
      try {
        confetti({
          particleCount: 65,
          spread: 60,
          origin: { y: 0.6 },
        });
      } catch (_) {
        // Ignore confetti errors
      }
      if (typeof res?.new_deposit_balance === "number") {
        onBalanceUpdated?.(res.new_deposit_balance);
      }
      setPaidViaBalance(true);
      setSubmittedOrder(res.order || order);
      onPaymentSubmitted?.(res.order || order);
      onToast?.("Paid instantly from Deposit Balance!", "success");
    } catch (err) {
      haptic("error");
      setErrorMsg(err?.message || "Could not complete balance payment. Please retry.");
    } finally {
      setSubmitting(false);
    }
  };

  const handleSubmitProof = async () => {
    setErrorMsg("");
    const ref = reference.trim();
    if (ref.length < 4) {
      setErrorMsg("Please paste a valid Transaction Hash (0x...) or Binance Pay Order ID.");
      haptic("warning");
      return;
    }

    setSubmitting(true);
    haptic("medium");
    try {
      const res = await submitOrderPayment(order.id, {
        payment_method: method,
        payment_reference: ref,
      });
      haptic("success");
      setSubmittedOrder(res.order || order);
      onPaymentSubmitted?.(res.order || order);
    } catch (err) {
      haptic("error");
      setErrorMsg(err?.message || "Could not submit payment proof. Please retry.");
    } finally {
      setSubmitting(false);
    }
  };

  // Celebratory Confirmation View
  if (submittedOrder) {
    return (
      <div className="space-y-5 pt-4">
        <div className="tm-hero-gradient p-6 text-center space-y-4">
          <div className="relative z-10 flex flex-col items-center space-y-3">
            <Icon3D name="verified-shield" float glow="emerald" className="w-20 h-20" />
            <div className="inline-flex items-center gap-1.5 rounded-full bg-emerald-500/20 border border-emerald-400/40 px-3 py-1 text-[11.5px] font-extrabold text-emerald-300">
              <CheckCircle2 className="w-3.5 h-3.5" />
              {orderCode} • {paidViaBalance ? "Paid via Balance ✓" : "Pending Review"}
            </div>
            <h2 className="text-[20px] font-black text-[var(--tm-text-primary)]">
              {paidViaBalance ? "Paid Instantly!" : "Payment Submitted!"}
            </h2>
            <p className="text-[13px] leading-relaxed text-[var(--tm-text-secondary)] max-w-xs">
              {paidViaBalance
                ? "Your payment was verified instantly from your Deposit Balance. Admin has been notified to launch your campaign shortly!"
                : "Admin has been notified and will confirm & publish your task shortly. You will receive an instant DM here as soon as your campaign goes live."}
            </p>
            <button
              type="button"
              onClick={() => {
                haptic("medium");
                onGoToMyOrders?.();
              }}
              className="tm-btn-3d-emerald w-full py-3.5 text-[14px] inline-flex items-center justify-center gap-2 mt-2"
            >
              <Sparkles className="w-4 h-4" />
              View My Orders
            </button>
          </div>
        </div>
      </div>
    );
  }

  return (
    <div className="space-y-4 pb-10">
      {/* Header */}
      <div className="flex items-center gap-3">
        <button
          type="button"
          onClick={() => {
            haptic("light");
            onBack();
          }}
          className="w-10 h-10 rounded-xl tm-glass-card flex items-center justify-center text-[var(--tm-text-primary)] active:scale-95"
          aria-label="Back"
        >
          <ArrowLeft className="w-5 h-5" />
        </button>
        <div>
          <h2 className="text-[16px] font-extrabold text-[var(--tm-text-primary)]">
            Complete Payment
          </h2>
          <p className="text-[11.5px] text-[var(--tm-text-secondary)]">
            Order #{orderCode} • Awaiting Payment
          </p>
        </div>
      </div>

      {/* Invoice Total Card */}
      <div className="tm-hero-gradient p-5">
        <div className="relative z-10 flex items-center justify-between gap-3">
          <div className="space-y-1">
            <span className="inline-flex items-center rounded-full bg-amber-400/20 border border-amber-400/40 px-2.5 py-0.5 text-[11px] font-extrabold text-amber-300">
              #{orderCode} • Awaiting Payment
            </span>
            <div className="text-[12px] text-[var(--tm-text-secondary)]">Exact Payable Total</div>
            <div className="flex items-center gap-2">
              <span className="text-[26px] font-black text-[var(--tm-text-primary)] tracking-tight">
                ${finalAmount.toFixed(2)}
              </span>
              <span className="text-[13px] font-extrabold text-emerald-400">USDT</span>
              <button
                type="button"
                onClick={() => handleCopy(finalAmount.toFixed(2), "amt")}
                className="p-1.5 rounded-lg bg-white/10 hover:bg-white/15 text-[var(--tm-text-primary)]"
                title="Copy exact amount"
              >
                {copiedAmount ? (
                  <Check className="w-3.5 h-3.5 text-emerald-400" />
                ) : (
                  <Copy className="w-3.5 h-3.5" />
                )}
              </button>
            </div>
            <div className="text-[11.5px] text-[var(--tm-text-secondary)]">
              {order?.task_title} ({Number(order?.quantity || 0).toLocaleString()} slots)
            </div>
          </div>
          <Icon3D name="usdt-coin" float glow="gold" className="w-16 h-16 shrink-0" />
        </div>
      </div>

      {/* Method Switcher */}
      <section className="tm-glass-card p-4 space-y-3.5">
        <h3 className="text-[13.5px] font-extrabold text-[var(--tm-text-primary)]">
          1. Choose Payment Method
        </h3>

        <div className="tm-segmented-bar p-1 grid grid-cols-3 gap-1">
          <button
            type="button"
            onClick={() => {
              haptic("selection");
              setMethod("deposit_balance");
              setErrorMsg("");
            }}
            className={`py-2.5 px-1.5 rounded-xl text-[11.5px] font-extrabold transition-all ${
              method === "deposit_balance"
                ? "tm-segmented-active text-[#05110E]"
                : "text-[var(--tm-text-secondary)]"
            }`}
          >
            ⚡ Balance
          </button>
          <button
            type="button"
            onClick={() => {
              haptic("selection");
              setMethod("bep20");
              setErrorMsg("");
            }}
            className={`py-2.5 px-1.5 rounded-xl text-[11.5px] font-extrabold transition-all ${
              method === "bep20"
                ? "tm-segmented-active text-[#05110E]"
                : "text-[var(--tm-text-secondary)]"
            }`}
          >
            BEP-20
          </button>
          <button
            type="button"
            onClick={() => {
              haptic("selection");
              setMethod("binance_uid");
              setErrorMsg("");
            }}
            className={`py-2.5 px-1.5 rounded-xl text-[11.5px] font-extrabold transition-all ${
              method === "binance_uid"
                ? "tm-segmented-active text-[#05110E]"
                : "text-[var(--tm-text-secondary)]"
            }`}
          >
            Binance Pay
          </button>
        </div>

        {method === "deposit_balance" ? (
          <div className="space-y-3">
            <div className="rounded-2xl bg-black/20 border border-amber-400/30 p-3.5 space-y-2">
              <div className="flex items-center justify-between">
                <span className="text-[11.5px] font-bold text-[var(--tm-text-secondary)] inline-flex items-center gap-1.5">
                  <Wallet className="w-3.5 h-3.5 text-amber-400" />
                  Your Deposit Balance
                </span>
                <span className="text-[15px] font-black text-[var(--tm-text-primary)]">
                  ${availBalance.toFixed(2)} USDT
                </span>
              </div>

              {hasEnoughBalance ? (
                <div className="flex items-center justify-between text-[11.5px] pt-1 border-t border-white/10">
                  <span className="text-emerald-400 font-semibold">Remaining after payment:</span>
                  <span className="font-extrabold text-emerald-300">
                    ${Math.max(0, availBalance - finalAmount).toFixed(2)} USDT
                  </span>
                </div>
              ) : (
                <div className="flex items-center justify-between text-[11.5px] pt-1 border-t border-white/10">
                  <span className="text-amber-300 font-semibold">Shortfall needed:</span>
                  <span className="font-extrabold text-amber-400">
                    +${shortfall.toFixed(2)} USDT
                  </span>
                </div>
              )}
            </div>

            {errorMsg && (
              <div className="rounded-xl bg-rose-500/15 border border-rose-400/35 px-3 py-2 text-[12px] font-semibold text-rose-300 flex items-start gap-2">
                <AlertCircle className="w-4 h-4 shrink-0 mt-0.5 text-rose-400" />
                <span>{errorMsg}</span>
              </div>
            )}

            {hasEnoughBalance ? (
              <button
                type="button"
                disabled={submitting}
                onClick={handlePayWithBalance}
                className="tm-btn-3d-emerald w-full py-3.5 text-[14px] inline-flex items-center justify-center gap-2 disabled:opacity-50"
              >
                {submitting ? (
                  <>
                    <Loader2 className="w-4 h-4 animate-spin" />
                    Processing 1-Tap Payment...
                  </>
                ) : (
                  <>
                    <Zap className="w-4 h-4" />
                    Pay ${finalAmount.toFixed(2)} from Balance ⚡
                  </>
                )}
              </button>
            ) : (
              <button
                type="button"
                disabled={!xrocketDepositEnabled}
                onClick={() => onOpenTopUp?.(shortfall)}
                className="tm-btn-3d-gold w-full py-3.5 text-[14px] inline-flex items-center justify-center gap-2 disabled:opacity-50"
              >
                <Zap className="w-4 h-4" />
                {xrocketDepositEnabled
                  ? `Top Up $${shortfall.toFixed(2)} via xRocket →`
                  : "xRocket Top-Ups Temporarily Paused"}
              </button>
            )}

            <p className="text-[11px] leading-relaxed text-[var(--tm-text-secondary)] text-center">
              Zero manual TxHash needed. If an order is ever rejected, your full payment is
              automatically refunded to your Deposit Balance.
            </p>
          </div>
        ) : (
          <>
            {/* Copyable Receiving Wallet / UID Box */}
            <div className="rounded-2xl bg-black/20 border border-emerald-400/25 p-3.5 space-y-2">
              <div className="text-[11px] font-bold uppercase tracking-wider text-[var(--tm-text-secondary)]">
                {method === "bep20" ? "Receiving USDT BEP-20 Address" : "Receiving Binance Pay UID"}
              </div>
              <div className="flex items-center justify-between gap-2">
                <code className="text-[12.5px] font-bold text-emerald-400 break-all">
                  {activeDestination || "Not configured yet — please contact Admin."}
                </code>
                {activeDestination && (
                  <button
                    type="button"
                    onClick={() => handleCopy(activeDestination, "dest")}
                    className="shrink-0 px-3 py-1.5 rounded-xl bg-emerald-500/20 border border-emerald-400/35 text-[12px] font-bold text-emerald-300 inline-flex items-center gap-1 active:scale-95"
                  >
                    {copiedTarget ? <Check className="w-3.5 h-3.5" /> : <Copy className="w-3.5 h-3.5" />}
                    {copiedTarget ? "Copied!" : "Copy"}
                  </button>
                )}
              </div>
            </div>

            {paymentNote && (
              <p className="text-[11.5px] leading-relaxed text-[var(--tm-text-secondary)]">
                {paymentNote}
              </p>
            )}
          </>
        )}
      </section>

      {/* Proof Submission (Manual BEP-20 / Binance Pay only) */}
      {method !== "deposit_balance" && (
        <section className="tm-glass-card p-4 space-y-3">
          <h3 className="text-[13.5px] font-extrabold text-[var(--tm-text-primary)]">
            2. Submit Transaction Proof
          </h3>

          <div className="space-y-1">
            <label className="text-[11.5px] font-semibold text-[var(--tm-text-secondary)]">
              {method === "bep20" ? "BEP-20 Transaction Hash (0x...)" : "Binance Pay Order ID"}
            </label>
            <input
              type="text"
              maxLength={160}
              value={reference}
              onChange={(e) => setReference(e.target.value)}
              placeholder={method === "bep20" ? "0x..." : "Paste your Binance Pay Order ID"}
              className="w-full rounded-xl bg-black/20 border border-white/15 px-3.5 py-2.5 text-[13.5px] font-mono text-[var(--tm-text-primary)] placeholder:text-[var(--tm-text-secondary)]/60 focus:outline-none focus:border-emerald-400"
            />
          </div>

          {errorMsg && (
            <div className="rounded-xl bg-rose-500/15 border border-rose-400/35 px-3 py-2 text-[12px] font-semibold text-rose-300 flex items-start gap-2">
              <AlertCircle className="w-4 h-4 shrink-0 mt-0.5 text-rose-400" />
              <span>{errorMsg}</span>
            </div>
          )}

          <button
            type="button"
            disabled={submitting || reference.trim().length < 4}
            onClick={handleSubmitProof}
            className="tm-btn-3d-emerald w-full py-3.5 text-[14px] inline-flex items-center justify-center gap-2 disabled:opacity-50"
          >
            {submitting ? (
              <>
                <Loader2 className="w-4 h-4 animate-spin" />
                Submitting Proof...
              </>
            ) : (
              <>
                <CheckCircle2 className="w-4 h-4" />
                I Have Paid — Submit Proof ✓
              </>
            )}
          </button>
        </section>
      )}
    </div>
  );
}
