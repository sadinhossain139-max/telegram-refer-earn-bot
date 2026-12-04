import { useState } from "react";
import confetti from "canvas-confetti";
import { AlertCircle, CheckCircle2, Loader2, Sparkles } from "lucide-react";
import { api } from "../lib/api";
import { haptic } from "../lib/tg";
import { Icon3D } from "./Icon3D";

export function PromoCodeCard({
  onRedeemed,
  onToast,
  animationsEnabled = true,
}) {
  const [code, setCode] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [inlineError, setInlineError] = useState("");
  const [lastSuccess, setLastSuccess] = useState("");

  const handleSubmit = async (e) => {
    e.preventDefault();
    const cleaned = code.trim().toUpperCase();
    if (!cleaned || submitting) return;

    setSubmitting(true);
    setInlineError("");
    setLastSuccess("");
    haptic("medium");

    try {
      const res = await api.redeemPromoCode(cleaned);
      if (res?.ok) {
        haptic("success");
        if (animationsEnabled) {
          try {
            confetti({
              particleCount: 65,
              spread: 72,
              origin: { y: 0.72 },
              colors: ["#26A17B", "#34D399", "#F3BA2F", "#FFFFFF"],
              disableForReducedMotion: true,
            });
          } catch (_) {
            // Ignore confetti errors
          }
        }
        const rewardText =
          res.reward_type === "usdt"
            ? `+$${Number(res.reward_amount || 0).toFixed(4)} USDT`
            : `+${Number(res.reward_amount || 0).toLocaleString()} TM`;
        setCode("");
        setLastSuccess(`Redeemed ${res.code}! ${rewardText} added to your vault.`);
        onRedeemed?.(res);
        onToast?.({
          type: "success",
          title: `Code ${res.code} Claimed!`,
          message: `${rewardText} credited to your balance.`,
        });
      }
    } catch (err) {
      haptic("error");
      const msg = err?.message || "Could not redeem promo code.";
      setInlineError(msg);
      onToast?.({
        type: "error",
        title: "Promo Code Error",
        message: msg,
      });
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <section className="tm-glass-card relative overflow-hidden p-4 space-y-3 border-mint/25">
      <div className="pointer-events-none absolute -top-10 -right-10 w-28 h-28 rounded-full bg-mint/12 blur-2xl" />

      <div className="relative z-10 flex items-center gap-3">
        <Icon3D
          name="gift-box"
          alt="Redeem Promo Code"
          glow="gold"
          className="w-10 h-10 shrink-0"
        />
        <div className="min-w-0 flex-1">
          <h3 className="text-sm font-extrabold text-white leading-tight">
            Redeem Promo Code
          </h3>
          <p className="text-[11px] text-slate-400 mt-0.5 truncate">
            Paste a voucher code to claim instant TM or USDT drops
          </p>
        </div>
      </div>

      <form onSubmit={handleSubmit} className="relative z-10 flex items-center gap-2">
        <input
          type="text"
          value={code}
          onChange={(e) => {
            setCode(e.target.value.toUpperCase());
            if (inlineError) setInlineError("");
          }}
          placeholder="ENTER CODE (E.G. WEEKEND50)"
          maxLength={32}
          autoCapitalize="characters"
          className="flex-1 min-w-0 px-3.5 py-2.5 rounded-xl bg-[#0B1215] border border-white/15 focus:border-mint/60 font-mono text-xs font-bold tracking-wider text-white placeholder-slate-500 uppercase focus:outline-none transition-colors"
        />
        <button
          type="submit"
          disabled={submitting || !code.trim()}
          className="shrink-0 tm-btn-3d-emerald py-2.5 px-4 text-xs font-extrabold flex items-center gap-1.5 disabled:opacity-45"
        >
          {submitting ? (
            <Loader2 className="w-3.5 h-3.5 animate-spin" />
          ) : (
            <Sparkles className="w-3.5 h-3.5" />
          )}
          <span>Claim</span>
        </button>
      </form>

      {inlineError && (
        <div className="relative z-10 flex items-center gap-1.5 text-[11px] text-red-400 font-medium px-0.5">
          <AlertCircle className="w-3.5 h-3.5 shrink-0" />
          <span>{inlineError}</span>
        </div>
      )}

      {lastSuccess && (
        <div className="relative z-10 flex items-center gap-1.5 text-[11px] text-mint font-semibold px-0.5">
          <CheckCircle2 className="w-3.5 h-3.5 shrink-0" />
          <span>{lastSuccess}</span>
        </div>
      )}
    </section>
  );
}
