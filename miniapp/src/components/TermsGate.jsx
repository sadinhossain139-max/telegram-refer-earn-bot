import { useState } from "react";
import { motion } from "framer-motion";
import { Check, Loader2, ShieldCheck } from "lucide-react";
import { haptic } from "../lib/tg";
import { Icon3D } from "./Icon3D";

const TERMS_SECTIONS = [
  {
    title: "1. Fair Play & Anti-Fraud",
    body: "One account per user; automated scripts, fake engagements, VPN/proxy abuse, or leaving task channels early will void rewards and may restrict access.",
  },
  {
    title: "2. Tasks, Referrals & Payouts",
    body: "Valid task verification and referral qualification rules apply; USDT withdrawals (BEP-20 / Binance UID) follow published minimums and verification checks.",
  },
  {
    title: "3. Sponsored Content & Ads",
    body: "By continuing, you consent to viewing optional rewarded video ads, sponsored tasks, and occasional interstitial ads that help fund platform rewards.",
  },
  {
    title: "4. Privacy & Social Verification",
    body: "Your Telegram ID and optionally linked X/TikTok handles are used solely for task verification, anti-fraud checks, and payout processing.",
  },
];

export function TermsGate({ onAccept }) {
  const [checked, setChecked] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [errorMsg, setErrorMsg] = useState("");

  const handleToggle = () => {
    if (submitting) return;
    haptic("selection");
    setChecked((prev) => !prev);
    if (errorMsg) setErrorMsg("");
  };

  const handleContinue = async () => {
    if (!checked || submitting) return;
    setSubmitting(true);
    setErrorMsg("");
    haptic("medium");
    try {
      await onAccept();
      haptic("success");
    } catch (err) {
      haptic("error");
      setErrorMsg(err?.message || "Could not save acceptance. Please try again.");
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="tm-ambient-bg min-h-screen flex flex-col justify-center px-4 py-8">
      <div className="max-w-md w-full mx-auto">
        <motion.div
          initial={{ opacity: 0, y: 16 }}
          animate={{ opacity: 1, y: 0 }}
          className="tm-glass-card p-5 space-y-4"
        >
          {/* Header */}
          <div className="flex flex-col items-center text-center pt-1">
            <div className="relative flex items-center justify-center mb-3">
              <div className="pointer-events-none absolute inset-0 rounded-full bg-mint/25 blur-xl scale-125" />
              <Icon3D
                name="verified-shield"
                alt="Terms and Conditions"
                float
                glow="emerald"
                className="relative z-10 w-16 h-16"
              />
            </div>

            <h1 className="text-xl font-extrabold text-white tracking-tight">
              Welcome to Task Mine
            </h1>
            <p className="mt-1 text-xs text-slate-400 leading-relaxed">
              Review and accept our terms to access your dashboard.
            </p>
          </div>

          {/* Scrollable Terms Summary */}
          <div className="max-h-60 overflow-y-auto space-y-3 p-3.5 rounded-2xl bg-[#0B1215]/75 border border-emerald-400/15">
            {TERMS_SECTIONS.map((sec) => (
              <div key={sec.title} className="space-y-1">
                <h2 className="text-xs font-extrabold text-mint">
                  {sec.title}
                </h2>
                <p className="text-[11px] text-slate-300 leading-relaxed">
                  {sec.body}
                </p>
              </div>
            ))}
          </div>

          {/* Interactive Animated Checkbox */}
          <button
            type="button"
            role="checkbox"
            aria-checked={checked}
            onClick={handleToggle}
            className={`w-full flex items-start gap-3 p-3 rounded-2xl border text-left transition-all active:scale-[0.99] ${
              checked
                ? "bg-emeraldBrand/15 border-mint/50"
                : "bg-[#0B1215]/60 border-white/10 hover:border-emerald-400/30"
            }`}
          >
            <span
              className={`mt-0.5 w-5 h-5 rounded-md flex items-center justify-center shrink-0 border transition-all ${
                checked
                  ? "bg-gradient-to-br from-[#3EE0A6] to-[#26A17B] border-mint text-[#05110E] shadow-[0_0_12px_rgba(52,211,153,0.45)]"
                  : "bg-[#111C21] border-slate-500/60"
              }`}
            >
              {checked && (
                <motion.span
                  initial={{ scale: 0.4, opacity: 0 }}
                  animate={{ scale: 1, opacity: 1 }}
                  transition={{ type: "spring", stiffness: 500, damping: 24 }}
                >
                  <Check className="w-3.5 h-3.5" strokeWidth={3} />
                </motion.span>
              )}
            </span>
            <span className="text-xs font-semibold text-slate-200 leading-snug">
              I have read and agree to the Task Mine Terms &amp; Conditions and
              Privacy Policy
            </span>
          </button>

          {errorMsg && (
            <div className="px-3 py-2 rounded-xl bg-red-500/12 border border-red-500/30 text-xs text-red-400 text-center">
              {errorMsg}
            </div>
          )}

          {/* Continue Button */}
          <button
            type="button"
            disabled={!checked || submitting}
            onClick={handleContinue}
            className="w-full py-3.5 px-4 tm-btn-3d-emerald flex items-center justify-center gap-2 text-sm disabled:opacity-45 disabled:cursor-not-allowed"
          >
            {submitting ? (
              <>
                <Loader2 className="w-4 h-4 animate-spin" />
                <span>Saving...</span>
              </>
            ) : (
              <>
                <ShieldCheck className="w-4 h-4" />
                <span>Continue to Dashboard</span>
              </>
            )}
          </button>
        </motion.div>
      </div>
    </div>
  );
}
