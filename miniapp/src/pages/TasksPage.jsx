import { useEffect, useMemo, useRef, useState } from "react";
import confetti from "canvas-confetti";
import { AnimatePresence, motion } from "framer-motion";
import {
  AlertTriangle,
  CheckCircle2,
  Clock,
  ExternalLink,
  Film,
  Heart,
  History,
  Loader2,
  Lock,
  Radio,
  RefreshCw,
  ShieldCheck,
  Sparkles,
  Users,
  XCircle,
} from "lucide-react";
import { api } from "../lib/api";
import { haptic, openExternalLink, openTelegramLink } from "../lib/tg";
import { formatShortDate, formatUsdt, getCountdownState } from "../lib/time";
import { TelegramLogo, TikTokLogo } from "../components/BrandIcons";
import { AdsgramTaskCard } from "../components/AdsgramTaskCard";
import { TaskDetailModal } from "../components/TaskDetailModal";
import { Icon3D } from "../components/Icon3D";
import { XBrandIcon } from "../components/XConnectModal";

const X_ACTION_TAGS = {
  x_follow: "Follow",
  x_retweet: "Retweet",
  x_reply: "Reply",
  x_quote: "Quote",
};

const TT_ACTION_TAGS = {
  tt_follow: "Follow",
  tt_comment: "Comment",
  tt_like: "Like",
};

function TasksSkeleton() {
  return (
    <div className="space-y-3">
      {[1, 2, 3].map((n) => (
        <div key={n} className="tm-glass-card p-4 space-y-3">
          <div className="flex items-center gap-3">
            <div className="w-10 h-10 rounded-xl tm-skeleton" />
            <div className="flex-1 space-y-2">
              <div className="h-4 w-3/5 rounded tm-skeleton" />
              <div className="h-3 w-2/5 rounded tm-skeleton" />
            </div>
          </div>
          <div className="grid grid-cols-2 gap-2">
            <div className="h-10 rounded-full tm-skeleton" />
            <div className="h-10 rounded-full tm-skeleton" />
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
  initialPlatformFilter = "all",
  available = [],
  monitoring = [],
  history = [],
  xAccount = null,
  tiktokAccount = null,
  instagramAccount = null,
  adsStatus = null,
  serverOffsetMs = 0,
  deepLinkTaskId = null,
  onClearDeepLink,
  onTaskClaimed,
  onForceJoinRequired,
  onOpenXConnect,
  onXAccountUpdated,
  onOpenTikTokConnect,
  onTikTokAccountUpdated,
  onAdsFallbackRefresh,
  maybeShowInterstitialAfterTask,
  onToast,
  animationsEnabled = true,
}) {
  const [platformFilter, setPlatformFilter] = useState(initialPlatformFilter || "all"); // all | telegram | twitter | tiktok | instagram | sponsored
  const [selectedTask, setSelectedTask] = useState(null);

  useEffect(() => {
    if (
      initialPlatformFilter &&
      ["all", "telegram", "twitter", "tiktok", "sponsored"].includes(initialPlatformFilter)
    ) {
      setPlatformFilter(initialPlatformFilter);
    }
  }, [initialPlatformFilter]);
  const [readyIds, setReadyIds] = useState(() => new Set());
  const [verifyingId, setVerifyingId] = useState(null);
  const [shakingId, setShakingId] = useState(null);
  const [syncingX, setSyncingX] = useState(false);
  const [syncingTikTok, setSyncingTikTok] = useState(false);
  const [cooldowns, setCooldowns] = useState({}); // { [taskId]: expiryTimestampMs }
  const [nowTick, setNowTick] = useState(0);
  const deepLinkRef = useRef(null);

  const hasActiveCooldowns = Object.keys(cooldowns).length > 0;

  // Live 1s ticker when viewing Monitoring tab or when any cooldown is active
  useEffect(() => {
    const needMonitoringTick = subTab === "monitoring" && monitoring.length > 0;
    if (!needMonitoringTick && !hasActiveCooldowns) return undefined;

    const id = setInterval(() => {
      setNowTick((t) => t + 1);
      if (hasActiveCooldowns) {
        const now = Date.now();
        setCooldowns((prev) => {
          let changed = false;
          const next = {};
          for (const [k, exp] of Object.entries(prev)) {
            if (exp > now) {
              next[k] = exp;
            } else {
              changed = true;
            }
          }
          return changed ? next : prev;
        });
      }
    }, 1000);
    return () => clearInterval(id);
  }, [subTab, monitoring.length, hasActiveCooldowns]);

  // Scroll deep-linked task into view
  useEffect(() => {
    if (deepLinkTaskId && subTab === "available" && deepLinkRef.current) {
      deepLinkRef.current.scrollIntoView({ behavior: "smooth", block: "center" });
    }
  }, [deepLinkTaskId, subTab, available.length]);

  const filterByPlatform = (list) => {
    if (platformFilter === "all") return list;
    return list.filter(
      (item) => (item.platform || "telegram").toLowerCase() === platformFilter
    );
  };

  const filteredAvailable = useMemo(
    () => filterByPlatform(available),
    [available, platformFilter]
  );
  const filteredMonitoring = useMemo(
    () => filterByPlatform(monitoring),
    [monitoring, platformFilter]
  );
  const filteredHistory = useMemo(
    () => filterByPlatform(history),
    [history, platformFilter]
  );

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
      // Ignore canvas errors
    }
  };

  const handleOpenTaskLink = (task) => {
    haptic("light");
    setReadyIds((prev) => new Set(prev).add(task.id));
    const plat = (task.platform || "telegram").toLowerCase();
    if (plat === "twitter" || plat === "tiktok") {
      openExternalLink(task.invite_link);
    } else {
      openTelegramLink(task.invite_link);
    }
  };

  const triggerShake = (taskId) => {
    setShakingId(taskId);
    setTimeout(() => {
      setShakingId((curr) => (curr === taskId ? null : curr));
    }, 520);
  };

  const handleQuickSyncX = async () => {
    if (syncingX) return;
    setSyncingX(true);
    haptic("medium");
    try {
      const res = await api.syncXAccount();
      if (res?.ok && res?.x_account) {
        haptic("success");
        onXAccountUpdated?.(res.x_account);
        onToast?.({
          type: "success",
          title: "X Profile Synced!",
          message: "Task eligibility has been refreshed.",
        });
      }
    } catch (err) {
      haptic("error");
      onToast?.({
        type: "error",
        title: "Sync Failed",
        message: err?.message || "Could not sync X profile.",
      });
    } finally {
      setSyncingX(false);
    }
  };

  const handleQuickSyncTikTok = async () => {
    if (syncingTikTok) return;
    setSyncingTikTok(true);
    haptic("medium");
    try {
      const res = await api.syncTikTokAccount();
      if (res?.ok && res?.tiktok_account) {
        haptic("success");
        onTikTokAccountUpdated?.(res.tiktok_account);
        onToast?.({
          type: "success",
          title: "TikTok Profile Synced!",
          message: "Task eligibility has been refreshed.",
        });
      }
    } catch (err) {
      haptic("error");
      onToast?.({
        type: "error",
        title: "Sync Failed",
        message: err?.message || "Could not sync TikTok profile.",
      });
    } finally {
      setSyncingTikTok(false);
    }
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
        const stayHours = Number(task.stay_hours || 0);
        onToast?.({
          type: "success",
          title: `+$${formatUsdt(res.reward, 4)} USDT Credited!`,
          message:
            stayHours <= 0
              ? `Instant Safe! Your reward for ${task.title} is locked.`
              : `Hold ${task.title} for ${stayHours}h to keep your reward safe.`,
        });
        setTimeout(() => {
          maybeShowInterstitialAfterTask?.();
        }, 1200);
      }
    } catch (err) {
      haptic("error");
      triggerShake(task.id);

      if (err?.status === 429 && err?.data?.cooldown_seconds) {
        const secs = Number(err.data.cooldown_seconds);
        if (secs > 0) {
          setCooldowns((prev) => ({
            ...prev,
            [task.id]: Date.now() + secs * 1000,
          }));
        }
      }

      if (err?.data?.force_join_required && err?.data?.missing) {
        onForceJoinRequired?.(err.data.missing);
      }

      const rawMsg = err?.message || "Could not verify task yet. Please try again.";
      const isPrivateLikesErr =
        (task.task_type || "").toLowerCase() === "tt_like" &&
        rawMsg.toLowerCase().includes("private");

      onToast?.({
        type: isPrivateLikesErr ? "warning" : "error",
        title: isPrivateLikesErr ? "Liked Videos Privacy Hint" : "Verification Failed",
        message: rawMsg,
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

  const hasSponsoredTasks = Boolean(
    adsStatus?.enabled &&
      adsStatus?.task?.enabled &&
      String(adsStatus?.task?.block_id || "").trim() &&
      Number(adsStatus?.task?.remaining_today || 0) > 0
  );

  const platformPills = [
    { id: "all", label: "All" },
    { id: "telegram", label: "Telegram" },
    { id: "twitter", label: "X" },
    { id: "tiktok", label: "TikTok" },
    ...(hasSponsoredTasks ? [{ id: "sponsored", label: "Sponsored" }] : []),
  ];

  const canSyncXNow = Boolean(
    xAccount &&
      (xAccount.can_sync_now ||
        (xAccount.next_sync_at && Date.parse(xAccount.next_sync_at) <= Date.now()))
  );

  const canSyncTikTokNow = Boolean(
    tiktokAccount &&
      (tiktokAccount.can_sync_now ||
        (tiktokAccount.next_sync_at &&
          Date.parse(tiktokAccount.next_sync_at) <= Date.now()))
  );

  const totalAvailableUsdt = useMemo(
    () => available.reduce((sum, t) => sum + Number(t.reward || 0), 0),
    [available]
  );

  return (
    <div className="space-y-3.5" data-tick={nowTick}>
      {/* Compact 3D Tasks Hero Header Strip */}
      <section className="tm-hero-gradient px-4 py-3.5">
        <div className="pointer-events-none absolute -top-10 -right-8 w-28 h-28 rounded-full bg-mint/20 blur-2xl" />
        <div className="relative z-10 flex items-center justify-between gap-3">
          <div className="flex items-center gap-3 min-w-0">
            <div className="relative shrink-0">
              <div className="pointer-events-none absolute inset-1 rounded-full bg-mint/25 blur-md" />
              <Icon3D
                name="tasks-clipboard"
                alt="Available Tasks"
                float
                glow="gold"
                className="relative z-10 w-14 h-14"
              />
            </div>
            <div className="min-w-0 flex-1">
              <p className="text-[10px] font-bold uppercase tracking-wider text-emerald-200/80">
                Earn Center
              </p>
              <h2 className="text-base font-extrabold text-white leading-tight">
                {available.length} Live {available.length === 1 ? "Task" : "Tasks"}
              </h2>
              <p className="text-[11px] text-emerald-100/80 leading-snug mt-0.5">
                Instant verification &amp; automatic USDT credit
              </p>
            </div>
          </div>

          <div className="shrink-0 px-3 py-1.5 rounded-2xl bg-[#0B1215]/75 border border-mint/35 text-right shadow-[inset_0_1px_0_rgba(255,255,255,0.12)]">
            <p className="text-[9px] font-bold uppercase tracking-wider text-slate-400">
              Pool
            </p>
            <p className="font-mono text-xs font-extrabold text-mint tabular-nums">
              +${formatUsdt(totalAvailableUsdt, 4)}
            </p>
          </div>
        </div>
      </section>

      {/* Primary Segmented Control */}
      <div className="tm-segmented-bar grid grid-cols-3 gap-1 p-1">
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
                  className="absolute inset-0 rounded-xl tm-segmented-active"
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

      {/* Platform Filter Pills */}
      <div className="flex items-center gap-1.5 overflow-x-auto no-scrollbar pb-0.5">
        {platformPills.map((pill) => {
          const active = platformFilter === pill.id;
          return (
            <button
              key={pill.id}
              type="button"
              onClick={() => {
                if (!active) {
                  haptic("selection");
                  setPlatformFilter(pill.id);
                }
              }}
              className={`relative shrink-0 px-3 py-1.5 rounded-full text-[11px] font-bold border transition-all flex items-center gap-1.5 whitespace-nowrap ${
                active
                  ? "text-mint border-mint/50 bg-emeraldBrand/20 shadow-[0_0_14px_rgba(52,211,153,0.2)]"
                  : "text-slate-400 border-white/10 bg-[#111C21]/75 hover:text-slate-200"
              }`}
            >
              {pill.id === "telegram" && <Icon3D name="telegram-3d" glow="none" className="w-5 h-5" />}
              {pill.id === "twitter" && <Icon3D name="x-3d" glow="none" className="w-5 h-5" />}
              {pill.id === "tiktok" && <Icon3D name="tiktok-3d" glow="none" className="w-5 h-5" />}
              {pill.id === "sponsored" && <Icon3D name="megaphone" glow="none" className="w-5 h-5" />}
              <span>{pill.label}</span>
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
              key={`available-${platformFilter}`}
              initial={animationsEnabled ? { opacity: 0, y: 8 } : false}
              animate={{ opacity: 1, y: 0 }}
              exit={animationsEnabled ? { opacity: 0, y: -6 } : undefined}
              transition={{ duration: 0.18 }}
              className="space-y-3"
            >
              {(platformFilter === "all" || platformFilter === "sponsored") && (
                <AdsgramTaskCard
                  adsStatus={adsStatus}
                  onFallbackRefresh={onAdsFallbackRefresh}
                  onToast={onToast}
                />
              )}

              {platformFilter === "sponsored" ? null : filteredAvailable.length === 0 ? (
                <div className="tm-glass-card p-7 text-center">
                  <div className="mx-auto mb-3 w-12 h-12 rounded-2xl bg-emeraldBrand/15 border border-emerald-400/25 flex items-center justify-center">
                    <Sparkles className="w-6 h-6 text-mint" />
                  </div>
                  <h3 className="text-sm font-bold text-white">
                    All Caught Up!
                  </h3>
                  <p className="mt-1 text-xs text-slate-400 leading-relaxed">
                    No available{" "}
                    {platformFilter === "twitter"
                      ? "X (Twitter)"
                      : platformFilter === "tiktok"
                      ? "TikTok"
                      : platformFilter === "telegram"
                      ? "Telegram"
                      : ""}{" "}
                    tasks right now. New USDT campaigns drop live automatically!
                  </p>
                </div>
              ) : (
                filteredAvailable.map((task) => {
                  const platform = (task.platform || "telegram").toLowerCase();
                  const isX = platform === "twitter";
                  const isTikTok = platform === "tiktok";
                  const isDeepLinked = deepLinkTaskId === task.id;
                  const isReady = readyIds.has(task.id);
                  const isVerifying = verifyingId === task.id;
                  const isShaking = shakingId === task.id;
                  const hasCap = Number(task.max_users) > 0;
                  const stayHours = Number(task.stay_hours || 0);
                  const slotsPct = hasCap
                    ? Math.min(
                        100,
                        Math.round(
                          (Number(task.current_users) / Number(task.max_users)) *
                            100
                        )
                      )
                    : 100;

                  const minFollowers = Number(task.min_followers || 0);
                  const minAgeDays = Number(task.min_account_age_days || 0);
                  const minLikes = Number(task.min_likes || 0);
                  const minVideos = Number(task.min_videos || 0);

                  const userXFollowers = Number(xAccount?.followers_count || 0);
                  const userXAgeDays = Number(xAccount?.account_age_days || 0);
                  const meetsXFollowers =
                    !isX || minFollowers <= 0 || (xAccount && userXFollowers >= minFollowers);
                  const meetsXAge =
                    !isX || minAgeDays <= 0 || (xAccount && userXAgeDays >= minAgeDays);

                  const userTtFollowers = Number(tiktokAccount?.followers_count || 0);
                  const userTtLikes = Number(tiktokAccount?.likes_count || 0);
                  const userTtVideos = Number(tiktokAccount?.video_count || 0);
                  const meetsTtFollowers =
                    !isTikTok ||
                    minFollowers <= 0 ||
                    (tiktokAccount && userTtFollowers >= minFollowers);
                  const meetsTtLikes =
                    !isTikTok ||
                    minLikes <= 0 ||
                    (tiktokAccount && userTtLikes >= minLikes);
                  const meetsTtVideos =
                    !isTikTok ||
                    minVideos <= 0 ||
                    (tiktokAccount && userTtVideos >= minVideos);

                  const eligibility = task.eligibility || { eligible: true, reasons: [] };
                  const isEligible = isX
                    ? Boolean(xAccount) &&
                      Boolean(eligibility.eligible) &&
                      meetsXFollowers &&
                      meetsXAge
                    : isTikTok
                    ? Boolean(tiktokAccount) &&
                      Boolean(eligibility.eligible) &&
                      meetsTtFollowers &&
                      meetsTtLikes &&
                      meetsTtVideos
                    : true;

                  const cdExp = cooldowns[task.id] || 0;
                  const cdSec = cdExp > Date.now() ? Math.ceil((cdExp - Date.now()) / 1000) : 0;

                  const actionTag = isX
                    ? X_ACTION_TAGS[task.task_type] || "Action"
                    : isTikTok
                    ? TT_ACTION_TAGS[task.task_type] || "Action"
                    : "";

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
                      className={`tm-glass-card p-4 transition-all ${
                        isDeepLinked
                          ? "border-gold/60 ring-2 ring-gold/30 shadow-gold-glow"
                          : isReady
                          ? "border-mint/45 shadow-[0_0_22px_rgba(52,211,153,0.16)]"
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
                          {isTikTok ? (
                            <Icon3D name="tiktok-3d" alt="TikTok" className="w-11 h-11" />
                          ) : isX ? (
                            <Icon3D name="x-3d" alt="X" className="w-11 h-11" />
                          ) : (
                            <Icon3D name="telegram-3d" alt="Telegram" className="w-11 h-11" />
                          )}

                          <div className="min-w-0">
                            <h3 className="text-sm font-bold text-white truncate">
                              {task.title}
                            </h3>
                            <div className="mt-1 flex flex-wrap items-center gap-1.5">
                              {(isX || isTikTok) && (
                                <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-md bg-white/10 border border-white/15 text-[10px] font-bold text-slate-100">
                                  {actionTag}
                                </span>
                              )}

                              {stayHours > 0 ? (
                                <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-md bg-gold/15 border border-gold/30 text-[10px] font-semibold text-gold">
                                  <Clock className="w-3 h-3" />
                                  <span>Stay {stayHours}h</span>
                                </span>
                              ) : (
                                <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-md bg-emeraldBrand/20 border border-mint/35 text-[10px] font-bold text-mint">
                                  <ShieldCheck className="w-3 h-3" />
                                  <span>Instant Safe</span>
                                </span>
                              )}

                              {isReady && isEligible && (
                                <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-md bg-emeraldBrand/20 border border-mint/35 text-[10px] font-bold text-mint">
                                  <CheckCircle2 className="w-3 h-3" />
                                  <span>Ready</span>
                                </span>
                              )}
                            </div>
                          </div>
                        </div>

                        <div className="shrink-0 px-2.5 py-1.5 rounded-xl bg-emeraldBrand/20 border border-mint/45 shadow-[0_0_16px_rgba(52,211,153,0.22)] text-right">
                          <p className="font-mono text-xs font-extrabold text-mint leading-none">
                            +${formatUsdt(task.reward, 4)}
                          </p>
                          <p className="text-[9px] font-bold text-emerald-200/80 uppercase mt-0.5">
                            USDT
                          </p>
                        </div>
                      </div>

                      {/* X Requirement Pills */}
                      {isX && (minFollowers > 0 || minAgeDays > 0) && (
                        <div className="mt-2.5 flex flex-wrap gap-1.5">
                          {minFollowers > 0 && (
                            <span
                              className={`inline-flex items-center gap-1 px-2 py-0.5 rounded-md border text-[10px] font-bold ${
                                meetsXFollowers
                                  ? "bg-emeraldBrand/15 border-mint/30 text-mint"
                                  : "bg-red-500/10 border-red-500/30 text-red-300"
                              }`}
                            >
                              <Users className="w-3 h-3" />
                              <span>{minFollowers}+ Followers</span>
                            </span>
                          )}
                          {minAgeDays > 0 && (
                            <span
                              className={`inline-flex items-center gap-1 px-2 py-0.5 rounded-md border text-[10px] font-bold ${
                                meetsXAge
                                  ? "bg-emeraldBrand/15 border-mint/30 text-mint"
                                  : "bg-gold/10 border-gold/30 text-gold"
                              }`}
                            >
                              <Clock className="w-3 h-3" />
                              <span>{minAgeDays}+ Days Old</span>
                            </span>
                          )}
                        </div>
                      )}

                      {/* TikTok Requirement Pills */}
                      {isTikTok && (minFollowers > 0 || minLikes > 0 || minVideos > 0) && (
                        <div className="mt-2.5 flex flex-wrap gap-1.5">
                          {minFollowers > 0 && (
                            <span
                              className={`inline-flex items-center gap-1 px-2 py-0.5 rounded-md border text-[10px] font-bold ${
                                meetsTtFollowers
                                  ? "bg-emeraldBrand/15 border-mint/30 text-mint"
                                  : "bg-red-500/10 border-red-500/30 text-red-300"
                              }`}
                            >
                              <Users className="w-3 h-3" />
                              <span>{minFollowers}+ Followers</span>
                            </span>
                          )}
                          {minLikes > 0 && (
                            <span
                              className={`inline-flex items-center gap-1 px-2 py-0.5 rounded-md border text-[10px] font-bold ${
                                meetsTtLikes
                                  ? "bg-emeraldBrand/15 border-mint/30 text-mint"
                                  : "bg-gold/10 border-gold/30 text-gold"
                              }`}
                            >
                              <Heart className="w-3 h-3" />
                              <span>{minLikes}+ Likes</span>
                            </span>
                          )}
                          {minVideos > 0 && (
                            <span
                              className={`inline-flex items-center gap-1 px-2 py-0.5 rounded-md border text-[10px] font-bold ${
                                meetsTtVideos
                                  ? "bg-emeraldBrand/15 border-mint/30 text-mint"
                                  : "bg-gold/10 border-gold/30 text-gold"
                              }`}
                            >
                              <Film className="w-3 h-3" />
                              <span>{minVideos}+ Videos</span>
                            </span>
                          )}
                        </div>
                      )}

                      {/* Slots Progress */}
                      <div className="mt-3">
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

                      {/* Smart Eligibility Action Area */}
                      {isX && !xAccount ? (
                        <button
                          type="button"
                          onClick={() => {
                            haptic("medium");
                            onOpenXConnect?.();
                          }}
                          className="mt-4 w-full tm-btn-3d-gold py-3 px-4 text-xs flex items-center justify-center gap-2"
                        >
                          <XBrandIcon className="w-3.5 h-3.5" />
                          <span>Connect X Account to Unlock</span>
                        </button>
                      ) : isTikTok && !tiktokAccount ? (
                        <button
                          type="button"
                          onClick={() => {
                            haptic("medium");
                            onOpenTikTokConnect?.();
                          }}
                          className="mt-4 w-full tm-btn-3d-emerald py-3 px-4 text-xs flex items-center justify-center gap-2"
                        >
                          <TikTokLogo className="w-4 h-4" />
                          <span>Connect TikTok to Unlock</span>
                        </button>
                      ) : isX && !isEligible ? (
                        <div className="mt-4 space-y-2">
                          <div className="p-2.5 rounded-xl bg-red-500/10 border border-red-500/25 flex items-start gap-2 text-[11px] text-red-200">
                            <Lock className="w-3.5 h-3.5 text-red-400 shrink-0 mt-0.5" />
                            <span>
                              {eligibility.reasons?.[0] ||
                                (!meetsXFollowers
                                  ? `Requires ${minFollowers}+ Followers (You have ${userXFollowers})`
                                  : `Account must be ${minAgeDays}+ days old`)}
                            </span>
                          </div>
                          <div className="flex items-center gap-2">
                            <button
                              type="button"
                              disabled
                              className="flex-1 py-2.5 px-3 rounded-full bg-white/5 border border-white/10 text-xs font-bold text-slate-500 flex items-center justify-center gap-1.5 cursor-not-allowed"
                            >
                              <Lock className="w-3.5 h-3.5" />
                              <span>Locked</span>
                            </button>
                            {canSyncXNow && (
                              <button
                                type="button"
                                disabled={syncingX}
                                onClick={handleQuickSyncX}
                                className="px-3.5 py-2.5 rounded-full bg-emeraldBrand/15 border border-mint/35 text-xs font-bold text-mint flex items-center gap-1.5"
                              >
                                {syncingX ? (
                                  <Loader2 className="w-3.5 h-3.5 animate-spin" />
                                ) : (
                                  <RefreshCw className="w-3.5 h-3.5" />
                                )}
                                <span>Sync X</span>
                              </button>
                            )}
                          </div>
                        </div>
                      ) : isTikTok && !isEligible ? (
                        <div className="mt-4 space-y-2">
                          <div className="p-2.5 rounded-xl bg-red-500/10 border border-red-500/25 flex items-start gap-2 text-[11px] text-red-200">
                            <Lock className="w-3.5 h-3.5 text-red-400 shrink-0 mt-0.5" />
                            <span>
                              {eligibility.reasons?.[0] ||
                                (!meetsTtFollowers
                                  ? `Requires ${minFollowers}+ Followers (You have ${userTtFollowers})`
                                  : !meetsTtLikes
                                  ? `Requires ${minLikes}+ Likes (You have ${userTtLikes})`
                                  : `Requires ${minVideos}+ Videos (You have ${userTtVideos})`)}
                            </span>
                          </div>
                          <div className="flex items-center gap-2">
                            <button
                              type="button"
                              disabled
                              className="flex-1 py-2.5 px-3 rounded-full bg-white/5 border border-white/10 text-xs font-bold text-slate-500 flex items-center justify-center gap-1.5 cursor-not-allowed"
                            >
                              <Lock className="w-3.5 h-3.5" />
                              <span>Locked</span>
                            </button>
                            {canSyncTikTokNow && (
                              <button
                                type="button"
                                disabled={syncingTikTok}
                                onClick={handleQuickSyncTikTok}
                                className="px-3.5 py-2.5 rounded-full bg-emeraldBrand/15 border border-mint/35 text-xs font-bold text-mint flex items-center gap-1.5"
                              >
                                {syncingTikTok ? (
                                  <Loader2 className="w-3.5 h-3.5 animate-spin" />
                                ) : (
                                  <RefreshCw className="w-3.5 h-3.5" />
                                )}
                                <span>Sync TikTok</span>
                              </button>
                            )}
                          </div>
                        </div>
                      ) : (
                        <div className="mt-4 grid grid-cols-2 gap-2.5">
                          <button
                            type="button"
                            onClick={() => setSelectedTask(task)}
                            className="py-2.5 px-3 rounded-full bg-[#0B1215]/90 border border-emerald-400/25 hover:border-emerald-400/50 text-xs font-bold text-slate-100 flex items-center justify-center gap-1.5 active:scale-95 transition-all"
                          >
                            <span>View &amp; Start</span>
                            <ExternalLink className="w-3.5 h-3.5 text-mint" />
                          </button>

                          <button
                            type="button"
                            disabled={isVerifying || cdSec > 0}
                            onClick={() => handleVerifyClaim(task)}
                            className="tm-btn-3d-emerald py-2.5 px-3 text-xs flex items-center justify-center gap-1.5 disabled:opacity-60"
                          >
                            {isVerifying ? (
                              <>
                                <Loader2 className="w-3.5 h-3.5 animate-spin" />
                                <span>Checking...</span>
                              </>
                            ) : cdSec > 0 ? (
                              <>
                                <Clock className="w-3.5 h-3.5" />
                                <span className="font-mono">Wait {cdSec}s</span>
                              </>
                            ) : (
                              <>
                                <CheckCircle2 className="w-3.5 h-3.5" />
                                <span>Verify &amp; Claim</span>
                              </>
                            )}
                          </button>
                        </div>
                      )}
                    </motion.div>
                  );
                })
              )}
            </motion.div>
          )}

          {subTab === "monitoring" && (
            <motion.div
              key={`monitoring-${platformFilter}`}
              initial={animationsEnabled ? { opacity: 0, y: 8 } : false}
              animate={{ opacity: 1, y: 0 }}
              exit={animationsEnabled ? { opacity: 0, y: -6 } : undefined}
              transition={{ duration: 0.18 }}
              className="space-y-3"
            >
              {filteredMonitoring.length === 0 ? (
                <div className="tm-glass-card p-7 text-center">
                  <div className="mx-auto mb-3 w-12 h-12 rounded-2xl bg-emeraldBrand/15 border border-emerald-400/25 flex items-center justify-center">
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
                filteredMonitoring.map((item) => {
                  const plat = (item.platform || "telegram").toLowerCase();
                  const isX = plat === "twitter";
                  const isTikTok = plat === "tiktok";
                  const cd = getCountdownState(
                    item.expires_at,
                    item.stay_hours,
                    serverOffsetMs
                  );
                  return (
                    <div key={item.user_task_id} className="tm-glass-card p-4 space-y-3">
                      <div className="flex items-start justify-between gap-2">
                        <div className="flex items-center gap-3 min-w-0">
                          {isTikTok ? (
                            <div className="w-10 h-10 rounded-xl bg-[#0B1215] border border-white/15 flex items-center justify-center shrink-0">
                              <TikTokLogo className="w-8 h-8" />
                            </div>
                          ) : isX ? (
                            <div className="w-10 h-10 rounded-xl bg-[#0B1215] border border-white/15 flex items-center justify-center text-white shrink-0">
                              <XBrandIcon className="w-4 h-4" />
                            </div>
                          ) : (
                            <div className="w-10 h-10 rounded-xl bg-[#0B1215]/70 border border-sky-400/25 flex items-center justify-center shrink-0">
                              <TelegramLogo className="w-9 h-9" />
                            </div>
                          )}
                          <div className="min-w-0">
                            <div className="inline-flex items-center gap-1.5 text-[10px] font-bold uppercase tracking-wider text-mint mb-0.5">
                              <span className="relative flex h-2 w-2">
                                <span className="animate-ping absolute inline-flex h-full w-full rounded-full bg-mint opacity-75" />
                                <span className="relative inline-flex rounded-full h-2 w-2 bg-mint" />
                              </span>
                              <span>
                                {isTikTok
                                  ? "TikTok Hold Active"
                                  : isX
                                  ? "X Hold Active"
                                  : "24/7 Protected"}
                              </span>
                            </div>
                            <h3 className="text-sm font-bold text-white truncate">
                              {item.title}
                            </h3>
                          </div>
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
                        <div className="w-full h-2 rounded-full bg-[#0B1215]/90 border border-white/10 overflow-hidden p-[1px]">
                          <div
                            className="h-full rounded-full bg-gradient-to-r from-emeraldBrand to-mint shadow-[0_0_10px_rgba(52,211,153,0.5)] transition-all duration-500"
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
                          {isTikTok
                            ? "Do not unfollow or undo this TikTok action before the timer reaches "
                            : isX
                            ? "Do not unfollow or undo this X action before the timer reaches "
                            : "Do not leave this channel before the timer reaches "}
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
              key={`history-${platformFilter}`}
              initial={animationsEnabled ? { opacity: 0, y: 8 } : false}
              animate={{ opacity: 1, y: 0 }}
              exit={animationsEnabled ? { opacity: 0, y: -6 } : undefined}
              transition={{ duration: 0.18 }}
              className="space-y-2.5"
            >
              {filteredHistory.length === 0 ? (
                <div className="tm-glass-card p-7 text-center">
                  <div className="mx-auto mb-3 w-12 h-12 rounded-2xl bg-white/5 border border-white/10 flex items-center justify-center">
                    <History className="w-6 h-6 text-slate-400" />
                  </div>
                  <h3 className="text-sm font-bold text-white">No History Yet</h3>
                  <p className="mt-1 text-xs text-slate-400">
                    Finished and penalized tasks will appear here.
                  </p>
                </div>
              ) : (
                filteredHistory.map((item) => {
                  const isX = (item.platform || "telegram").toLowerCase() === "twitter";
                  const isPenalized = item.status === "penalized";
                  return (
                    <div
                      key={item.user_task_id}
                      className={`tm-glass-card p-3.5 flex items-center justify-between gap-3 ${
                        isPenalized ? "border-red-500/35" : "border-emerald-400/25"
                      }`}
                    >
                      <div className="flex items-center gap-3 min-w-0">
                        <div className="relative shrink-0">
                          {isX ? (
                            <div className="w-10 h-10 rounded-xl bg-[#0B1215] border border-white/15 flex items-center justify-center text-white">
                              <XBrandIcon className="w-4 h-4" />
                            </div>
                          ) : (
                            <div className="w-10 h-10 rounded-xl bg-[#0B1215]/70 border border-sky-400/25 flex items-center justify-center">
                              <TelegramLogo className="w-9 h-9" />
                            </div>
                          )}
                          <span
                            className={`absolute -bottom-1 -right-1 w-4 h-4 rounded-full flex items-center justify-center border border-[#0B1215] ${
                              isPenalized ? "bg-red-500 text-white" : "bg-mint text-[#05110E]"
                            }`}
                          >
                            {isPenalized ? (
                              <XCircle className="w-3 h-3" />
                            ) : (
                              <CheckCircle2 className="w-3 h-3" />
                            )}
                          </span>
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

      <TaskDetailModal
        task={selectedTask}
        open={Boolean(selectedTask)}
        onClose={() => setSelectedTask(null)}
        onVerified={(t, res) => {
          onTaskClaimed?.(t, res);
          maybeShowInterstitialAfterTask?.();
        }}
        onOpenConnect={(plat) => {
          if (plat === "twitter") onOpenXConnect?.();
          else if (plat === "tiktok") onOpenTikTokConnect?.();
        }}
        onToast={onToast}
        xAccount={xAccount}
        tiktokAccount={tiktokAccount}
        instagramAccount={instagramAccount}
      />
    </div>
  );
}
