import { useEffect, useRef, useState } from "react";
import confetti from "canvas-confetti";
import { AnimatePresence, motion } from "framer-motion";
import {
  AlertTriangle,
  CheckCircle2,
  Clock,
  ExternalLink,
  History,
  Loader2,
  Radio,
  ShieldCheck,
  Sparkles,
  Users,
  XCircle,
} from "lucide-react";
import { api } from "../lib/api";
import { haptic, openTelegramLink } from "../lib/tg";
import { formatShortDate, formatUsdt, getCountdownState } from "../lib/time";

function TasksSkeleton() {
  return (
    <div className="space-y-3">
      {[1, 2, 3].map((n) => (
        <div key={n} className="tm-card p-4 space-y-3">
          <div className="flex items-center gap-3">
            <div className="w-10 h-10 rounded-xl tm-skeleton" />
            <div className="flex-1 space-y-2">
              <div className="h-4 w-3/5 rounded tm-skeleton" />
              <div className="h-3 w-2/5 rounded tm-skeleton" />
            </div>
          </div>
          <div className="grid grid-cols-2 gap-2">
            <div className="h-10 rounded-xl tm-skeleton" />
            <div className="h-10 rounded-xl tm-skeleton" />
          </div>
        </div>
      ))}
    </div>
  );
}

export function TasksPage({
  loading,
  subTab = "available",
  onSubTabChange,
  available = [],
  monitoring = [],
  history = [],
  serverOffsetMs = 0,
  deepLinkTaskId = null,
  onClearDeepLink,
  onTaskClaimed,
  onForceJoinRequired,
  onToast,
  animationsEnabled = true,
}) {
  const [readyIds, setReadyIds] = useState(() => new Set());
  const [verifyingId, setVerifyingId] = useState(null);
  const [shakingId, setShakingId] = useState(null);
  const [nowTick, setNowTick] = useState(0);
  const deepLinkRef = useRef(null);

  // Live 1s countdown ticker when viewing Monitoring tab
  useEffect(() => {
    if (subTab !== "monitoring" || monitoring.length === 0) return;
    const id = setInterval(() => setNowTick((t) => t + 1), 1000);
    return () => clearInterval(id);
  }, [subTab, monitoring.length]);

  // Scroll deep-linked task into view
  useEffect(() => {
    if (deepLinkTaskId && subTab === "available" && deepLinkRef.current) {
      deepLinkRef.current.scrollIntoView({ behavior: "smooth", block: "center" });
    }
  }, [deepLinkTaskId, subTab, available.length]);

  const fireRewardConfetti = () => {
    if (!animationsEnabled) return;
    try {
      confetti({
        particleCount: 55,
        spread: 68,
        origin: { y: 0.65 },
        colors: ["#34D399", "#26A17B", "#F3BA2F", "#A7F3D0"],
        disableForReducedMotion: true,
      });
    } catch (_) {
      // Ignore canvas errors in headless environments
    }
  };

  const handleJoinChannel = (task) => {
    haptic("light");
    setReadyIds((prev) => new Set(prev).add(task.id));
    openTelegramLink(task.invite_link);
  };

  const triggerShake = (taskId) => {
    setShakingId(taskId);
    setTimeout(() => {
      setShakingId((curr) => (curr === taskId ? null : curr));
    }, 520);
  };

  const handleVerifyClaim = async (task) => {
    if (verifyingId !== null) return;
    setVerifyingId(task.id);
    haptic("medium");

    try {
      const res = await api.verifyTask(task.id);
      if (res?.ok && res?.joined) {
        haptic("success");
        fireRewardConfetti();
        if (deepLinkTaskId === task.id) {
          onClearDeepLink?.();
        }
        onTaskClaimed?.(res, task);
        onToast?.({
          type: "success",
          title: `+$${formatUsdt(res.reward, 4)} USDT Credited!`,
          message: `Stay in ${task.title} for ${task.stay_hours}h to keep your reward safe.`,
        });
      }
    } catch (err) {
      haptic("error");
      triggerShake(task.id);

      if (err?.data?.force_join_required && err?.data?.missing) {
        onForceJoinRequired?.(err.data.missing);
      }

      onToast?.({
        type: "error",
        title: "Verification Failed",
        message: err?.message || "Please join the channel first!",
      });
    } finally {
      setVerifyingId(null);
    }
  };

  const segments = [
    { id: "available", label: "Available", count: available.length },
    { id: "monitoring", label: "Monitoring", count: monitoring.length },
    { id: "history", label: "History", count: history.length },
  ];

  return (
    <div className="space-y-4">
      {/* Segmented Control */}
      <div className="grid grid-cols-3 gap-1 p-1 rounded-2xl bg-[#111C21]/90 border border-emerald-400/15">
        {segments.map((seg) => {
          const active = subTab === seg.id;
          return (
            <button
              key={seg.id}
              type="button"
              onClick={() => {
                if (!active) {
                  haptic("selection");
                  onSubTabChange?.(seg.id);
                }
              }}
              className={`relative py-2 px-2 rounded-xl text-xs font-bold transition-colors ${
                active ? "text-[#05110E]" : "text-slate-400 hover:text-slate-200"
              }`}
            >
              {active && (
                <motion.div
                  layoutId="tasksSegmentPill"
                  transition={{ type: "spring", stiffness: 430, damping: 32 }}
                  className="absolute inset-0 rounded-xl bg-gradient-to-r from-[#26A17B] to-[#34D399]"
                />
              )}
              <span className="relative z-10 inline-flex items-center gap-1">
                <span>{seg.label}</span>
                {seg.id === "monitoring" && seg.count > 0 && (
                  <span
                    className={`px-1.5 py-0.2 rounded-full text-[10px] font-mono ${
                      active
                        ? "bg-[#0B1215]/90 text-mint"
                        : "bg-emeraldBrand/20 text-mint"
                    }`}
                  >
                    {seg.count}
                  </span>
                )}
              </span>
            </button>
          );
        })}
      </div>

      {/* Tab Content */}
      {loading && available.length === 0 && monitoring.length === 0 ? (
        <TasksSkeleton />
      ) : (
        <AnimatePresence mode="wait">
          {subTab === "available" && (
            <motion.div
              key="available"
              initial={animationsEnabled ? { opacity: 0, y: 8 } : false}
              animate={{ opacity: 1, y: 0 }}
              exit={animationsEnabled ? { opacity: 0, y: -6 } : undefined}
              transition={{ duration: 0.18 }}
              className="space-y-3"
            >
              {available.length === 0 ? (
                <div className="tm-card p-7 text-center">
                  <div className="mx-auto mb-3 w-12 h-12 rounded-2xl bg-emeraldBrand/15 border border-emerald-400/20 flex items-center justify-center">
                    <Sparkles className="w-6 h-6 text-mint" />
                  </div>
                  <h3 className="text-sm font-bold text-white">
                    All Caught Up!
                  </h3>
                  <p className="mt-1 text-xs text-slate-400 leading-relaxed">
                    You have completed all currently available tasks. New USDT
                    campaigns drop live automatically!
                  </p>
                </div>
              ) : (
                available.map((task) => {
                  const isDeepLinked = deepLinkTaskId === task.id;
                  const isReady = readyIds.has(task.id);
                  const isVerifying = verifyingId === task.id;
                  const isShaking = shakingId === task.id;
                  const hasCap = Number(task.max_users) > 0;
                  const slotsPct = hasCap
                    ? Math.min(
                        100,
                        Math.round(
                          (Number(task.current_users) / Number(task.max_users)) *
                            100
                        )
                      )
                    : 100;

                  return (
                    <motion.div
                      key={task.id}
                      ref={isDeepLinked ? deepLinkRef : undefined}
                      layout
                      animate={
                        isShaking
                          ? { x: [0, -8, 8, -6, 6, -3, 3, 0] }
                          : { x: 0 }
                      }
                      transition={{ duration: 0.42 }}
                      className={`tm-card p-4 transition-all ${
                        isDeepLinked
                          ? "border-gold/60 ring-2 ring-gold/30 shadow-gold-glow"
                          : isReady
                          ? "border-mint/40"
                          : ""
                      }`}
                    >
                      {isDeepLinked && (
                        <div className="mb-2.5 inline-flex items-center gap-1 px-2.5 py-0.5 rounded-full bg-gold/15 border border-gold/35 text-[10px] font-bold uppercase tracking-wider text-gold">
                          <Sparkles className="w-3 h-3" />
                          <span>Featured Deep-Link Task</span>
                        </div>
                      )}

                      <div className="flex items-start justify-between gap-3">
                        <div className="flex items-center gap-3 min-w-0">
                          <div className="w-11 h-11 rounded-2xl bg-gradient-to-br from-emeraldBrand/25 to-emeraldBrand/5 border border-emerald-400/25 flex items-center justify-center shrink-0">
                            <Radio className="w-5 h-5 text-mint" />
                          </div>
                          <div className="min-w-0">
                            <h3 className="text-sm font-bold text-white truncate">
                              {task.title}
                            </h3>
                            <div className="mt-1 flex flex-wrap items-center gap-1.5">
                              <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-md bg-gold/15 border border-gold/30 text-[11px] font-semibold text-gold">
                                <Clock className="w-3 h-3" />
                                <span>Stay {task.stay_hours}h</span>
                              </span>
                              {isReady && (
                                <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-md bg-emeraldBrand/20 border border-mint/35 text-[10px] font-bold text-mint">
                                  <CheckCircle2 className="w-3 h-3" />
                                  <span>Ready to Verify</span>
                                </span>
                              )}
                            </div>
                          </div>
                        </div>

                        <div className="shrink-0 px-2.5 py-1.5 rounded-xl bg-emeraldBrand/20 border border-mint/35 text-right">
                          <p className="font-mono text-xs font-extrabold text-mint leading-none">
                            +${formatUsdt(task.reward, 4)}
                          </p>
                          <p className="text-[9px] font-bold text-emerald-200/75 uppercase mt-0.5">
                            USDT
                          </p>
                        </div>
                      </div>

                      {/* Slots Progress */}
                      <div className="mt-3.5">
                        <div className="flex items-center justify-between text-[11px] text-slate-400 mb-1">
                          <span className="inline-flex items-center gap-1">
                            <Users className="w-3 h-3 text-slate-400" />
                            <span>Campaign Slots</span>
                          </span>
                          <span className="font-mono font-semibold text-slate-200">
                            {hasCap
                              ? `${task.current_users} / ${task.max_users}`
                              : "Unlimited"}
                          </span>
                        </div>
                        <div className="w-full h-1.5 rounded-full bg-white/10 overflow-hidden">
                          <div
                            className={`h-full rounded-full ${
                              hasCap
                                ? "bg-gradient-to-r from-emeraldBrand to-gold"
                                : "bg-gradient-to-r from-emeraldBrand/70 to-mint/80"
                            }`}
                            style={{ width: `${slotsPct}%` }}
                          />
                        </div>
                      </div>

                      {/* Action Buttons */}
                      <div className="mt-4 grid grid-cols-2 gap-2.5">
                        <button
                          type="button"
                          onClick={() => handleJoinChannel(task)}
                          className="py-2.5 px-3 rounded-xl bg-[#0B1215]/90 border border-emerald-400/25 hover:border-emerald-400/45 text-xs font-bold text-slate-100 flex items-center justify-center gap-1.5 active:scale-95 transition-all"
                        >
                          <span>Join Channel</span>
                          <ExternalLink className="w-3.5 h-3.5 text-mint" />
                        </button>

                        <button
                          type="button"
                          disabled={isVerifying}
                          onClick={() => handleVerifyClaim(task)}
                          className="tm-btn-emerald py-2.5 px-3 text-xs flex items-center justify-center gap-1.5 disabled:opacity-65"
                        >
                          {isVerifying ? (
                            <>
                              <Loader2 className="w-3.5 h-3.5 animate-spin" />
                              <span>Checking...</span>
                            </>
                          ) : (
                            <>
                              <CheckCircle2 className="w-3.5 h-3.5" />
                              <span>Verify &amp; Claim</span>
                            </>
                          )}
                        </button>
                      </div>
                    </motion.div>
                  );
                })
              )}
            </motion.div>
          )}

          {subTab === "monitoring" && (
            <motion.div
              key="monitoring"
              initial={animationsEnabled ? { opacity: 0, y: 8 } : false}
              animate={{ opacity: 1, y: 0 }}
              exit={animationsEnabled ? { opacity: 0, y: -6 } : undefined}
              transition={{ duration: 0.18 }}
              className="space-y-3"
              data-tick={nowTick}
            >
              {monitoring.length === 0 ? (
                <div className="tm-card p-7 text-center">
                  <div className="mx-auto mb-3 w-12 h-12 rounded-2xl bg-emeraldBrand/15 border border-emerald-400/20 flex items-center justify-center">
                    <ShieldCheck className="w-6 h-6 text-mint" />
                  </div>
                  <h3 className="text-sm font-bold text-white">
                    No Active Monitors
                  </h3>
                  <p className="mt-1 text-xs text-slate-400 leading-relaxed">
                    All your completed task rewards are completely safe!
                  </p>
                </div>
              ) : (
                monitoring.map((item) => {
                  const cd = getCountdownState(
                    item.expires_at,
                    item.stay_hours,
                    serverOffsetMs
                  );
                  return (
                    <div key={item.user_task_id} className="tm-card p-4 space-y-3">
                      <div className="flex items-start justify-between gap-2">
                        <div className="min-w-0">
                          <div className="inline-flex items-center gap-1.5 text-[10px] font-bold uppercase tracking-wider text-mint mb-1">
                            <span className="relative flex h-2 w-2">
                              <span className="animate-ping absolute inline-flex h-full w-full rounded-full bg-mint opacity-75" />
                              <span className="relative inline-flex rounded-full h-2 w-2 bg-mint" />
                            </span>
                            <span>24/7 Protected</span>
                          </div>
                          <h3 className="text-sm font-bold text-white truncate">
                            {item.title}
                          </h3>
                        </div>

                        <div className="text-right shrink-0">
                          <span className="font-mono text-sm font-extrabold text-mint">
                            {cd.formatted}
                          </span>
                          <p className="font-mono text-[11px] font-semibold text-emerald-300/80">
                            +${formatUsdt(item.reward_paid, 4)}
                          </p>
                        </div>
                      </div>

                      <div>
                        <div className="w-full h-2 rounded-full bg-white/10 overflow-hidden">
                          <div
                            className="h-full rounded-full bg-gradient-to-r from-emeraldBrand to-mint transition-all duration-500"
                            style={{ width: `${cd.progressPct}%` }}
                          />
                        </div>
                        <div className="mt-1 flex items-center justify-between text-[10px] text-slate-400">
                          <span>Elapsed: {Math.round(cd.progressPct)}%</span>
                          <span>Required: {item.stay_hours}h</span>
                        </div>
                      </div>

                      <div className="flex items-start gap-2 p-2.5 rounded-xl bg-[#F3BA2F]/10 border border-[#F3BA2F]/25 text-[11px] text-amber-100/90 leading-snug">
                        <AlertTriangle className="w-3.5 h-3.5 text-gold shrink-0 mt-0.5" />
                        <span>
                          Do not leave this channel before the timer reaches{" "}
                          <strong className="font-mono text-gold">00:00:00</strong>{" "}
                          or your reward will be deducted with a warning.
                        </span>
                      </div>
                    </div>
                  );
                })
              )}
            </motion.div>
          )}

          {subTab === "history" && (
            <motion.div
              key="history"
              initial={animationsEnabled ? { opacity: 0, y: 8 } : false}
              animate={{ opacity: 1, y: 0 }}
              exit={animationsEnabled ? { opacity: 0, y: -6 } : undefined}
              transition={{ duration: 0.18 }}
              className="space-y-2.5"
            >
              {history.length === 0 ? (
                <div className="tm-card p-7 text-center">
                  <div className="mx-auto mb-3 w-12 h-12 rounded-2xl bg-white/5 border border-white/10 flex items-center justify-center">
                    <History className="w-6 h-6 text-slate-400" />
                  </div>
                  <h3 className="text-sm font-bold text-white">No History Yet</h3>
                  <p className="mt-1 text-xs text-slate-400">
                    Finished and penalized tasks will appear here.
                  </p>
                </div>
              ) : (
                history.map((item) => {
                  const isPenalized = item.status === "penalized";
                  return (
                    <div
                      key={item.user_task_id}
                      className={`tm-card p-3.5 flex items-center justify-between gap-3 ${
                        isPenalized ? "border-red-500/30" : "border-emerald-400/20"
                      }`}
                    >
                      <div className="flex items-center gap-3 min-w-0">
                        <div
                          className={`w-9 h-9 rounded-xl flex items-center justify-center shrink-0 ${
                            isPenalized
                              ? "bg-red-500/15 border border-red-500/30"
                              : "bg-emeraldBrand/15 border border-emerald-400/25"
                          }`}
                        >
                          {isPenalized ? (
                            <XCircle className="w-4 h-4 text-red-400" />
                          ) : (
                            <CheckCircle2 className="w-4 h-4 text-mint" />
                          )}
                        </div>
                        <div className="min-w-0">
                          <p className="text-xs font-bold text-white truncate">
                            {item.title}
                          </p>
                          <div className="mt-1 flex items-center gap-2">
                            <span
                              className={`px-2 py-0.5 rounded-md text-[10px] font-bold ${
                                isPenalized
                                  ? "bg-red-500/15 text-red-300 border border-red-500/30"
                                  : "bg-emeraldBrand/20 text-mint border border-mint/30"
                              }`}
                            >
                              {isPenalized
                                ? "Left Early — Penalized"
                                : "Completed & Safe"}
                            </span>
                            {item.joined_at && (
                              <span className="text-[10px] text-slate-500">
                                {formatShortDate(item.joined_at)}
                              </span>
                            )}
                          </div>
                        </div>
                      </div>

                      <span
                        className={`font-mono text-xs font-extrabold shrink-0 ${
                          isPenalized ? "text-red-400" : "text-mint"
                        }`}
                      >
                        {isPenalized ? "-" : "+"}$
                        {formatUsdt(item.reward_paid, 4)}
                      </span>
                    </div>
                  );
                })
              )}
            </motion.div>
          )}
        </AnimatePresence>
      )}
    </div>
  );
}
