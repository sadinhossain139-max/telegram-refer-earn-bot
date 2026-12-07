import { useEffect, useState } from "react";
import { AnimatePresence, motion } from "framer-motion";
import {
  AlertCircle,
  ArrowUpRight,
  Camera,
  Check,
  CheckCircle2,
  Clock,
  Copy,
  Instagram,
  Loader2,
  Lock,
  ShieldCheck,
  X,
} from "lucide-react";
import { api } from "../lib/api";
import {
  copyToClipboard,
  haptic,
  openExternalLink,
  openTelegramLink,
  setupBackButton,
} from "../lib/tg";

function fmtTimer(sec) {
  const s = Math.max(0, Math.floor(Number(sec || 0)));
  const m = Math.floor(s / 60);
  const r = s % 60;
  return `${String(m).padStart(2, "0")}:${String(r).padStart(2, "0")}`;
}

export function TaskDetailModal({
  task,
  open,
  onClose,
  onVerified,
  onOpenConnect,
  onToast,
  xAccount,
  tiktokAccount,
  instagramAccount,
}) {
  const [started, setStarted] = useState(Boolean(task?.started));
  const [startRem, setStartRem] = useState(Number(task?.start_remaining_seconds ?? task?.countdown_seconds ?? 30));
  const [failCd, setFailCd] = useState(Number(task?.fail_cooldown_seconds || 0));
  const [starting, setStarting] = useState(false);
  const [verifying, setVerifying] = useState(false);
  const [failMsg, setFailMsg] = useState("");
  const [copiedLink, setCopiedLink] = useState(false);
  const [imgExpanded, setImgExpanded] = useState(false);

  useEffect(() => {
    if (!task) return;
    setStarted(Boolean(task.started));
    setStartRem(Number(task.start_remaining_seconds ?? task.countdown_seconds ?? 30));
    setFailCd(Number(task.fail_cooldown_seconds || 0));
    setFailMsg("");
    setImgExpanded(false);
  }, [task]);

  useEffect(() => {
    if (!open) return undefined;
    return setupBackButton(true, onClose);
  }, [open, onClose]);

  useEffect(() => {
    if (!open) return undefined;
    if ((!started || startRem <= 0) && failCd <= 0) return undefined;
    const id = setInterval(() => {
      if (started && startRem > 0) {
        setStartRem((prev) => Math.max(0, prev - 1));
      }
      if (failCd > 0) {
        setFailCd((prev) => Math.max(0, prev - 1));
      }
    }, 1000);
    return () => clearInterval(id);
  }, [open, started, startRem, failCd]);

  if (!open || !task) return null;

  const platform = String(task.platform || "telegram").toLowerCase();
  const totalCd = Math.max(1, Number(task.countdown_seconds || 30));
  const progressPct = started
    ? Math.min(100, Math.max(0, Math.round(((totalCd - startRem) / totalCd) * 100)))
    : 0;

  const needsConnect =
    (platform === "twitter" && !xAccount) ||
    (platform === "tiktok" && !tiktokAccount) ||
    (platform === "instagram" && !instagramAccount);

  const providerLabel =
    platform === "twitter"
      ? "X (Twitter)"
      : platform === "tiktok"
      ? "TikTok"
      : platform === "instagram"
      ? "Instagram"
      : "Telegram";

  const openTaskUrl = (url) => {
    if (!url) return;
    if (platform === "telegram" || url.includes("t.me/")) {
      openTelegramLink(url);
    } else {
      openExternalLink(url);
    }
  };

  const handleStartTask = async () => {
    if (starting) return;
    setStarting(true);
    setFailMsg("");
    try {
      const res = await api.startTask(task.id);
      haptic("medium");
      setStarted(true);
      setStartRem(Number(res.remaining_seconds ?? totalCd));
      openTaskUrl(res.task_url || task.invite_link);
    } catch (err) {
      haptic("error");
      onToast?.({
        type: "error",
        title: "Cannot Start Task",
        message: err?.message || "Please try again.",
      });
    } finally {
      setStarting(false);
    }
  };

  const handleVerifyTask = async () => {
    if (verifying || startRem > 0 || failCd > 0) return;
    setVerifying(true);
    setFailMsg("");
    try {
      const res = await api.verifyTask(task.id);
      haptic("success");
      onVerified?.(task, res);
      onClose?.();
    } catch (err) {
      haptic("error");
      const retry = Number(err?.data?.retry_after_seconds || err?.data?.cooldown_seconds || 0);
      if (retry > 0) {
        setFailCd(retry);
      }
      const msg = err?.data?.detail || err?.message || "Verification failed. Please check you completed the task.";
      setFailMsg(msg);
    } finally {
      setVerifying(false);
    }
  };

  const handleCopyLink = async () => {
    if (!task.invite_link) return;
    const ok = await copyToClipboard(task.invite_link);
    if (ok) {
      haptic("success");
      setCopiedLink(true);
      setTimeout(() => setCopiedLink(false), 1500);
    }
  };

  return (
    <AnimatePresence>
      <motion.div
        initial={{ opacity: 0 }}
        animate={{ opacity: 1 }}
        exit={{ opacity: 0 }}
        className="fixed inset-0 z-50 bg-black/75 backdrop-blur-sm flex items-end justify-center"
        onClick={onClose}
      >
        <motion.div
          initial={{ y: "100%" }}
          animate={{ y: 0 }}
          exit={{ y: "100%" }}
          transition={{ type: "spring", stiffness: 360, damping: 32 }}
          onClick={(e) => e.stopPropagation()}
          className="w-full max-w-md max-h-[90vh] overflow-y-auto rounded-t-3xl bg-gradient-to-b from-[#16252C] to-[#0B1215] border-t border-emerald-400/30 p-5 pb-safe space-y-4 shadow-[0_-16px_48px_rgba(0,0,0,0.7)]"
        >
          {/* Header */}
          <div className="flex items-start justify-between gap-3">
            <div className="flex items-start gap-2.5 min-w-0">
              <div className="w-10 h-10 rounded-2xl bg-[#0B1215] border border-white/10 flex items-center justify-center shrink-0">
                {platform === "instagram" ? (
                  <Instagram className="w-5 h-5 text-pink-400" />
                ) : (
                  <ShieldCheck className="w-5 h-5 text-mint" />
                )}
              </div>
              <div className="min-w-0">
                <div className="flex items-center gap-1.5 flex-wrap">
                  <span className="px-2 py-0.5 rounded-full bg-mint/15 border border-mint/40 text-[10px] font-extrabold text-mint">
                    +${Number(task.reward || 0).toFixed(4)} USDT
                  </span>
                  <span className="px-2 py-0.5 rounded-full bg-white/5 border border-white/10 text-[10px] font-bold text-slate-300">
                    {task.requires_screenshot ? "Screenshot Required 📸" : "Auto-Verified ✓"}
                  </span>
                </div>
                <h3 className="text-base font-extrabold text-white mt-1 leading-snug">
                  {task.title}
                </h3>
              </div>
            </div>
            <button
              type="button"
              onClick={onClose}
              className="p-1.5 rounded-xl bg-white/5 text-slate-400 hover:text-white shrink-0"
            >
              <X className="w-4 h-4" />
            </button>
          </div>

          {/* Instructions Box */}
          <div className="p-3.5 rounded-2xl bg-[#0B1215]/85 border border-white/10 space-y-2 text-xs">
            <p className="font-bold text-emerald-300 uppercase tracking-wider text-[10px]">
              Task Instructions
            </p>
            {task.instruction_text ? (
              <p className="text-slate-200 whitespace-pre-line leading-relaxed">
                {task.instruction_text}
              </p>
            ) : (
              <ol className="list-decimal list-inside space-y-1 text-slate-300">
                <li>Tap <b>Start Task &amp; Open Link</b> below.</li>
                <li>Complete the {providerLabel} action{task.ig_required_keyword ? ` (include "${task.ig_required_keyword}")` : ""}.</li>
                <li>Return here and tap <b>Submit &amp; Verify Task</b> after the timer finishes.</li>
              </ol>
            )}
            {Number(task.stay_hours || 0) > 0 && (
              <p className="text-[11px] text-amber-300/90 flex items-center gap-1 pt-1">
                <Clock className="w-3.5 h-3.5 shrink-0" />
                <span>Retention hold: Stay joined for {task.stay_hours}h to keep your reward.</span>
              </p>
            )}
          </div>

          {/* Optional Guide Screenshot */}
          {task.instruction_image_url && (
            <div className="space-y-1.5">
              <p className="text-[10px] font-bold uppercase tracking-wider text-slate-400 flex items-center gap-1">
                <Camera className="w-3 h-3" />
                <span>Reference Guide</span>
              </p>
              <button
                type="button"
                onClick={() => setImgExpanded((v) => !v)}
                className="w-full rounded-2xl overflow-hidden border border-white/10 bg-[#0B1215]"
              >
                <img
                  src={task.instruction_image_url}
                  alt="Task guide"
                  className={`w-full object-cover transition-all ${imgExpanded ? "max-h-96" : "max-h-36"}`}
                />
              </button>
            </div>
          )}

          {/* Task Link Preview */}
          {task.invite_link && (
            <div className="p-2.5 rounded-xl bg-[#0B1215]/80 border border-white/10 flex items-center justify-between gap-2">
              <span className="font-mono text-[11px] text-slate-300 truncate">
                {task.invite_link}
              </span>
              <button
                type="button"
                onClick={handleCopyLink}
                className="px-2.5 py-1 rounded-lg bg-white/5 border border-white/10 text-[10px] font-bold text-slate-200 flex items-center gap-1 shrink-0"
              >
                {copiedLink ? <Check className="w-3 h-3 text-mint" /> : <Copy className="w-3 h-3" />}
                <span>{copiedLink ? "Copied" : "Copy"}</span>
              </button>
            </div>
          )}

          {/* Failure / Cooldown Banner */}
          {(failMsg || failCd > 0) && (
            <div className="p-3 rounded-2xl bg-red-500/10 border border-red-500/30 flex items-start gap-2 text-xs text-red-200">
              <AlertCircle className="w-4 h-4 text-red-400 shrink-0 mt-0.5" />
              <div>
                <p className="font-semibold">{failMsg || "Verification cooldown active."}</p>
                {failCd > 0 && (
                  <p className="text-[11px] text-red-300/90 mt-0.5">
                    Retry available in <span className="font-mono font-bold">{fmtTimer(failCd)}</span>
                  </p>
                )}
              </div>
            </div>
          )}

          {/* Smart 2-Stage Action Area */}
          {needsConnect ? (
            <button
              type="button"
              onClick={() => {
                onClose?.();
                onOpenConnect?.(platform);
              }}
              className="w-full tm-btn-3d-gold py-3.5 px-4 text-sm font-extrabold flex items-center justify-center gap-2"
            >
              <span>Connect {providerLabel} Account First →</span>
            </button>
          ) : !started ? (
            <button
              type="button"
              disabled={starting}
              onClick={handleStartTask}
              className="w-full tm-btn-3d-emerald py-3.5 px-4 text-sm font-extrabold flex items-center justify-center gap-2 disabled:opacity-60"
            >
              {starting ? (
                <>
                  <Loader2 className="w-4 h-4 animate-spin" />
                  <span>Starting...</span>
                </>
              ) : (
                <>
                  <span>Start Task &amp; Open Link</span>
                  <ArrowUpRight className="w-4 h-4" />
                </>
              )}
            </button>
          ) : (
            <div className="space-y-2.5">
              {startRem > 0 && (
                <div className="w-full h-1.5 rounded-full bg-white/10 overflow-hidden">
                  <div
                    className="h-full bg-gradient-to-r from-emerald-400 to-mint transition-all duration-500"
                    style={{ width: `${progressPct}%` }}
                  />
                </div>
              )}

              {failCd > 0 ? (
                <button
                  type="button"
                  disabled
                  className="w-full py-3.5 px-4 rounded-full bg-red-500/15 border border-red-500/35 text-xs font-extrabold text-red-300 flex items-center justify-center gap-2 opacity-80"
                >
                  <Lock className="w-4 h-4" />
                  <span>Retry Available in {fmtTimer(failCd)} 🔒</span>
                </button>
              ) : startRem > 0 ? (
                <button
                  type="button"
                  disabled
                  className="w-full py-3.5 px-4 rounded-full bg-white/5 border border-white/15 text-xs font-extrabold text-slate-300 flex items-center justify-center gap-2"
                >
                  <Clock className="w-4 h-4 text-gold animate-pulse" />
                  <span>Submit Unlocks in {fmtTimer(startRem)} ⏳</span>
                </button>
              ) : (
                <button
                  type="button"
                  disabled={verifying}
                  onClick={handleVerifyTask}
                  className="w-full tm-btn-3d-gold py-3.5 px-4 text-sm font-extrabold flex items-center justify-center gap-2 disabled:opacity-60"
                >
                  {verifying ? (
                    <>
                      <Loader2 className="w-4 h-4 animate-spin" />
                      <span>Verifying...</span>
                    </>
                  ) : (
                    <>
                      <CheckCircle2 className="w-4 h-4" />
                      <span>Submit &amp; Verify Task ✓</span>
                    </>
                  )}
                </button>
              )}

              <button
                type="button"
                onClick={() => openTaskUrl(task.invite_link)}
                className="w-full py-2 text-xs font-bold text-emerald-300 hover:text-emerald-200 flex items-center justify-center gap-1"
              >
                <span>Re-open Link</span>
                <ArrowUpRight className="w-3.5 h-3.5" />
              </button>
            </div>
          )}
        </motion.div>
      </motion.div>
    </AnimatePresence>
  );
}
