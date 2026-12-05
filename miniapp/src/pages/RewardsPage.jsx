import { useEffect, useMemo, useState } from "react";
import confetti from "canvas-confetti";
import { motion } from "framer-motion";
import {
  ArrowRight,
  Award,
  Check,
  CheckCircle2,
  ChevronDown,
  ChevronUp,
  Copy,
  Crown,
  Gift,
  Loader2,
  Lock,
  Percent,
  RefreshCw,
  Send,
  Sparkles,
  Target,
  Trophy,
  Users,
} from "lucide-react";
import { api } from "../lib/api";
import { copyToClipboard, haptic, openTelegramLink } from "../lib/tg";
import { formatShortDate } from "../lib/time";
import { TikTokLogo } from "../components/BrandIcons";
import { Icon3D } from "../components/Icon3D";
import { DailyStreakCard } from "../components/DailyStreakCard";
import { PromoCodeCard } from "../components/PromoCodeCard";
import { TMShopTab } from "../components/TMShopTab";
import { WatchEarnCard } from "../components/WatchEarnCard";
import { WeeklySprintTab } from "../components/WeeklySprintTab";
import { XBrandIcon } from "../components/XConnectModal";

const SUB_TABS = [
  { id: "quests", label: "Quests", icon: Target },
  { id: "tiers", label: "Ref Tiers", icon: Gift },
  { id: "rank", label: "Rank", icon: Trophy },
  { id: "vault", label: "TM Vault", icon: Sparkles },
];

const LB_CATEGORIES = [
  { id: "earners", label: "Top Earners" },
  { id: "tasks", label: "Top Taskers" },
  { id: "referrers", label: "Top Referrers" },
];

const COMMISSION_MODE_BADGES = {
  IMMEDIATE: "Instant on Referral",
  QUALIFIED_REFERRAL: "After Friend Qualifies",
  TIER_ONLY: "Tier Unlock",
  OFF: "Disabled",
};

const SIMPLE_COND_LABELS = {
  JOIN_ONLY: "Force-Join",
  TASK_ONLY: "1+ Task",
  BOTH: "Force-Join + 1 Task",
};

function safeFixed(val, decimals = 4) {
  const n = Number(val || 0);
  return Number.isFinite(n) ? n.toFixed(decimals) : (0).toFixed(decimals);
}

function getInitials(name) {
  const cleaned = String(name || "U").replace(/^@/, "").trim();
  if (!cleaned) return "U";
  return cleaned.slice(0, 2).toUpperCase();
}

function formatLeaderboardValue(category, val) {
  if (category === "earners") return `$${safeFixed(val, 4)}`;
  if (category === "tasks") return `${Number(val || 0)} Tasks`;
  return `${Number(val || 0)} Refs`;
}

function fireCelebrationConfetti() {
  try {
    confetti({
      particleCount: 55,
      spread: 68,
      origin: { y: 0.72 },
      colors: ["#26A17B", "#34D399", "#F3BA2F", "#FFFFFF"],
      disableForReducedMotion: true,
    });
  } catch (_) {
    // Ignore confetti errors in restricted webviews
  }
}

function RewardsSkeleton() {
  return (
    <div className="space-y-3">
      <div className="tm-glass-card p-4 space-y-3">
        <div className="h-4 w-36 rounded tm-skeleton" />
        <div className="h-3 w-52 rounded tm-skeleton" />
        <div className="h-2.5 w-full rounded-full tm-skeleton" />
        <div className="h-10 w-full rounded-full tm-skeleton" />
      </div>
      <div className="tm-glass-card p-4 space-y-3">
        <div className="h-4 w-40 rounded tm-skeleton" />
        <div className="h-2.5 w-full rounded-full tm-skeleton" />
        <div className="h-10 w-full rounded-full tm-skeleton" />
      </div>
    </div>
  );
}

export function RewardsPage({
  subTab = "quests",
  onSubTabChange,
  rewardsData = null,
  rewardsLoading = false,
  onRefreshRewards,
  leaderboardCache = {},
  onFetchLeaderboard,
  referrals = null,
  adsStatus = null,
  streak = null,
  onStreakClaimed,
  onAdsFallbackRefresh,
  animationsEnabled = true,
  onRewardClaimed,
  onVaultUpdated,
  onGoToTasks,
  onToast,
}) {
  const [claimingKey, setClaimingKey] = useState(null);
  const [commLogsOpen, setCommLogsOpen] = useState(false);
  const [copiedRef, setCopiedRef] = useState(false);

  const [rankMode, setRankMode] = useState("sprint"); // 'sprint' | 'alltime'
  const [lbCategory, setLbCategory] = useState("earners");
  const [lbRefreshing, setLbRefreshing] = useState(false);

  // Trigger stale-while-revalidate load when switching to Rank or changing category
  useEffect(() => {
    if (subTab === "rank") {
      onFetchLeaderboard?.(lbCategory, false);
    }
  }, [subTab, lbCategory, onFetchLeaderboard]);

  const quests = useMemo(
    () => (Array.isArray(rewardsData?.quests) ? rewardsData.quests : []),
    [rewardsData]
  );
  const tiers = useMemo(
    () => (Array.isArray(rewardsData?.tiers) ? rewardsData.tiers : []),
    [rewardsData]
  );

  const claimableQuestsCount = useMemo(
    () => quests.filter((q) => q?.can_claim).length,
    [quests]
  );
  const claimableTiersCount = useMemo(
    () => tiers.filter((t) => t?.can_claim).length,
    [tiers]
  );

  const simpleRef = rewardsData?.simple_ref || {
    enabled: true,
    reward: 0.05,
    condition: "BOTH",
  };
  const advRef = rewardsData?.advanced_ref || {
    enabled: true,
    rules: {
      require_force_join: true,
      require_x_connect: true,
      min_tasks: 1,
      task_platform: "twitter",
    },
    qualified_count: 0,
    total_referred_count: 0,
  };
  const commission = rewardsData?.commission || {
    mode: "OFF",
    base_percent: 0,
    active_percent: 0,
    total_earned: 0,
    recent_logs: [],
  };

  const refLink = referrals?.ref_link || "";

  const handleClaimQuest = async (quest) => {
    const key = `quest:${quest.id}`;
    if (claimingKey) return;
    setClaimingKey(key);
    try {
      const res = await api.claimQuest(quest.id);
      if (animationsEnabled) fireCelebrationConfetti();
      haptic("success");
      onRewardClaimed?.({
        type: "quest",
        id: quest.id,
        claimed_usdt: Number(res?.claimed_usdt ?? quest.reward_usdt ?? 0),
        new_balance: res?.new_balance,
      });
      onToast?.({
        type: "success",
        title: `+$${safeFixed(res?.claimed_usdt ?? quest.reward_usdt, 2)} USDT Claimed!`,
        message: `Quest "${quest.title}" reward credited to your balance.`,
      });
    } catch (err) {
      haptic("error");
      onToast?.({
        type: "error",
        title: "Claim Failed",
        message: err?.message || "Could not claim this quest right now.",
      });
    } finally {
      setClaimingKey(null);
    }
  };

  const handleClaimTier = async (tier) => {
    const key = `tier:${tier.id}`;
    if (claimingKey) return;
    setClaimingKey(key);
    try {
      const res = await api.claimRefTier(tier.id);
      if (animationsEnabled) fireCelebrationConfetti();
      haptic("success");
      onRewardClaimed?.({
        type: "tier",
        id: tier.id,
        claimed_usdt: Number(res?.claimed_usdt ?? tier.reward_usdt ?? 0),
        new_balance: res?.new_balance,
      });
      onToast?.({
        type: "success",
        title: `Tier Unlocked! +$${safeFixed(res?.claimed_usdt ?? tier.reward_usdt, 2)} USDT`,
        message:
          Number(tier.commission_percent || 0) > 0
            ? `${tier.title} claimed + ${Number(tier.commission_percent).toFixed(0)}% Lifetime Commission active!`
            : `${tier.title} bonus credited to your balance.`,
      });
    } catch (err) {
      haptic("error");
      onToast?.({
        type: "error",
        title: "Claim Failed",
        message: err?.message || "Could not claim this tier right now.",
      });
    } finally {
      setClaimingKey(null);
    }
  };

  const handleCopyRef = async () => {
    if (!refLink) return;
    const ok = await copyToClipboard(refLink);
    if (ok) {
      haptic("success");
      setCopiedRef(true);
      onToast?.({
        type: "success",
        title: "Referral Link Copied",
        message: "Invite friends to unlock Tiers & Lifetime Commission!",
      });
      setTimeout(() => setCopiedRef(false), 2000);
    }
  };

  const handleShareRef = () => {
    if (!refLink) return;
    haptic("light");
    const shareText = encodeURIComponent(
      "Earn free USDT (BEP-20) on Task Mine by completing quick Telegram & X tasks! Join with my link:"
    );
    openTelegramLink(
      `https://t.me/share/url?url=${encodeURIComponent(refLink)}&text=${shareText}`
    );
  };

  const handleManualRefreshLb = async () => {
    if (lbRefreshing) return;
    haptic("light");
    setLbRefreshing(true);
    try {
      await onFetchLeaderboard?.(lbCategory, true);
    } finally {
      setLbRefreshing(false);
    }
  };

  const lbEntry = leaderboardCache?.[lbCategory] || null;
  const lbData = lbEntry?.data || null;
  const lbEntries = Array.isArray(lbData?.entries) ? lbData.entries : [];
  const lbMe = lbData?.me || null;
  const podium1 = lbEntries[0] || null;
  const podium2 = lbEntries[1] || null;
  const podium3 = lbEntries[2] || null;
  const restEntries = lbEntries.slice(3);

  const renderPlatformBadge = (pf) => {
    const p = (pf || "any").toLowerCase();
    if (p === "twitter") {
      return (
        <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full bg-[#0B1215] border border-white/20 text-[10px] font-bold text-white">
          <XBrandIcon className="w-2.5 h-2.5" />
          <span>X / Twitter</span>
        </span>
      );
    }
    if (p === "tiktok") {
      return (
        <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full bg-[#0B1215] border border-white/20 text-[10px] font-bold text-white">
          <TikTokLogo className="w-3.5 h-3.5" />
          <span>TikTok</span>
        </span>
      );
    }
    if (p === "telegram") {
      return (
        <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full bg-sky-500/15 border border-sky-400/30 text-[10px] font-bold text-sky-300">
          <Send className="w-2.5 h-2.5" />
          <span>Telegram</span>
        </span>
      );
    }
    return (
      <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full bg-emeraldBrand/15 border border-mint/30 text-[10px] font-bold text-mint">
        <Sparkles className="w-2.5 h-2.5" />
        <span>Any Task</span>
      </span>
    );
  };

  return (
    <div className="space-y-4">
      {/* 3-Way Animated Segmented Control */}
      <div className="tm-segmented-bar p-1 grid grid-cols-3 gap-1">
        {SUB_TABS.map((tab) => {
          const Icon = tab.icon;
          const isActive = subTab === tab.id;
          const dotCount =
            tab.id === "quests"
              ? claimableQuestsCount
              : tab.id === "tiers"
              ? claimableTiersCount
              : 0;
          return (
            <button
              key={tab.id}
              type="button"
              onClick={() => {
                if (!isActive) {
                  haptic("selection");
                  onSubTabChange?.(tab.id);
                }
              }}
              className={`relative py-2.5 px-2 rounded-xl text-xs font-bold flex items-center justify-center gap-1.5 transition-colors ${
                isActive ? "text-[#05110E]" : "text-slate-400 hover:text-slate-200"
              }`}
            >
              {isActive && (
                <motion.div
                  layoutId="rewardsSubTabPill"
                  transition={{ type: "spring", stiffness: 420, damping: 32 }}
                  className="absolute inset-0 rounded-xl tm-segmented-active"
                />
              )}
              <Icon className="relative z-10 w-3.5 h-3.5 shrink-0" />
              <span className="relative z-10 whitespace-nowrap">{tab.label}</span>
              {dotCount > 0 && (
                <span
                  className={`relative z-10 min-w-[16px] h-[16px] px-1 rounded-full text-[9px] font-extrabold flex items-center justify-center ${
                    isActive
                      ? "bg-[#0B1215] text-gold"
                      : "bg-gold text-[#05110E] animate-pulse"
                  }`}
                >
                  {dotCount}
                </span>
              )}
            </button>
          );
        })}
      </div>

      {/* ================= SUB-TAB A: QUESTS ================= */}
      {subTab === "quests" && (
        <div className="space-y-3">
          {/* Quests 3D Hero Header Card */}
          <section className="tm-hero-gradient p-4">
            <div className="pointer-events-none absolute -top-10 -right-8 w-32 h-32 rounded-full bg-gold/18 blur-2xl" />
            <div className="relative z-10 flex items-center justify-between gap-3">
              <div className="min-w-0 flex-1 space-y-1">
                <span className="inline-flex items-center gap-1 px-2.5 py-0.5 rounded-full bg-[#0B1215]/70 border border-gold/35 text-[10px] font-bold text-gold">
                  <Sparkles className="w-3 h-3" />
                  <span>Milestone Rewards</span>
                </span>
                <h2 className="text-base font-extrabold text-white leading-tight">
                  Daily &amp; Bonus Quests
                </h2>
                <p className="text-[11px] text-emerald-100/75 leading-snug">
                  Complete tasks to unlock instant bonus USDT drops!
                </p>
              </div>
              <div className="relative shrink-0 flex items-center justify-center">
                <div className="pointer-events-none absolute inset-0 rounded-full bg-gold/20 blur-lg scale-110" />
                <Icon3D
                  name="gift-box"
                  alt="Bonus Quests"
                  float
                  glow="gold"
                  className="relative z-10 w-16 h-16 shrink-0"
                />
              </div>
            </div>
          </section>

          {/* Daily Streak & TM Token Card */}
          <DailyStreakCard
            streak={streak}
            onStreakClaimed={onStreakClaimed}
            onGoToTasks={() => onGoToTasks?.("all")}
            onToast={onToast}
            animationsEnabled={animationsEnabled}
          />

          {/* Promo & Voucher Code Dropper Card */}
          <PromoCodeCard
            onRedeemed={onVaultUpdated}
            onToast={onToast}
            animationsEnabled={animationsEnabled}
          />

          <WatchEarnCard
            adsStatus={adsStatus}
            onFallbackRefresh={onAdsFallbackRefresh}
            onToast={onToast}
          />
          {rewardsLoading && !rewardsData ? (
            <RewardsSkeleton />
          ) : quests.length === 0 ? (
            <div className="tm-glass-card p-6 text-center space-y-2">
              <Target className="w-8 h-8 text-slate-500 mx-auto" />
              <p className="text-sm font-bold text-white">No Active Quests Yet</p>
              <p className="text-xs text-slate-400">
                Check back soon for new milestone USDT quests!
              </p>
            </div>
          ) : (
            quests.map((quest) => {
              const progress = Number(quest.progress || 0);
              const target = Math.max(1, Number(quest.target || quest.target_count || 1));
              const pct = Math.min(100, Math.round((progress / target) * 100));
              const isClaiming = claimingKey === `quest:${quest.id}`;

              return (
                <motion.div
                  key={quest.id}
                  initial={animationsEnabled ? { opacity: 0, y: 6 } : false}
                  animate={{ opacity: 1, y: 0 }}
                  className={`tm-glass-card p-4 space-y-3 ${
                    quest.can_claim
                      ? "border-gold/50 shadow-[0_0_26px_rgba(243,186,47,0.18)]"
                      : ""
                  }`}
                >
                  <div className="flex items-start justify-between gap-2.5">
                    <div className="space-y-1.5 min-w-0 flex-1">
                      <div className="flex items-center gap-1.5 flex-wrap">
                        {renderPlatformBadge(quest.platform_filter)}
                      </div>
                      <h3 className="text-sm font-extrabold text-white leading-snug">
                        {quest.title}
                      </h3>
                      {quest.description && (
                        <p className="text-[11px] text-slate-400 leading-relaxed">
                          {quest.description}
                        </p>
                      )}
                    </div>

                    <div className="px-2.5 py-1.5 rounded-xl bg-gradient-to-br from-gold/20 to-emeraldBrand/20 border border-gold/40 shadow-[0_0_14px_rgba(243,186,47,0.16)] shrink-0 text-right">
                      <p className="font-mono text-xs font-extrabold text-gold">
                        +${safeFixed(quest.reward_usdt, 4)}
                      </p>
                      <p className="text-[9px] font-bold text-emerald-200/80 uppercase">
                        USDT
                      </p>
                    </div>
                  </div>

                  {/* Progress Bar */}
                  <div className="space-y-1.5">
                    <div className="flex items-center justify-between text-[11px]">
                      <span className="font-semibold text-slate-300">
                        {progress} / {target} Tasks
                      </span>
                      <span className="font-mono font-bold text-mint">{pct}%</span>
                    </div>
                    <div className="h-2 rounded-full bg-[#0B1215] border border-white/10 overflow-hidden p-[1px]">
                      <motion.div
                        initial={animationsEnabled ? { width: 0 } : false}
                        animate={{ width: `${pct}%` }}
                        transition={{ duration: 0.45, ease: "easeOut" }}
                        className={`h-full rounded-full ${
                          quest.claimed
                            ? "bg-mint/60"
                            : quest.can_claim
                            ? "bg-gradient-to-r from-[#F3BA2F] to-[#34D399]"
                            : "bg-gradient-to-r from-[#26A17B] to-[#34D399]"
                        }`}
                      />
                    </div>
                  </div>

                  {/* Action Button */}
                  {quest.claimed ? (
                    <button
                      type="button"
                      disabled
                      className="w-full py-2.5 px-4 rounded-full bg-emeraldBrand/10 border border-mint/20 text-xs font-bold text-mint/80 flex items-center justify-center gap-1.5 cursor-default"
                    >
                      <CheckCircle2 className="w-4 h-4" />
                      <span>Claimed ✓</span>
                    </button>
                  ) : quest.can_claim ? (
                    <button
                      type="button"
                      disabled={isClaiming}
                      onClick={() => handleClaimQuest(quest)}
                      className="w-full tm-btn-3d-gold py-2.5 px-4 text-xs flex items-center justify-center gap-1.5 disabled:opacity-60"
                    >
                      {isClaiming ? (
                        <>
                          <Loader2 className="w-4 h-4 animate-spin" />
                          <span>Claiming...</span>
                        </>
                      ) : (
                        <>
                          <Gift className="w-4 h-4" />
                          <span>Claim ${safeFixed(quest.reward_usdt, 2)} USDT</span>
                        </>
                      )}
                    </button>
                  ) : (
                    <button
                      type="button"
                      onClick={() => {
                        haptic("light");
                        const pf = (quest.platform_filter || "any").toLowerCase();
                        onGoToTasks?.(
                          pf === "twitter" || pf === "telegram" || pf === "tiktok"
                            ? pf
                            : "all"
                        );
                      }}
                      className="w-full py-2.5 px-4 rounded-full bg-[#0B1215]/85 border border-emerald-400/25 hover:border-mint/50 text-xs font-bold text-emerald-100 flex items-center justify-center gap-1.5 active:scale-[0.98] transition-all"
                    >
                      <span>Go to Tasks</span>
                      <ArrowRight className="w-3.5 h-3.5 text-mint" />
                    </button>
                  )}
                </motion.div>
              );
            })
          )}
        </div>
      )}

      {/* ================= SUB-TAB B: REF TIERS ================= */}
      {subTab === "tiers" && (
        <div className="space-y-4">
          {rewardsLoading && !rewardsData ? (
            <RewardsSkeleton />
          ) : (
            <>
              {/* Referral Tiers 3D Hero Header Card */}
              <section className="tm-hero-gradient p-4">
                <div className="pointer-events-none absolute -top-10 -right-8 w-32 h-32 rounded-full bg-gold/18 blur-2xl" />
                <div className="relative z-10 flex items-center justify-between gap-3">
                  <div className="min-w-0 flex-1 space-y-1">
                    <span className="inline-flex items-center gap-1 px-2.5 py-0.5 rounded-full bg-[#0B1215]/70 border border-mint/35 text-[10px] font-bold text-mint">
                      <Users className="w-3 h-3" />
                      <span>Partner Program</span>
                    </span>
                    <h2 className="text-base font-extrabold text-white leading-tight">
                      Invite Friends &amp; Unlock Tiers
                    </h2>
                    <p className="text-[11px] text-emerald-100/75 leading-snug">
                      Earn bonus USDT milestones + lifetime commission on referrals.
                    </p>
                  </div>
                  <div className="relative shrink-0 flex items-center justify-center">
                    <div className="pointer-events-none absolute inset-0 rounded-full bg-gold/20 blur-lg scale-110" />
                    <Icon3D
                      name="refer-earn"
                      alt="Referral Rewards"
                      float
                      glow="gold"
                      className="relative z-10 w-16 h-16 shrink-0"
                    />
                  </div>
                </div>
              </section>

              {/* 1. Live Lifetime Commission Banner Card */}
              {String(commission.mode || "OFF").toUpperCase() !== "OFF" && (
                <section className="tm-glass-card p-4 space-y-3 relative overflow-hidden border-gold/30">
                  <div className="pointer-events-none absolute -top-10 -right-10 w-28 h-28 rounded-full bg-gold/15 blur-2xl" />

                  <div className="relative z-10 flex items-start justify-between gap-2">
                    <div className="space-y-1">
                      <div className="flex items-center gap-1.5 flex-wrap">
                        <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full bg-gold/15 border border-gold/35 text-[10px] font-bold text-gold">
                          <Percent className="w-3 h-3" />
                          <span>
                            {COMMISSION_MODE_BADGES[String(commission.mode).toUpperCase()] ||
                              commission.mode}
                          </span>
                        </span>
                      </div>
                      <h3 className="text-base font-extrabold text-white">
                        {Number(commission.active_percent || 0) > 0
                          ? `${safeFixed(commission.active_percent, 0)}% Active Lifetime Commission`
                          : "0% — Unlock Tier to Activate"}
                      </h3>
                    </div>

                    <div className="text-right shrink-0">
                      <p className="text-[10px] text-slate-400 uppercase font-semibold">
                        Comm. Earned
                      </p>
                      <p className="font-mono text-sm font-extrabold text-gold">
                        ${safeFixed(commission.total_earned, 4)}
                      </p>
                    </div>
                  </div>

                  {/* Expandable Recent Commission Earnings */}
                  <div className="relative z-10 pt-1 border-t border-white/10">
                    <button
                      type="button"
                      onClick={() => {
                        haptic("light");
                        setCommLogsOpen((v) => !v);
                      }}
                      className="w-full flex items-center justify-between text-xs font-semibold text-emerald-200/90 py-1"
                    >
                      <span>
                        Recent Commission Earnings ({(commission.recent_logs || []).length})
                      </span>
                      {commLogsOpen ? (
                        <ChevronUp className="w-4 h-4 text-mint" />
                      ) : (
                        <ChevronDown className="w-4 h-4 text-mint" />
                      )}
                    </button>

                    {commLogsOpen && (
                      <div className="mt-2 space-y-1.5">
                        {(commission.recent_logs || []).length === 0 ? (
                          <p className="text-[11px] text-slate-400 text-center py-2">
                            Automatic commissions from your referrals' completed tasks will appear here.
                          </p>
                        ) : (
                          (commission.recent_logs || []).map((log) => (
                            <div
                              key={log.id}
                              className="flex items-center justify-between gap-2 px-3 py-2 rounded-xl bg-[#0B1215]/75 border border-white/5 text-xs"
                            >
                              <div className="min-w-0">
                                <p className="font-semibold text-slate-200 truncate">
                                  {log.referee || "Friend"}
                                </p>
                                <p className="text-[10px] text-slate-400">
                                  {safeFixed(log.commission_percent, 0)}% of $
                                  {safeFixed(log.source_amount, 4)} •{" "}
                                  {formatShortDate(log.created_at)}
                                </p>
                              </div>
                              <span className="font-mono font-bold text-mint shrink-0">
                                +${safeFixed(log.commission_usdt, 4)}
                              </span>
                            </div>
                          ))
                        )}
                      </div>
                    )}
                  </div>
                </section>
              )}

              {/* 2. Active Referral Rules Card */}
              <section className="tm-glass-card p-4 space-y-3">
                <div className="flex items-center justify-between gap-2">
                  <div className="flex items-center gap-2">
                    <Users className="w-4 h-4 text-mint" />
                    <h3 className="text-sm font-bold text-white">
                      Referral Rules &amp; Progress
                    </h3>
                  </div>
                  <button
                    type="button"
                    onClick={() => {
                      haptic("light");
                      onRefreshRewards?.();
                    }}
                    className="p-1.5 rounded-lg bg-[#0B1215]/70 border border-white/10 text-slate-400 hover:text-mint"
                    aria-label="Refresh rewards"
                  >
                    <RefreshCw className="w-3.5 h-3.5" />
                  </button>
                </div>

                {simpleRef.enabled && (
                  <div className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl bg-emeraldBrand/15 border border-mint/30 text-[11px] font-bold text-mint flex-wrap">
                    <Sparkles className="w-3.5 h-3.5 shrink-0" />
                    <span>
                      Simple Bonus: +${safeFixed(simpleRef.reward, 2)} USDT per friend —{" "}
                      {SIMPLE_COND_LABELS[String(simpleRef.condition || "BOTH").toUpperCase()] ||
                        simpleRef.condition}
                    </span>
                  </div>
                )}

                {advRef.enabled && (
                  <div className="space-y-2.5">
                    <div className="grid grid-cols-2 gap-2">
                      <div className="p-2.5 rounded-xl bg-[#0B1215]/80 border border-white/5 text-center">
                        <p className="text-[10px] text-slate-400">Qualified Friends</p>
                        <p className="font-mono text-base font-extrabold text-mint mt-0.5">
                          {Number(advRef.qualified_count || 0)}
                        </p>
                      </div>
                      <div className="p-2.5 rounded-xl bg-[#0B1215]/80 border border-white/5 text-center">
                        <p className="text-[10px] text-slate-400">Total Invited</p>
                        <p className="font-mono text-base font-extrabold text-white mt-0.5">
                          {Number(advRef.total_referred_count || 0)}
                        </p>
                      </div>
                    </div>

                    {/* Qualification Checklist */}
                    <div className="p-3 rounded-xl bg-[#0B1215]/75 border border-white/10 space-y-1.5">
                      <p className="text-[10px] font-bold uppercase tracking-wider text-slate-400">
                        Friend Qualification Checklist
                      </p>
                      <div className="space-y-1 text-xs text-slate-200">
                        {advRef.rules?.require_force_join && (
                          <div className="flex items-center gap-1.5">
                            <CheckCircle2 className="w-3.5 h-3.5 text-mint shrink-0" />
                            <span>Join all required partner channels</span>
                          </div>
                        )}
                        {advRef.rules?.require_x_connect && (
                          <div className="flex items-center gap-1.5">
                            <CheckCircle2 className="w-3.5 h-3.5 text-mint shrink-0" />
                            <span>Connect X (Twitter) account</span>
                          </div>
                        )}
                        {advRef.rules?.require_tt_connect && (
                          <div className="flex items-center gap-1.5">
                            <CheckCircle2 className="w-3.5 h-3.5 text-mint shrink-0" />
                            <span>Connect TikTok account</span>
                          </div>
                        )}
                        {Number(advRef.rules?.min_tasks || 0) > 0 && (
                          <div className="flex items-center gap-1.5">
                            <CheckCircle2 className="w-3.5 h-3.5 text-mint shrink-0" />
                            <span>
                              Complete {Number(advRef.rules.min_tasks)}{" "}
                              {advRef.rules.task_platform === "twitter"
                                ? "X (Twitter)"
                                : advRef.rules.task_platform === "telegram"
                                ? "Telegram"
                                : advRef.rules.task_platform === "tiktok"
                                ? "TikTok"
                                : "Any"}{" "}
                              task(s)
                            </span>
                          </div>
                        )}
                      </div>
                    </div>
                  </div>
                )}

                {/* Quick 1-Tap Copy / Share */}
                {refLink && (
                  <div className="grid grid-cols-2 gap-2.5 pt-1">
                    <button
                      type="button"
                      onClick={handleCopyRef}
                      className="py-2.5 px-3 rounded-full bg-[#0B1215]/85 border border-emerald-400/25 hover:border-mint/45 text-xs font-bold text-slate-100 flex items-center justify-center gap-1.5 active:scale-95 transition-all"
                    >
                      {copiedRef ? (
                        <>
                          <Check className="w-3.5 h-3.5 text-mint" />
                          <span className="text-mint">Copied!</span>
                        </>
                      ) : (
                        <>
                          <Copy className="w-3.5 h-3.5 text-emerald-300" />
                          <span>Copy Link</span>
                        </>
                      )}
                    </button>
                    <button
                      type="button"
                      onClick={handleShareRef}
                      className="tm-btn-3d-emerald py-2.5 px-3 text-xs flex items-center justify-center gap-1.5"
                    >
                      <Send className="w-3.5 h-3.5" />
                      <span>Share</span>
                    </button>
                  </div>
                )}
              </section>

              {/* 3. Referral Tier Ladder */}
              <div className="space-y-3">
                <div className="flex items-center justify-between px-0.5">
                  <h3 className="text-xs font-bold uppercase tracking-wider text-slate-400">
                    Referral Tier Ladder
                  </h3>
                  <span className="text-[11px] font-semibold text-emerald-300/80">
                    {tiers.length} Milestones
                  </span>
                </div>

                {tiers.length === 0 ? (
                  <div className="tm-glass-card p-6 text-center text-xs text-slate-400">
                    No active referral tiers right now.
                  </div>
                ) : (
                  tiers.map((tier) => {
                    const progress = Number(tier.progress || 0);
                    const target = Math.max(
                      1,
                      Number(tier.target || tier.required_referrals || 1)
                    );
                    const pct = Math.min(100, Math.round((progress / target) * 100));
                    const remaining = Math.max(0, target - progress);
                    const commPct = Number(tier.commission_percent || 0);
                    const isClaiming = claimingKey === `tier:${tier.id}`;

                    return (
                      <motion.div
                        key={tier.id}
                        initial={animationsEnabled ? { opacity: 0, y: 6 } : false}
                        animate={{ opacity: 1, y: 0 }}
                        className={`tm-glass-card p-4 space-y-3 ${
                          tier.can_claim
                            ? "border-gold/50 shadow-[0_0_26px_rgba(243,186,47,0.18)]"
                            : ""
                        }`}
                      >
                        <div className="flex items-start justify-between gap-2.5">
                          <div className="space-y-1.5 min-w-0 flex-1">
                            <div className="flex items-center gap-1.5 flex-wrap">
                              <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full bg-[#0B1215] border border-emerald-400/25 text-[10px] font-bold text-emerald-200">
                                <Award className="w-3 h-3 text-mint" />
                                <span>{target} Qualified Friends</span>
                              </span>
                              {commPct > 0 && (
                                <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full bg-gold/15 border border-gold/35 text-[10px] font-bold text-gold">
                                  <Percent className="w-2.5 h-2.5" />
                                  <span>Unlocks {safeFixed(commPct, 0)}% Lifetime Comm</span>
                                </span>
                              )}
                            </div>
                            <h4 className="text-sm font-extrabold text-white">
                              {tier.title}
                            </h4>
                          </div>

                          <div className="px-2.5 py-1.5 rounded-xl bg-emeraldBrand/20 border border-mint/40 shadow-[0_0_14px_rgba(52,211,153,0.18)] shrink-0 text-right">
                            <p className="font-mono text-xs font-extrabold text-mint">
                              +${safeFixed(tier.reward_usdt, 2)}
                            </p>
                            <p className="text-[9px] font-bold text-emerald-200/75 uppercase">
                              Bonus
                            </p>
                          </div>
                        </div>

                        {/* Progress Bar */}
                        <div className="space-y-1.5">
                          <div className="flex items-center justify-between text-[11px]">
                            <span className="font-semibold text-slate-300">
                              {progress} / {target} Qualified
                            </span>
                            <span className="font-mono font-bold text-mint">{pct}%</span>
                          </div>
                          <div className="h-2 rounded-full bg-[#0B1215] border border-white/10 overflow-hidden p-[1px]">
                            <motion.div
                              initial={animationsEnabled ? { width: 0 } : false}
                              animate={{ width: `${pct}%` }}
                              transition={{ duration: 0.45, ease: "easeOut" }}
                              className={`h-full rounded-full ${
                                tier.claimed
                                  ? "bg-mint/60"
                                  : tier.can_claim
                                  ? "bg-gradient-to-r from-[#F3BA2F] to-[#34D399]"
                                  : "bg-gradient-to-r from-[#26A17B] to-[#34D399]"
                              }`}
                            />
                          </div>
                        </div>

                        {/* Action Button */}
                        {tier.claimed ? (
                          <button
                            type="button"
                            disabled
                            className="w-full py-2.5 px-4 rounded-full bg-emeraldBrand/10 border border-mint/20 text-xs font-bold text-mint/80 flex items-center justify-center gap-1.5 cursor-default"
                          >
                            <CheckCircle2 className="w-4 h-4" />
                            <span>Claimed ✓</span>
                          </button>
                        ) : tier.can_claim ? (
                          <button
                            type="button"
                            disabled={isClaiming}
                            onClick={() => handleClaimTier(tier)}
                            className="w-full tm-btn-3d-gold py-2.5 px-4 text-xs flex items-center justify-center gap-1.5 disabled:opacity-60"
                          >
                            {isClaiming ? (
                              <>
                                <Loader2 className="w-4 h-4 animate-spin" />
                                <span>Claiming...</span>
                              </>
                            ) : (
                              <>
                                <Gift className="w-4 h-4" />
                                <span>Claim Bonus (+${safeFixed(tier.reward_usdt, 2)})</span>
                              </>
                            )}
                          </button>
                        ) : (
                          <div className="w-full py-2.5 px-4 rounded-full bg-[#0B1215]/70 border border-white/10 text-xs font-semibold text-slate-400 flex items-center justify-center gap-1.5">
                            <Lock className="w-3.5 h-3.5 text-slate-500" />
                            <span>
                              Need {remaining} More Qualified{" "}
                              {remaining === 1 ? "Friend" : "Friends"}
                            </span>
                          </div>
                        )}
                      </motion.div>
                    );
                  })
                )}
              </div>

              {/* Invited Friends List */}
              <section className="tm-glass-card p-4 space-y-2.5">
                <div className="flex items-center justify-between">
                  <h3 className="text-xs font-extrabold uppercase tracking-wider text-[var(--tm-text-secondary)] flex items-center gap-1.5">
                    <Users className="w-3.5 h-3.5 text-emerald-400" />
                    <span>Invited Friends ({(referrals?.recent || []).length})</span>
                  </h3>
                  <span className="text-[11px] font-bold text-emerald-400">
                    {Number(referrals?.credited_referrals || 0)} / {Number(referrals?.total_referrals || 0)} Verified
                  </span>
                </div>

                {(referrals?.recent || []).length === 0 ? (
                  <p className="text-xs text-[var(--tm-text-secondary)] text-center py-3">
                    No invited friends yet. Share your link above to start earning!
                  </p>
                ) : (
                  <div className="space-y-2">
                    {(referrals?.recent || []).map((ref, idx) => {
                      let statusLabel = "Pending";
                      let badgeCls =
                        "bg-amber-400/15 border-amber-400/35 text-amber-400";
                      if (ref.status === "Credited") {
                        statusLabel = "Verified ✓";
                        badgeCls =
                          "bg-emerald-500/15 border-emerald-400/35 text-emerald-400";
                      } else if (
                        ref.status === "Duplicate Device" ||
                        ref.status === "Duplicate IP"
                      ) {
                        statusLabel = "Duplicate Device — Skipped";
                        badgeCls =
                          "bg-rose-500/15 border-rose-400/35 text-rose-400";
                      }
                      return (
                        <div
                          key={`${ref.masked_name}-${idx}`}
                          className="flex items-center justify-between gap-2 p-2.5 rounded-xl bg-black/15 border border-white/10"
                        >
                          <div className="min-w-0">
                            <p className="text-xs font-bold text-[var(--tm-text-primary)] truncate">
                              {ref.masked_name}
                            </p>
                            <p className="text-[10px] text-[var(--tm-text-secondary)]">
                              {formatShortDate(ref.created_at)}
                            </p>
                          </div>
                          <span
                            className={`px-2 py-0.5 rounded-md border text-[10px] font-bold shrink-0 ${badgeCls}`}
                          >
                            {statusLabel}
                          </span>
                        </div>
                      );
                    })}
                  </div>
                )}
              </section>
            </>
          )}
        </div>
      )}

      {/* ================= SUB-TAB C: RANK (WEEKLY SPRINT + ALL-TIME) ================= */}
      {subTab === "rank" && (
        <div className="space-y-4">
          {/* Weekly Sprint vs All-Time Mode Switcher */}
          <div className="tm-segmented-bar p-1 grid grid-cols-2 gap-1">
            <button
              type="button"
              onClick={() => {
                haptic("selection");
                setRankMode("sprint");
              }}
              className={`py-2 px-2 rounded-xl text-[11.5px] font-extrabold transition-all ${
                rankMode === "sprint"
                  ? "tm-segmented-active text-[#05110E]"
                  : "text-[var(--tm-text-secondary)]"
              }`}
            >
              🏆 Weekly Sprint
            </button>
            <button
              type="button"
              onClick={() => {
                haptic("selection");
                setRankMode("alltime");
              }}
              className={`py-2 px-2 rounded-xl text-[11.5px] font-extrabold transition-all ${
                rankMode === "alltime"
                  ? "tm-segmented-active text-[#05110E]"
                  : "text-[var(--tm-text-secondary)]"
              }`}
            >
              👑 All-Time Hall
            </button>
          </div>

          {rankMode === "sprint" ? (
            <WeeklySprintTab />
          ) : (
            <div className="space-y-4 pb-20">
              {/* Leaderboard 3D Hero Banner */}
              <section className="tm-hero-gradient p-4">
            <div className="pointer-events-none absolute -top-10 -right-8 w-36 h-36 rounded-full bg-gold/20 blur-2xl" />
            <div className="relative z-10 flex items-center justify-between gap-3">
              <div className="min-w-0 flex-1 space-y-1">
                <span className="inline-flex items-center gap-1 px-2.5 py-0.5 rounded-full bg-[#0B1215]/70 border border-gold/40 text-[10px] font-bold text-gold">
                  <Crown className="w-3 h-3" />
                  <span>Global Hall of Fame</span>
                </span>
                <h2 className="text-base font-extrabold text-white leading-tight">
                  Task Mine Leaderboard
                </h2>
                <p className="text-[11px] text-emerald-100/75 leading-snug">
                  Compete with top miners across earnings, tasks &amp; referrals.
                </p>
              </div>
              <div className="relative shrink-0 flex items-center justify-center">
                <div className="pointer-events-none absolute inset-0 rounded-full bg-gold/25 blur-lg scale-110" />
                <Icon3D
                  name="trophy-3d"
                  alt="Global Leaderboard"
                  float
                  glow="gold"
                  className="relative z-10 w-16 h-16 shrink-0"
                />
              </div>
            </div>
          </section>

          {/* Category Switcher + Manual Refresh */}
          <div className="flex items-center gap-1.5">
            <div className="flex-1 tm-segmented-bar grid grid-cols-3 gap-1 p-1">
              {LB_CATEGORIES.map((cat) => {
                const active = lbCategory === cat.id;
                return (
                  <button
                    key={cat.id}
                    type="button"
                    onClick={() => {
                      if (!active) {
                        haptic("selection");
                        setLbCategory(cat.id);
                      }
                    }}
                    className={`py-2 px-1.5 rounded-xl text-[11px] font-bold whitespace-nowrap transition-all ${
                      active
                        ? "tm-segmented-active text-[#05110E]"
                        : "text-slate-400 hover:text-slate-200"
                    }`}
                  >
                    {cat.label}
                  </button>
                );
              })}
            </div>
            <button
              type="button"
              onClick={handleManualRefreshLb}
              disabled={lbRefreshing}
              aria-label="Refresh leaderboard"
              className="tm-glass-card p-2.5 text-slate-300 hover:text-mint active:scale-95 transition-all disabled:opacity-50"
            >
              <RefreshCw className={`w-4 h-4 ${lbRefreshing ? "animate-spin text-mint" : ""}`} />
            </button>
          </div>

          {!lbData ? (
            <RewardsSkeleton />
          ) : lbEntries.length === 0 ? (
            <div className="tm-glass-card p-6 text-center space-y-2">
              <Trophy className="w-8 h-8 text-slate-500 mx-auto" />
              <p className="text-sm font-bold text-white">Leaderboard Warming Up</p>
              <p className="text-xs text-slate-400">
                Complete tasks or invite friends to claim the #1 spot!
              </p>
            </div>
          ) : (
            <>
              {/* Top 3 Animated Podium (#2 Silver | #1 Gold | #3 Bronze) */}
              <div className="grid grid-cols-3 gap-2 items-end pt-3">
                {/* #2 Silver */}
                <motion.div
                  initial={animationsEnabled ? { opacity: 0, y: 12 } : false}
                  animate={{ opacity: 1, y: 0 }}
                  transition={{ delay: 0.05 }}
                  className={`tm-glass-card p-2.5 text-center space-y-1.5 border-slate-300/35 shadow-[0_0_22px_rgba(203,213,225,0.14)] ${
                    podium2?.is_me ? "ring-1 ring-mint" : ""
                  }`}
                >
                  <span className="inline-block px-2 py-0.5 rounded-full bg-slate-200/15 border border-slate-300/30 text-[10px] font-extrabold text-slate-200">
                    #2
                  </span>
                  <div className="mx-auto w-10 h-10 rounded-xl bg-gradient-to-br from-slate-100 via-slate-300 to-slate-400 text-[#0B1215] font-extrabold text-xs flex items-center justify-center shadow-[0_4px_14px_rgba(226,232,240,0.3)]">
                    {podium2 ? getInitials(podium2.display_name) : "—"}
                  </div>
                  <p className="text-[11px] font-bold text-white truncate">
                    {podium2 ? podium2.display_name : "Open"}
                  </p>
                  <p className="font-mono text-[10px] font-extrabold text-slate-200 truncate">
                    {podium2 ? formatLeaderboardValue(lbCategory, podium2.value) : "—"}
                  </p>
                </motion.div>

                {/* #1 Gold (Elevated Center with Crown Glow) */}
                <motion.div
                  initial={animationsEnabled ? { opacity: 0, y: 12 } : false}
                  animate={{ opacity: 1, y: 0 }}
                  className={`tm-glass-card p-3 text-center space-y-1.5 border-gold/55 -mt-3 shadow-[0_0_32px_rgba(243,186,47,0.24)] ${
                    podium1?.is_me ? "ring-1 ring-mint" : ""
                  }`}
                >
                  <div className="flex items-center justify-center gap-1 text-gold">
                    <Crown className="w-3.5 h-3.5" />
                    <span className="text-[10px] font-extrabold">#1</span>
                  </div>
                  <div className="mx-auto w-12 h-12 rounded-2xl bg-gradient-to-br from-[#FFD464] via-[#F3BA2F] to-[#D97706] text-[#0B1215] font-extrabold text-sm flex items-center justify-center shadow-gold-glow">
                    {podium1 ? getInitials(podium1.display_name) : "—"}
                  </div>
                  <p className="text-xs font-extrabold text-white truncate">
                    {podium1 ? podium1.display_name : "Open"}
                  </p>
                  <p className="font-mono text-[11px] font-extrabold text-gold truncate">
                    {podium1 ? formatLeaderboardValue(lbCategory, podium1.value) : "—"}
                  </p>
                </motion.div>

                {/* #3 Bronze */}
                <motion.div
                  initial={animationsEnabled ? { opacity: 0, y: 12 } : false}
                  animate={{ opacity: 1, y: 0 }}
                  transition={{ delay: 0.1 }}
                  className={`tm-glass-card p-2.5 text-center space-y-1.5 border-amber-500/40 shadow-[0_0_22px_rgba(217,119,6,0.16)] ${
                    podium3?.is_me ? "ring-1 ring-mint" : ""
                  }`}
                >
                  <span className="inline-block px-2 py-0.5 rounded-full bg-amber-500/20 border border-amber-500/35 text-[10px] font-extrabold text-amber-300">
                    #3
                  </span>
                  <div className="mx-auto w-10 h-10 rounded-xl bg-gradient-to-br from-amber-400 via-amber-600 to-amber-800 text-[#0B1215] font-extrabold text-xs flex items-center justify-center shadow-[0_4px_14px_rgba(217,119,6,0.3)]">
                    {podium3 ? getInitials(podium3.display_name) : "—"}
                  </div>
                  <p className="text-[11px] font-bold text-white truncate">
                    {podium3 ? podium3.display_name : "Open"}
                  </p>
                  <p className="font-mono text-[10px] font-extrabold text-amber-300 truncate">
                    {podium3 ? formatLeaderboardValue(lbCategory, podium3.value) : "—"}
                  </p>
                </motion.div>
              </div>

              {/* Rank #4 - #20 List */}
              {restEntries.length > 0 && (
                <div className="space-y-1.5">
                  {restEntries.map((row) => (
                    <div
                      key={row.rank}
                      className={`tm-glass-card flex items-center justify-between gap-2.5 px-3.5 py-2.5 ${
                        row.is_me
                          ? "border-mint/60 ring-1 ring-mint/30 shadow-mint-glow"
                          : ""
                      }`}
                    >
                      <div className="flex items-center gap-3 min-w-0">
                        <span className="w-6 text-center font-mono text-xs font-extrabold text-slate-400 shrink-0">
                          #{row.rank}
                        </span>
                        <div className="w-8 h-8 rounded-xl bg-[#0B1215] border border-white/10 text-[11px] font-bold text-emerald-200 flex items-center justify-center shrink-0">
                          {getInitials(row.display_name)}
                        </div>
                        <span className="text-xs font-bold text-white truncate">
                          {row.display_name}
                          {row.is_me && (
                            <span className="ml-1.5 text-[10px] font-extrabold text-mint">
                              (You)
                            </span>
                          )}
                        </span>
                      </div>
                      <span className="font-mono text-xs font-extrabold text-emerald-200 shrink-0">
                        {formatLeaderboardValue(lbCategory, row.value)}
                      </span>
                    </div>
                  ))}
                </div>
              )}
            </>
          )}

          {/* Pinned "Your Rank" Summary Card (anchored above floating nav bar) */}
          {lbMe && (
            <div className="fixed bottom-[82px] left-0 right-0 z-30 px-4 pointer-events-none">
              <div className="max-w-md mx-auto pointer-events-auto">
                <div className="tm-glass-card p-3 border-mint/45 shadow-[0_10px_32px_rgba(0,0,0,0.7)] flex items-center justify-between gap-2.5">
                  <div className="flex items-center gap-2.5 min-w-0">
                    <span className="px-2 py-1 rounded-lg bg-emeraldBrand/20 border border-mint/35 font-mono text-xs font-extrabold text-mint shrink-0">
                      #{lbMe.rank}
                    </span>
                    <div className="w-8 h-8 rounded-xl bg-gradient-to-br from-emeraldBrand to-mint text-[#05110E] font-extrabold text-xs flex items-center justify-center shrink-0">
                      {getInitials(lbMe.display_name)}
                    </div>
                    <div className="min-w-0">
                      <p className="text-xs font-extrabold text-white truncate">
                        Your Rank
                      </p>
                      <p className="font-mono text-[11px] font-bold text-gold truncate">
                        {formatLeaderboardValue(lbCategory, lbMe.value)}
                      </p>
                    </div>
                  </div>

                  <button
                    type="button"
                    onClick={() => {
                      haptic("light");
                      if (lbCategory === "referrers") {
                        onSubTabChange?.("tiers");
                      } else {
                        onGoToTasks?.("all");
                      }
                    }}
                    className="tm-btn-3d-emerald px-3.5 py-1.5 text-[11px] shrink-0"
                  >
                    {lbCategory === "referrers" ? "Invite Friends" : "Earn More"}
                  </button>
                </div>
              </div>
            </div>
          )}
            </div>
          )}
        </div>
      )}

      {/* ================= SUB-TAB D: TM VAULT & SHOP ================= */}
      {subTab === "vault" && (
        <TMShopTab
          onVaultUpdated={onVaultUpdated}
          onToast={onToast}
          animationsEnabled={animationsEnabled}
        />
      )}
    </div>
  );
}
