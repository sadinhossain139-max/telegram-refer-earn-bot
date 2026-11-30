import { useEffect, useState } from "react";
import confetti from "canvas-confetti";
import { AnimatePresence, motion } from "framer-motion";
import {
  AlertCircle,
  Check,
  CheckCircle2,
  Clock,
  Copy,
  ExternalLink,
  Film,
  Heart,
  Loader2,
  ShieldCheck,
  Users,
  X,
} from "lucide-react";
import { api } from "../lib/api";
import {
  copyToClipboard,
  haptic,
  openExternalLink,
  setupBackButton,
} from "../lib/tg";
import { TikTokLogo } from "./BrandIcons";

const TT_HANDLE_RE = /^[A-Za-z0-9._]{2,24}$/;

export function TikTokConnectModal({
  isOpen,
  onClose,
  onConnected,
  onToast,
  animationsEnabled = true,
}) {
  const [step, setStep] = useState(1); // 1 | 2 | 3 (success)
  const [username, setUsername] = useState("");
  const [bioCode, setBioCode] = useState("");
  const [boundUsername, setBoundUsername] = useState("");
  const [expiresAtMs, setExpiresAtMs] = useState(0);
  const [remainingSec, setRemainingSec] = useState(0);

  const [submitting, setSubmitting] = useState(false);
  const [copiedCode, setCopiedCode] = useState(false);
  const [errorMsg, setErrorMsg] = useState("");
  const [shaking, setShaking] = useState(false);
  const [verifiedAccount, setVerifiedAccount] = useState(null);

  // Reset state whenever drawer opens fresh
  useEffect(() => {
    if (isOpen) {
      setStep(1);
      setUsername("");
      setBioCode("");
      setBoundUsername("");
      setExpiresAtMs(0);
      setRemainingSec(0);
      setSubmitting(false);
      setCopiedCode(false);
      setErrorMsg("");
      setShaking(false);
      setVerifiedAccount(null);
    }
  }, [isOpen]);

  // Telegram BackButton closes drawer cleanly
  useEffect(() => {
    if (!isOpen) return undefined;
    return setupBackButton(true, () => {
      if (!submitting) onClose?.();
    });
  }, [isOpen, submitting, onClose]);

  // Live 15-minute expiry countdown in Step 2
  useEffect(() => {
    if (!isOpen || step !== 2 || !expiresAtMs) return undefined;
    const tick = () => {
      const sec = Math.max(0, Math.floor((expiresAtMs - Date.now()) / 1000));
      setRemainingSec(sec);
    };
    tick();
    const id = setInterval(tick, 1000);
    return () => clearInterval(id);
  }, [isOpen, step, expiresAtMs]);

  const cleanedUsername = username.trim().replace(/^@+/, "");
  const isHandleValid = TT_HANDLE_RE.test(cleanedUsername);
  const showHandleValidation = cleanedUsername.length > 0;

  const triggerShake = () => {
    setShaking(true);
    setTimeout(() => setShaking(false), 480);
  };

  const handleGenerateCode = async (e) => {
    e.preventDefault();
    if (!isHandleValid || submitting) {
      haptic("error");
      triggerShake();
      setErrorMsg(
        "Enter a valid TikTok username (2–24 letters, numbers, dots, or underscores)."
      );
      return;
    }

    setSubmitting(true);
    setErrorMsg("");
    haptic("medium");
    try {
      const res = await api.startTikTokConnect(cleanedUsername);
      setBioCode(res.code);
      setBoundUsername(res.username || cleanedUsername.toLowerCase());
      setExpiresAtMs(Date.now() + Number(res.expires_in || 900) * 1000);
      setStep(2);
      haptic("success");
    } catch (err) {
      haptic("error");
      triggerShake();
      setErrorMsg(err?.message || "Could not generate bio code. Please retry.");
    } finally {
      setSubmitting(false);
    }
  };

  const handleCopyCode = async () => {
    if (!bioCode) return;
    const ok = await copyToClipboard(bioCode);
    if (ok) {
      haptic("light");
      setCopiedCode(true);
      setTimeout(() => setCopiedCode(false), 1800);
    }
  };

  const handleVerifyBio = async () => {
    if (submitting) return;
    setSubmitting(true);
    setErrorMsg("");
    haptic("medium");

    try {
      const res = await api.verifyTikTokConnect();
      if (res?.ok && res?.tiktok_account) {
        haptic("success");
        if (animationsEnabled) {
          try {
            confetti({
              particleCount: 65,
              spread: 72,
              origin: { y: 0.68 },
              colors: ["#34D399", "#26A17B", "#F3BA2F", "#25F4EE", "#FE2C55"],
              disableForReducedMotion: true,
            });
          } catch (_) {
            // Ignore canvas errors
          }
        }
        setVerifiedAccount(res.tiktok_account);
        setStep(3);
        onConnected?.(res.tiktok_account);
        onToast?.({
          type: "success",
          title: "TikTok Account Verified!",
          message: `@${res.tiktok_account.tt_username} is now linked to Task Mine.`,
        });
      }
    } catch (err) {
      haptic("error");
      triggerShake();
      setErrorMsg(
        err?.message || "Verification failed. Please check your TikTok bio and retry."
      );
    } finally {
      setSubmitting(false);
    }
  };

  const mins = String(Math.floor(remainingSec / 60)).padStart(2, "0");
  const secs = String(remainingSec % 60).padStart(2, "0");

  return (
    <AnimatePresence>
      {isOpen && (
        <motion.div
          initial={{ opacity: 0 }}
          animate={{ opacity: 1 }}
          exit={{ opacity: 0 }}
          onClick={() => !submitting && onClose?.()}
          className="fixed inset-0 z-50 bg-black/75 backdrop-blur-sm flex items-end justify-center p-3 pb-safe"
        >
          <motion.div
            initial={{ y: "100%" }}
            animate={
              shaking
                ? { y: 0, x: [0, -8, 8, -6, 6, -3, 3, 0] }
                : { y: 0, x: 0 }
            }
            exit={{ y: "100%" }}
            transition={{ type: "spring", stiffness: 360, damping: 34 }}
            onClick={(e) => e.stopPropagation()}
            className="w-full max-w-md bg-[#111C21] border border-emerald-400/25 rounded-3xl p-5 shadow-2xl max-h-[90vh] overflow-y-auto no-scrollbar"
          >
            {/* Header */}
            <div className="flex items-center justify-between gap-3 mb-4">
              <div className="flex items-center gap-2.5">
                <div className="w-9 h-9 rounded-xl bg-[#0B1215] border border-white/15 flex items-center justify-center overflow-hidden shrink-0">
                  <TikTokLogo className="w-8 h-8" />
                </div>
                <div>
                  <h3 className="text-base font-extrabold text-white leading-tight">
                    {step === 3
                      ? "TikTok Connected"
                      : step === 2
                      ? "Verify TikTok Bio Code"
                      : "Connect TikTok"}
                  </h3>
                  <p className="text-[11px] text-slate-400">
                    {step === 3
                      ? "Ready for TikTok Follow, Comment & Like tasks"
                      : `Step ${step} of 2 · Bio-Code Ownership Check`}
                  </p>
                </div>
              </div>
              <button
                type="button"
                disabled={submitting}
                onClick={() => onClose?.()}
                className="p-1.5 rounded-xl bg-white/5 text-slate-400 hover:text-white"
              >
                <X className="w-4 h-4" />
              </button>
            </div>

            {/* STEP 1: Enter TikTok Username */}
            {step === 1 && (
              <form onSubmit={handleGenerateCode} className="space-y-4">
                <div>
                  <label className="block text-xs font-semibold text-slate-300 mb-1.5">
                    Your TikTok Username
                  </label>
                  <div className="relative">
                    <span className="absolute left-3.5 top-1/2 -translate-y-1/2 text-sm font-mono font-bold text-emerald-300">
                      @
                    </span>
                    <input
                      type="text"
                      autoComplete="off"
                      autoCapitalize="none"
                      value={username}
                      onChange={(e) => {
                        setUsername(e.target.value);
                        if (errorMsg) setErrorMsg("");
                      }}
                      placeholder="username"
                      className={`w-full pl-8 pr-10 py-3 rounded-xl bg-[#0B1215] border focus:outline-none text-sm font-mono text-white placeholder:text-slate-500 transition-colors ${
                        !showHandleValidation
                          ? "border-emerald-400/25 focus:border-mint"
                          : isHandleValid
                          ? "border-mint/70"
                          : "border-red-500/70"
                      }`}
                    />
                    {showHandleValidation && (
                      <div className="absolute right-3 top-1/2 -translate-y-1/2">
                        {isHandleValid ? (
                          <CheckCircle2 className="w-4 h-4 text-mint" />
                        ) : (
                          <AlertCircle className="w-4 h-4 text-red-400" />
                        )}
                      </div>
                    )}
                  </div>
                </div>

                <div className="p-3 rounded-xl bg-[#0B1215]/85 border border-emerald-400/15 flex items-start gap-2.5 text-xs text-slate-300">
                  <ShieldCheck className="w-4 h-4 text-mint shrink-0 mt-0.5" />
                  <span>
                    1 TikTok account can only be linked to 1 Task Mine profile
                  </span>
                </div>

                {errorMsg && (
                  <div className="p-3 rounded-xl bg-red-500/10 border border-red-500/30 text-xs text-red-300">
                    {errorMsg}
                  </div>
                )}

                <button
                  type="submit"
                  disabled={submitting || !isHandleValid}
                  className="w-full tm-btn-emerald py-3.5 px-4 text-sm flex items-center justify-center gap-2 disabled:opacity-50"
                >
                  {submitting ? (
                    <>
                      <Loader2 className="w-4 h-4 animate-spin" />
                      <span>Generating Code...</span>
                    </>
                  ) : (
                    <span>Generate Bio Code</span>
                  )}
                </button>
              </form>
            )}

            {/* STEP 2: Add Code to TikTok Bio & Verify */}
            {step === 2 && (
              <div className="space-y-4">
                {/* Glowing Monospace Code Box */}
                <div className="p-4 rounded-2xl bg-[#0B1215] border border-mint/40 shadow-mint-glow">
                  <div className="flex items-center justify-between text-[11px] text-slate-400 mb-2">
                    <span>
                      Linking <strong className="text-emerald-200">@{boundUsername}</strong>
                    </span>
                    <span className="inline-flex items-center gap-1 font-mono text-gold font-bold">
                      <Clock className="w-3 h-3" />
                      <span>
                        {mins}:{secs}
                      </span>
                    </span>
                  </div>

                  <div className="flex items-center justify-between gap-2">
                    <code className="text-2xl font-mono font-extrabold tracking-widest text-mint">
                      {bioCode}
                    </code>
                    <button
                      type="button"
                      onClick={handleCopyCode}
                      className="px-3 py-2 rounded-xl bg-emeraldBrand/20 border border-mint/35 text-xs font-bold text-mint flex items-center gap-1.5 active:scale-95 transition-transform"
                    >
                      {copiedCode ? (
                        <>
                          <Check className="w-3.5 h-3.5" />
                          <span>Copied!</span>
                        </>
                      ) : (
                        <>
                          <Copy className="w-3.5 h-3.5" />
                          <span>Copy Code</span>
                        </>
                      )}
                    </button>
                  </div>
                </div>

                {/* 3-Step Visual Checklist */}
                <div className="p-3.5 rounded-2xl bg-[#0B1215]/80 border border-white/10 space-y-2.5 text-xs text-slate-300">
                  {[
                    "Copy the code above.",
                    "Paste it into your TikTok Bio & Save.",
                    "Return here and tap Verify My TikTok (you can delete the code from your bio right after!).",
                  ].map((item, idx) => (
                    <div key={idx} className="flex items-start gap-2.5">
                      <span className="w-5 h-5 rounded-full bg-emeraldBrand/20 border border-mint/35 text-mint font-mono text-[11px] font-bold flex items-center justify-center shrink-0 mt-0.5">
                        {idx + 1}
                      </span>
                      <p className="leading-snug">{item}</p>
                    </div>
                  ))}
                </div>

                {errorMsg && (
                  <div className="p-3 rounded-xl bg-red-500/10 border border-red-500/35 text-xs text-red-300 leading-snug">
                    {errorMsg}
                  </div>
                )}

                <div className="space-y-2.5">
                  <button
                    type="button"
                    onClick={() => {
                      haptic("light");
                      openExternalLink("https://www.tiktok.com/");
                    }}
                    className="w-full py-3 px-4 rounded-xl bg-white/10 border border-white/20 hover:bg-white/15 text-xs font-bold text-white flex items-center justify-center gap-2 active:scale-[0.98] transition-all"
                  >
                    <TikTokLogo className="w-4 h-4" />
                    <span>Open TikTok</span>
                    <ExternalLink className="w-3.5 h-3.5 text-slate-300" />
                  </button>

                  <button
                    type="button"
                    disabled={submitting || remainingSec <= 0}
                    onClick={handleVerifyBio}
                    className="w-full tm-btn-emerald py-3.5 px-4 text-sm flex items-center justify-center gap-2 disabled:opacity-55"
                  >
                    {submitting ? (
                      <>
                        <Loader2 className="w-4 h-4 animate-spin" />
                        <span>Checking TikTok Bio...</span>
                      </>
                    ) : (
                      <>
                        <ShieldCheck className="w-4 h-4" />
                        <span>Verify My TikTok</span>
                      </>
                    )}
                  </button>

                  <button
                    type="button"
                    disabled={submitting}
                    onClick={() => {
                      haptic("light");
                      setErrorMsg("");
                      setStep(1);
                    }}
                    className="w-full py-2 text-xs font-semibold text-slate-400 hover:text-slate-200"
                  >
                    Change @username
                  </button>
                </div>
              </div>
            )}

            {/* STEP 3: Verified Stats Summary */}
            {step === 3 && verifiedAccount && (
              <div className="space-y-4 text-center">
                <div className="mx-auto w-14 h-14 rounded-2xl bg-emeraldBrand/20 border border-mint/40 flex items-center justify-center shadow-mint-glow">
                  <CheckCircle2 className="w-7 h-7 text-mint" />
                </div>

                <div>
                  <p className="text-base font-extrabold text-white">
                    @{verifiedAccount.tt_username}
                  </p>
                  <p className="text-xs text-slate-400 mt-0.5">
                    You can safely remove the code from your TikTok bio now.
                  </p>
                </div>

                <div className="grid grid-cols-3 gap-2">
                  <div className="p-2.5 rounded-xl bg-[#0B1215]/85 border border-emerald-400/20">
                    <div className="flex items-center justify-center gap-1 text-[10px] text-slate-400">
                      <Users className="w-3 h-3 text-mint" />
                      <span>Followers</span>
                    </div>
                    <p className="mt-1 font-mono text-sm font-extrabold text-white">
                      {Number(verifiedAccount.followers_count || 0).toLocaleString()}
                    </p>
                  </div>

                  <div className="p-2.5 rounded-xl bg-[#0B1215]/85 border border-emerald-400/20">
                    <div className="flex items-center justify-center gap-1 text-[10px] text-slate-400">
                      <Heart className="w-3 h-3 text-[#FE2C55]" />
                      <span>Likes</span>
                    </div>
                    <p className="mt-1 font-mono text-sm font-extrabold text-gold">
                      {Number(verifiedAccount.likes_count || 0).toLocaleString()}
                    </p>
                  </div>

                  <div className="p-2.5 rounded-xl bg-[#0B1215]/85 border border-emerald-400/20">
                    <div className="flex items-center justify-center gap-1 text-[10px] text-slate-400">
                      <Film className="w-3 h-3 text-[#25F4EE]" />
                      <span>Videos</span>
                    </div>
                    <p className="mt-1 font-mono text-sm font-extrabold text-emerald-200">
                      {Number(verifiedAccount.video_count || 0).toLocaleString()}
                    </p>
                  </div>
                </div>

                <button
                  type="button"
                  onClick={() => {
                    haptic("light");
                    onClose?.();
                  }}
                  className="w-full tm-btn-emerald py-3 px-4 text-sm"
                >
                  Start Earning on TikTok
                </button>
              </div>
            )}
          </motion.div>
        </motion.div>
      )}
    </AnimatePresence>
  );
}
