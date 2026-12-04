import { useEffect, useMemo, useState } from "react";
import { motion } from "framer-motion";
import {
  ArrowRight,
  ArrowUpRight,
  Bell,
  Check,
  CheckCircle2,
  Clock,
  Copy,
  Gift,
  Rocket,
  Send,
  ShieldCheck,
  Sparkles,
  Trophy,
  Users,
  Wallet,
  X,
} from "lucide-react";
import { copyToClipboard, haptic, openTelegramLink } from "../lib/tg";
import { formatUsdt, getCountdownState } from "../lib/time";
import { RollingNumber } from "../components/RollingNumber";
import { TelegramLogo, TikTokLogo } from "../components/BrandIcons";
import { Icon3D } from "../components/Icon3D";
import { DailyStreakCard } from "../components/DailyStreakCard";
import { WatchEarnCard } from "../components/WatchEarnCard";
import { XBrandIcon } from "../components/XConnectModal";

const CONDITION_LABELS = {
  JOIN_ONLY: "Your friend joins all required partner channels.",
  TASK_ONLY: "Your friend completes at least 1 earning task.",
  BOTH: "Your friend joins all required channels AND completes 1 task.",
};

function HomeSkeleton() {
  return (
    <div className="space-y-4">
      <div className="tm-glass-card p-5 space-y-4">
        <div className="h-4 w-28 rounded-lg tm-skeleton" />
        <div className="h-10 w-48 rounded-xl tm-skeleton" />
        <div className="grid grid-cols-2 gap-2.5 pt-2">
          <div className="h-11 rounded-full tm-skeleton" />
          <div className="h-11 rounded-full tm-skeleton" />
        </div>
      </div>
      <div className="h-16 rounded-2xl tm-skeleton" />
      <div className="tm-glass-card p-4 space-y-3">
        <div className="h-4 w-36 rounded-lg tm-skeleton" />
        <div className="h-16 rounded-xl tm-skeleton" />
      </div>
      <div className="tm-glass-card p-4 space-y-3">
        <div className="h-4 w-40 rounded-lg tm-skeleton" />
        <div className="h-12 rounded-xl tm-skeleton" />
      </div>
    </div>
  );
}

export function HomePage({
  loading,
  user,
  settings,
  referrals,
  xAccount,
  tiktokAccount = null,
  rewardsSummary = null,
  adsStatus = null,
  streak = null,
  tmBalance = 0,
  recentPayouts = [],
  monitoringTasks = [],
  serverOffsetMs = 0,
  animationsEnabled = true,
  onNavigateTasks,
  onNavigateMonitoring,
  onNavigatePayout,
  onNavigateRewards,
  onNavigateTMVault,
  onNavigatePromo,
  onOpenXConnect,
  onOpenTikTokConnect,
  onAdsFallbackRefresh,
  onStreakClaimed,
  onToast,
}) {
  const [nowTick, setNowTick] = useState(0);
  const [copied, setCopied] = useState(false);
  const [xPromptDismissed, setXPromptDismissed] = useState(
    () => typeof sessionStorage !== "undefined" && Boolean(sessionStorage.getItem("tm_home_x_dismissed"))
  );
  const [ttPromptDismissed, setTtPromptDismissed] = useState(
    () => typeof sessionStorage !== "undefined" && Boolean(sessionStorage.getItem("tm_home_tt_dismissed"))
  );

  // Tick every second only when there are active monitored tasks
  useEffect(() => {
    if (!monitoringTasks.length) return;
    const id = setInterval(() => setNowTick((t) => t + 1), 1000);
    return () => clearInterval(id);
  }, [monitoringTasks.length]);

  const topMonitored = useMemo(
    () => monitoringTasks.slice(0, 3),
    [monitoringTasks]
  );

  if (loading && !user) {
    return <HomeSkeleton />;
  }

  const balance = Number(user?.balance || 0);
  const totalEarned = Number(user?.total_earned || 0);
  const tasksDoneCount = Number(user?.tasks_completed_count || 0);
  const creditedRefsCount = Number(referrals?.credited_referrals ?? 0);
  const refReward = Number(settings?.ref_reward || 0.05);
  const refCondition = (settings?.ref_condition || "BOTH").toUpperCase();
  const refConditionText =
    CONDITION_LABELS[refCondition] || CONDITION_LABELS.BOTH;
  const refLink = referrals?.ref_link || "";

  const unclaimedCount = Number(rewardsSummary?.unclaimed_count || 0);
  const activeCommPct = Number(rewardsSummary?.active_commission_percent || 0);
  const rankDisplay = rewardsSummary?.rank
    ? `#${rewardsSummary.rank}`
    : activeCommPct > 0
    ? `${activeCommPct.toFixed(0)}%`
    : "Live";

  const handleCopyRef = async () => {
    if (!refLink) return;
    const ok = await copyToClipboard(refLink);
    if (ok) {
      haptic("success");
      setCopied(true);
      onToast?.({
        type: "success",
        title: "Referral Link Copied",
        message: "Share with friends to earn instant USDT bonuses.",
      });
      setTimeout(() => setCopied(false), 2000);
    }
  };

  const handleInviteShare = () => {
    if (!refLink) return;
    haptic("light");
    const shareText = encodeURIComponent(
      `Earn free USDT (BEP-20) on Task Mine by completing quick channel tasks! Join with my link:`
    );
    openTelegramLink(
      `https://t.me/share/url?url=${encodeURIComponent(refLink)}&text=${shareText}`
    );
  };

  const botUrl = settings?.bot_username
    ? `https://t.me/${settings.bot_username}`
    : null;
  const ecosystemItems = [
    {
      label: "Task Mine Official",
      url: botUrl,
      icon: Sparkles,
      accent: "text-mint",
    },
    {
      label: "Task Alerts",
      url: settings?.task_channel_url,
      icon: Bell,
      accent: "text-gold",
    },
    {
      label: "Live Payouts",
      url: settings?.payout_channel_url,
      icon: Trophy,
      accent: "text-emerald-300",
    },
  ].filter((item) => Boolean(item.url));

  // Duplicate payout items for seamless infinite marquee
  const tickerItems =
    recentPayouts.length > 0 ? [...recentPayouts, ...recentPayouts] : [];

  const showXPrompt =
    settings?.x_tasks_enabled !== false && !xAccount && !xPromptDismissed;
  const showTikTokPrompt =
    settings?.tt_tasks_enabled !== false && !tiktokAccount && !ttPromptDismissed;

  return (
    <div className="space-y-4">
      {/* 1. 3D Hero Balance & Vault Card */}
      <motion.section
        initial={animationsEnabled ? { opacity: 0, y: 10 } : false}
        animate={{ opacity: 1, y: 0 }}
        className="tm-hero-gradient p-5"
      >
        <div className="pointer-events-none absolute -top-14 -right-10 w-44 h-44 rounded-full bg-mint/20 blur-3xl" />
        <div className="pointer-events-none absolute -bottom-12 -left-10 w-36 h-36 rounded-full bg-gold/12 blur-2xl" />

        <div className="relative z-10">
          <div className="flex items-center justify-between gap-2">
            <span className="inline-flex items-center gap-1.5 text-[11px] font-bold text-emerald-200/85 uppercase tracking-wider">
              <span className="w-1.5 h-1.5 rounded-full bg-mint shadow-[0_0_8px_rgba(52,211,153,0.9)]" />
              <span>Available Vault Balance</span>
            </span>
            <span className="inline-flex items-center gap-1 px-2.5 py-1 rounded-full bg-[#0B1215]/75 border border-emerald-400/25 text-[11px] font-semibold text-emerald-100 shadow-inner">
              <Clock className="w-3 h-3 text-mint" />
              <span>{monitoringTasks.length} Active</span>
            </span>
          </div>

          <div className="mt-3 flex items-center justify-between gap-3">
            <div className="min-w-0 flex-1">
              <div className="flex items-baseline gap-1.5 flex-wrap">
                <RollingNumber
                  value={balance}
                  decimals={4}
                  prefix="$"
                  animate={animationsEnabled}
                  className="text-[36px] leading-none font-extrabold tracking-tight text-white tabular-nums drop-shadow-[0_4px_16px_rgba(52,211,153,0.28)]"
                />
                <span className="text-sm font-extrabold text-mint tracking-wide">
                  USDT
                </span>
              </div>

              <div className="mt-3 flex items-center gap-2 flex-wrap">
                <div className="inline-flex items-center gap-1.5 px-3 py-1 rounded-full bg-[#0B1215]/60 border border-emerald-400/25 text-xs backdrop-blur-md">
                  <Sparkles className="w-3.5 h-3.5 text-gold shrink-0" />
                  <span className="text-slate-300">Earned:</span>
                  <span className="font-mono font-bold text-emerald-200 tabular-nums">
                    ${formatUsdt(totalEarned, 4)}
                  </span>
                </div>

                <button
                  type="button"
                  onClick={() => {
                    haptic("light");
                    onNavigateTMVault?.();
                  }}
                  className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full bg-[#0B1215]/75 border border-gold/40 hover:border-gold/70 text-xs backdrop-blur-md shadow-[0_0_16px_rgba(243,186,47,0.18)] active:scale-95 transition-all"
                >
                  <Icon3D
                    name="tm-token"
                    alt="TM Token"
                    glow="gold"
                    className="w-4 h-4 shrink-0"
                  />
                  <span className="font-mono font-extrabold text-gold tabular-nums">
                    {Number(
                      tmBalance ?? streak?.tm_balance ?? user?.tm_balance ?? 0
                    ).toLocaleString(undefined, { maximumFractionDigits: 2 })}{" "}
                    TM
                  </span>
                </button>

                <button
                  type="button"
                  onClick={() => {
                    haptic("light");
                    onNavigatePromo?.();
                  }}
                  className="inline-flex items-center gap-1 px-2.5 py-1 rounded-full bg-emeraldBrand/20 border border-mint/40 hover:border-mint/70 text-[11px] font-extrabold text-mint active:scale-95 transition-all"
                >
                  <span>🎁 Redeem Code</span>
                </button>

                {user?.boost_active && Number(user?.boost_pct || 0) > 0 && (
                  <button
                    type="button"
                    onClick={() => {
                      haptic("light");
                      onNavigateTMVault?.();
                    }}
                    className="inline-flex items-center gap-1 px-2.5 py-1 rounded-full bg-gold/20 border border-gold/55 text-[11px] font-extrabold text-gold shadow-[0_0_16px_rgba(243,186,47,0.3)] active:scale-95 transition-all"
                  >
                    <span>⚡ +{Number(user.boost_pct)}% Boost Active</span>
                  </button>
                )}
              </div>
            </div>

            <div className="relative shrink-0 flex items-center justify-center">
              <div className="pointer-events-none absolute inset-0 rounded-full bg-radial bg-mint/25 blur-xl scale-110" />
              <Icon3D
                name="crystal-hero"
                alt="Task Mine Vault"
                float
                className="relative z-10 w-24 h-24"
              />
            </div>
          </div>

          <div className="mt-5 grid grid-cols-2 gap-3">
            <button
              type="button"
              onClick={() => {
                haptic("medium");
                onNavigateTasks?.();
              }}
              className="tm-btn-3d-emerald py-3 px-4 text-sm flex items-center justify-center gap-2"
            >
              <Rocket className="w-4 h-4" />
              <span>Earn Tasks</span>
            </button>
            <button
              type="button"
              onClick={() => {
                haptic("light");
                onNavigatePayout?.();
              }}
              className="tm-btn-3d-gold py-3 px-4 text-sm flex items-center justify-center gap-2"
            >
              <Wallet className="w-4 h-4" />
              <span>Withdraw</span>
            </button>
          </div>
        </div>
      </motion.section>

      {/* 1.5 4-Column Frosted Glass Stats Capsule */}
      <section className="tm-glass-card p-2.5 grid grid-cols-4 divide-x divide-white/10">
        <div className="px-1.5 text-center space-y-0.5">
          <div className="inline-flex items-center justify-center w-6 h-6 rounded-lg bg-emeraldBrand/20 border border-mint/30 text-mint mx-auto">
            <CheckCircle2 className="w-3.5 h-3.5" />
          </div>
          <p className="font-mono text-xs font-extrabold text-white tabular-nums">
            {tasksDoneCount}
          </p>
          <p className="text-[9px] font-semibold uppercase tracking-wide text-slate-400 truncate">
            Tasks Done
          </p>
        </div>

        <div className="px-1.5 text-center space-y-0.5">
          <div className="inline-flex items-center justify-center w-6 h-6 rounded-lg bg-gold/15 border border-gold/30 text-gold mx-auto">
            <Users className="w-3.5 h-3.5" />
          </div>
          <p className="font-mono text-xs font-extrabold text-white tabular-nums">
            {creditedRefsCount}
          </p>
          <p className="text-[9px] font-semibold uppercase tracking-wide text-slate-400 truncate">
            Referrals
          </p>
        </div>

        <div className="px-1.5 text-center space-y-0.5">
          <div className="inline-flex items-center justify-center w-6 h-6 rounded-lg bg-emeraldBrand/20 border border-emerald-400/30 text-emerald-300 mx-auto">
            <Sparkles className="w-3.5 h-3.5" />
          </div>
          <p className="font-mono text-xs font-extrabold text-mint tabular-nums truncate">
            ${formatUsdt(totalEarned, 2)}
          </p>
          <p className="text-[9px] font-semibold uppercase tracking-wide text-slate-400 truncate">
            Earned
          </p>
        </div>

        <div className="px-1.5 text-center space-y-0.5">
          <div className="inline-flex items-center justify-center w-6 h-6 rounded-lg bg-gold/15 border border-gold/35 text-gold mx-auto">
            <Trophy className="w-3.5 h-3.5" />
          </div>
          <p className="font-mono text-xs font-extrabold text-gold tabular-nums truncate">
            {rankDisplay}
          </p>
          <p className="text-[9px] font-semibold uppercase tracking-wide text-slate-400 truncate">
            Rank
          </p>
        </div>
      </section>

      {/* Daily Streak & TM Token Check-In Card */}
      <DailyStreakCard
        streak={streak}
        onStreakClaimed={onStreakClaimed}
        onGoToTasks={onNavigateTasks}
        onToast={onToast}
        animationsEnabled={animationsEnabled}
      />

      {/* Watch & Earn Rewarded Video Card (compact) */}
      <WatchEarnCard
        compact
        adsStatus={adsStatus}
        onFallbackRefresh={onAdsFallbackRefresh}
        onToast={onToast}
      />

      {/* Visual 3D Quick-Start Action Cards */}
      <section className="space-y-2.5">
        <button
          type="button"
          onClick={() => {
            haptic("light");
            onNavigateTasks?.();
          }}
          className="w-full tm-glass-card p-3 flex items-center justify-between gap-3 text-left hover:border-mint/40 active:scale-[0.99] transition-all"
        >
          <div className="flex items-center gap-3 min-w-0">
            <Icon3D
              name="tasks-clipboard"
              alt="Complete Social Tasks"
              className="w-11 h-11"
            />
            <div className="min-w-0">
              <p className="text-xs font-extrabold text-white truncate">
                Complete Social Tasks
              </p>
              <p className="text-[11px] text-emerald-200/75 truncate">
                Join Telegram, X &amp; TikTok campaigns for instant USDT
              </p>
            </div>
          </div>
          <span className="w-8 h-8 rounded-full bg-gradient-to-b from-emeraldBrand/35 to-[#0B1215]/90 border border-mint/40 shadow-[inset_0_1px_0_rgba(255,255,255,0.2)] flex items-center justify-center text-mint shrink-0">
            <ArrowRight className="w-4 h-4" />
          </span>
        </button>

        <button
          type="button"
          onClick={() => {
            haptic("light");
            onNavigateRewards?.();
          }}
          className={`w-full tm-glass-card p-3 flex items-center justify-between gap-3 text-left active:scale-[0.99] transition-all ${
            unclaimedCount > 0
              ? "border-gold/45 shadow-[0_0_24px_rgba(243,186,47,0.14)]"
              : "hover:border-mint/40"
          }`}
        >
          <div className="flex items-center gap-3 min-w-0">
            <Icon3D
              name={unclaimedCount > 0 ? "streak-bolt" : "refer-earn"}
              alt="Invite Friends & Earn"
              glow="gold"
              className="w-11 h-11"
            />
            <div className="min-w-0">
              <p className="text-xs font-extrabold text-white truncate">
                {unclaimedCount > 0
                  ? `${unclaimedCount} Reward${unclaimedCount > 1 ? "s" : ""} Ready to Claim!`
                  : "Invite Friends & Earn"}
              </p>
              <p className="text-[11px] text-emerald-200/75 truncate">
                {activeCommPct > 0
                  ? `${activeCommPct.toFixed(0)}% Lifetime Commission Active • Quests & Tiers`
                  : `+$${formatUsdt(refReward, 2)} USDT per friend + Quest milestones`}
              </p>
            </div>
          </div>
          <span className="w-8 h-8 rounded-full bg-gradient-to-b from-gold/30 to-[#0B1215]/90 border border-gold/45 shadow-[inset_0_1px_0_rgba(255,255,255,0.2)] flex items-center justify-center text-gold shrink-0">
            <ArrowRight className="w-4 h-4" />
          </span>
        </button>

        <button
          type="button"
          onClick={() => {
            haptic("light");
            onNavigateRewards?.();
          }}
          className="w-full tm-glass-card p-3 flex items-center justify-between gap-3 text-left hover:border-gold/40 active:scale-[0.99] transition-all"
        >
          <div className="flex items-center gap-3 min-w-0">
            <Icon3D
              name="trophy-3d"
              alt="Global Leaderboard"
              glow="gold"
              className="w-11 h-11"
            />
            <div className="min-w-0">
              <p className="text-xs font-extrabold text-white truncate">
                Global Leaderboard
              </p>
              <p className="text-[11px] text-emerald-200/75 truncate">
                Climb Top Earners, Top Taskers &amp; Top Referrers ranks
              </p>
            </div>
          </div>
          <span className="w-8 h-8 rounded-full bg-gradient-to-b from-emeraldBrand/35 to-[#0B1215]/90 border border-mint/40 shadow-[inset_0_1px_0_rgba(255,255,255,0.2)] flex items-center justify-center text-mint shrink-0">
            <ArrowRight className="w-4 h-4" />
          </span>
        </button>
      </section>

      {/* Dismissible Connect X Prompt */}
      {showXPrompt && (
        <div className="tm-glass-card p-3.5 border-emerald-400/25 flex items-center justify-between gap-2.5">
          <button
            type="button"
            onClick={() => {
              haptic("light");
              onOpenXConnect?.();
            }}
            className="flex items-center gap-2.5 min-w-0 flex-1 text-left"
          >
            <Icon3D name="x-3d" alt="X" className="w-10 h-10" />
            <div className="min-w-0">
              <p className="text-xs font-bold text-white truncate">
                Connect X to unlock extra USDT tasks &rarr;
              </p>
              <p className="text-[10px] text-emerald-200/75 truncate">
                Follow, Retweet &amp; Reply campaigns with 1-tap auto-verify
              </p>
            </div>
          </button>
          <button
            type="button"
            aria-label="Dismiss X prompt"
            onClick={() => {
              haptic("light");
              setXPromptDismissed(true);
              sessionStorage.setItem("tm_home_x_dismissed", "1");
            }}
            className="p-1 text-slate-400 hover:text-slate-200 shrink-0"
          >
            <X className="w-4 h-4" />
          </button>
        </div>
      )}

      {/* Dismissible Connect TikTok Prompt */}
      {showTikTokPrompt && (
        <div className="tm-glass-card p-3.5 border-emerald-400/25 flex items-center justify-between gap-2.5">
          <button
            type="button"
            onClick={() => {
              haptic("light");
              onOpenTikTokConnect?.();
            }}
            className="flex items-center gap-2.5 min-w-0 flex-1 text-left"
          >
            <Icon3D name="tiktok-3d" alt="TikTok" className="w-10 h-10" />
            <div className="min-w-0">
              <p className="text-xs font-bold text-white truncate">
                Connect TikTok to unlock USDT tasks &rarr;
              </p>
              <p className="text-[10px] text-emerald-200/75 truncate">
                Follow, Comment &amp; Like campaigns with 1-tap auto-verify
              </p>
            </div>
          </button>
          <button
            type="button"
            aria-label="Dismiss TikTok prompt"
            onClick={() => {
              haptic("light");
              setTtPromptDismissed(true);
              sessionStorage.setItem("tm_home_tt_dismissed", "1");
            }}
            className="p-1 text-slate-400 hover:text-slate-200 shrink-0"
          >
            <X className="w-4 h-4" />
          </button>
        </div>
      )}

      {/* 2. Live Payouts Ticker */}
      {tickerItems.length > 0 && (
        <section className="tm-glass-card overflow-hidden py-2.5">
          <div className="tm-marquee-track gap-2.5 px-2.5">
            {tickerItems.map((p, idx) => (
              <div
                key={`${p.id || idx}-${idx}`}
                className="inline-flex items-center gap-2 px-3 py-1.5 rounded-full bg-[#0B1215]/85 border border-emerald-400/20 text-xs shrink-0"
              >
                <span className="w-2 h-2 rounded-full bg-mint shadow-[0_0_8px_rgba(52,211,153,0.9)] shrink-0" />
                <span className="font-semibold text-slate-200">
                  {p.masked_user}
                </span>
                <span className="text-slate-400">received</span>
                <span className="font-mono font-bold text-gold">
                  ${formatUsdt(p.amount, 2)} USDT
                </span>
              </div>
            ))}
          </div>
        </section>
      )}

      {/* 3. Active Monitoring Strip */}
      <section className="tm-glass-card p-4">
        <div className="flex items-center justify-between mb-3">
          <div className="flex items-center gap-2">
            <Icon3D
              name="verified-shield"
              alt="Protected"
              className="w-7 h-7"
            />
            <h2 className="text-sm font-bold text-white">Active Monitoring</h2>
          </div>
          {monitoringTasks.length > 0 && (
            <button
              type="button"
              onClick={() => {
                haptic("light");
                onNavigateMonitoring?.();
              }}
              className="text-xs font-semibold text-mint hover:text-emerald-300 flex items-center gap-1"
            >
              <span>View All</span>
              <ArrowRight className="w-3.5 h-3.5" />
            </button>
          )}
        </div>

        {topMonitored.length === 0 ? (
          <div className="p-3.5 rounded-xl bg-[#0B1215]/70 border border-white/5 text-center">
            <p className="text-xs text-slate-400">
              No channels currently under stay monitoring. Complete a task to
              start earning USDT!
            </p>
          </div>
        ) : (
          <div className="space-y-2.5" data-tick={nowTick}>
            {topMonitored.map((item) => {
              const plat = (item.platform || "telegram").toLowerCase();
              const cd = getCountdownState(
                item.expires_at,
                item.stay_hours,
                serverOffsetMs
              );
              return (
                <div
                  key={item.user_task_id}
                  onClick={() => {
                    haptic("light");
                    onNavigateMonitoring?.();
                  }}
                  className="p-3 rounded-xl bg-[#0B1215]/75 border border-emerald-400/15 cursor-pointer hover:border-emerald-400/35 transition-colors"
                >
                  <div className="flex items-center justify-between gap-2 mb-1.5">
                    <div className="flex items-center gap-2 min-w-0">
                      {plat === "tiktok" ? (
                        <Icon3D name="tiktok-3d" alt="TikTok" className="w-7 h-7" />
                      ) : plat === "twitter" ? (
                        <Icon3D name="x-3d" alt="X" className="w-7 h-7" />
                      ) : (
                        <Icon3D name="telegram-3d" alt="Telegram" className="w-7 h-7" />
                      )}
                      <p className="text-xs font-bold text-slate-100 truncate">
                        {item.title}
                      </p>
                    </div>
                    <span className="font-mono text-xs font-bold text-mint shrink-0">
                      {cd.formatted}
                    </span>
                  </div>
                  <div className="w-full h-1.5 rounded-full bg-white/10 overflow-hidden">
                    <div
                      className="h-full rounded-full bg-gradient-to-r from-emeraldBrand to-mint transition-all duration-500"
                      style={{ width: `${cd.progressPct}%` }}
                    />
                  </div>
                </div>
              );
            })}
          </div>
        )}
      </section>

      {/* 4. Quick Referral Promo Card */}
      <section className="tm-glass-card p-4 relative overflow-hidden">
        <div className="pointer-events-none absolute -top-8 -right-8 w-24 h-24 rounded-full bg-gold/12 blur-xl" />
        <div className="flex items-start justify-between gap-3 mb-2.5">
          <div className="flex items-center gap-2.5">
            <Icon3D
              name="refer-earn"
              alt="Refer & Earn"
              glow="gold"
              className="w-11 h-11"
            />
            <div>
              <h2 className="text-sm font-bold text-white">Refer &amp; Earn</h2>
              <p className="text-xs font-bold text-mint font-mono">
                +${formatUsdt(refReward, 2)} USDT per friend
              </p>
            </div>
          </div>
          <span className="px-2.5 py-0.5 rounded-full bg-emeraldBrand/15 border border-emerald-400/25 text-[11px] font-mono font-semibold text-emerald-200">
            {referrals?.credited_referrals ?? 0} Credited
          </span>
        </div>

        <p className="text-xs text-slate-400 leading-relaxed mb-3.5">
          {refConditionText}
        </p>

        <div className="grid grid-cols-2 gap-2.5">
          <button
            type="button"
            onClick={handleCopyRef}
            className="py-2.5 px-3 rounded-full bg-[#0B1215]/85 border border-emerald-400/25 hover:border-mint/45 text-xs font-bold text-slate-100 flex items-center justify-center gap-1.5 active:scale-95 transition-all"
          >
            {copied ? (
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
            onClick={handleInviteShare}
            className="tm-btn-3d-emerald py-2.5 px-3 text-xs flex items-center justify-center gap-1.5"
          >
            <Send className="w-3.5 h-3.5" />
            <span>Invite</span>
          </button>
        </div>
      </section>

      {/* 5. Official Ecosystem Strip */}
      {ecosystemItems.length > 0 && (
        <section className="space-y-2">
          <p className="text-[11px] font-semibold uppercase tracking-wider text-slate-400 px-1">
            Official Ecosystem
          </p>
          <div className="grid grid-cols-3 gap-2">
            {ecosystemItems.map((item) => {
              const Icon = item.icon;
              return (
                <button
                  key={item.label}
                  type="button"
                  onClick={() => {
                    haptic("light");
                    openTelegramLink(item.url);
                  }}
                  className="tm-glass-card p-3 flex flex-col items-start gap-2 hover:border-emerald-400/35 active:scale-95 transition-all text-left"
                >
                  <div className="w-full flex items-center justify-between">
                    <Icon className={`w-4 h-4 ${item.accent}`} />
                    <ArrowUpRight className="w-3.5 h-3.5 text-slate-500" />
                  </div>
                  <span className="text-[11px] font-bold text-slate-200 leading-tight">
                    {item.label}
                  </span>
                </button>
              );
            })}
          </div>
        </section>
      )}
    </div>
  );
}
