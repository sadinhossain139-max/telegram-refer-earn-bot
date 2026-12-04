import { useState } from "react";
import { motion } from "framer-motion";
import {
  AlertTriangle,
  ArrowUpRight,
  Bell,
  Bot,
  Check,
  Copy,
  Gift,
  Loader2,
  Monitor,
  Moon,
  Radio,
  RefreshCw,
  Send,
  ShieldAlert,
  ShieldCheck,
  Sliders,
  Sparkles,
  Sun,
  Trophy,
  Users,
  Vibrate,
} from "lucide-react";
import { useTheme } from "../context/ThemeContext";
import { api } from "../lib/api";
import {
  copyToClipboard,
  getTelegramWebApp,
  haptic,
  openTelegramLink,
  setHapticsEnabled,
} from "../lib/tg";
import { formatShortDate, formatUsdt } from "../lib/time";
import { RollingNumber } from "../components/RollingNumber";
import { TikTokLogo } from "../components/BrandIcons";
import { Icon3D } from "../components/Icon3D";
import { AccountHealthCard } from "../components/AccountHealthCard";
import { NotificationPrefsCard } from "../components/NotificationPrefsCard";
import { XBrandIcon } from "../components/XConnectModal";

const RULE_BADGES = {
  JOIN_ONLY: "Join Required",
  TASK_ONLY: "1 Task Required",
  BOTH: "Join + 1 Task",
};

function formatRelativeAgo(iso) {
  if (!iso) return "Just now";
  const ms = Date.parse(iso);
  if (!Number.isFinite(ms)) return "Just now";
  const diffSec = Math.max(0, Math.floor((Date.now() - ms) / 1000));
  if (diffSec < 60) return "Just now";
  const mins = Math.floor(diffSec / 60);
  if (mins < 60) return `${mins}m ago`;
  const hrs = Math.floor(mins / 60);
  if (hrs < 24) return `${hrs}h ago`;
  const days = Math.floor(hrs / 24);
  return `${days}d ago`;
}

function formatNextSyncRemaining(nextSyncIso) {
  if (!nextSyncIso) return "Synced recently";
  const ms = Date.parse(nextSyncIso);
  if (!Number.isFinite(ms)) return "Synced recently";
  const remSec = Math.max(0, Math.floor((ms - Date.now()) / 1000));
  if (remSec <= 0) return "Ready to sync";
  const days = Math.floor(remSec / 86400);
  const hours = Math.floor((remSec % 86400) / 3600);
  if (days > 0) return `Next sync in ${days}d ${hours}h`;
  const mins = Math.max(1, Math.floor((remSec % 3600) / 60));
  return hours > 0 ? `Next sync in ${hours}h ${mins}m` : `Next sync in ${mins}m`;
}

export function ProfilePage({
  user,
  settings,
  referrals,
  xAccount,
  tiktokAccount = null,
  commissionEarned = 0,
  preferences,
  onPreferencesChange,
  notificationPrefs = { commission: true, tasks: true, streak: true },
  onNotificationPrefsChange,
  streakReminderTime = "19:30",
  onRecheckForceJoin,
  onOpenXConnect,
  onXAccountUpdated,
  onOpenTikTokConnect,
  onTikTokAccountUpdated,
  onNavigateRewardsTiers,
  onToast,
  animationsEnabled = true,
}) {
  const [copiedId, setCopiedId] = useState(false);
  const [copiedRef, setCopiedRef] = useState(false);
  const [recheckingFj, setRecheckingFj] = useState(false);
  const [syncingX, setSyncingX] = useState(false);
  const [syncingTikTok, setSyncingTikTok] = useState(false);
  const [avatarFailed, setAvatarFailed] = useState(false);

  const tgUser = getTelegramWebApp()?.initDataUnsafe?.user;
  const photoUrl = !avatarFailed ? tgUser?.photo_url : null;

  const maxWarnings = Math.max(1, Number(settings?.max_warnings_ban || 3));
  const warnings = Math.min(maxWarnings, Number(user?.warnings_count || 0));
  const refReward = Number(settings?.ref_reward || 0.05);
  const refCondition = (settings?.ref_condition || "BOTH").toUpperCase();
  const ruleBadge = RULE_BADGES[refCondition] || RULE_BADGES.BOTH;
  const xTasksEnabled = settings?.x_tasks_enabled !== false;
  const ttTasksEnabled = settings?.tt_tasks_enabled !== false;

  const totalInvited = Number(referrals?.total_referrals ?? 0);
  const verifiedRefs = Number(referrals?.credited_referrals ?? 0);
  const refEarnings = verifiedRefs * refReward;
  const refLink = referrals?.ref_link || "";
  const recentRefs = referrals?.recent || [];

  const handleCopyId = async () => {
    if (!user?.user_id) return;
    const ok = await copyToClipboard(String(user.user_id));
    if (ok) {
      haptic("success");
      setCopiedId(true);
      setTimeout(() => setCopiedId(false), 1600);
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
        message: "Share with friends to earn instant USDT rewards.",
      });
      setTimeout(() => setCopiedRef(false), 1800);
    }
  };

  const handleShareTelegram = () => {
    if (!refLink) return;
    haptic("light");
    const text = encodeURIComponent(
      `Mine free USDT (BEP-20) on Task Mine by joining channels & inviting friends! Start here:`
    );
    openTelegramLink(
      `https://t.me/share/url?url=${encodeURIComponent(refLink)}&text=${text}`
    );
  };

  const handleTogglePref = async (key) => {
    const nextVal = !preferences[key];
    const nextPrefs = { ...preferences, [key]: nextVal };
    if (key === "haptics") {
      setHapticsEnabled(nextVal);
    }
    haptic("selection");
    onPreferencesChange?.(nextPrefs);

    try {
      await api.savePreferences({ [key]: nextVal });
    } catch (_) {
      // Best-effort persistence
    }
  };

  const handleRecheckForceJoin = async () => {
    if (recheckingFj) return;
    setRecheckingFj(true);
    haptic("medium");
    try {
      await onRecheckForceJoin?.();
    } finally {
      setRecheckingFj(false);
    }
  };

  const handleSyncXStats = async () => {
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
          message: `@${res.x_account.x_username} · ${Number(res.x_account.followers_count || 0).toLocaleString()} followers updated.`,
        });
      }
    } catch (err) {
      haptic("error");
      onToast?.({
        type: "error",
        title: "Sync Unavailable",
        message: err?.message || "Could not sync X stats right now.",
      });
    } finally {
      setSyncingX(false);
    }
  };

  const handleSyncTikTokStats = async () => {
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
          message: `@${res.tiktok_account.tt_username} · ${Number(res.tiktok_account.followers_count || 0).toLocaleString()} followers updated.`,
        });
      }
    } catch (err) {
      haptic("error");
      onToast?.({
        type: "error",
        title: "Sync Unavailable",
        message: err?.message || "Could not sync TikTok stats right now.",
      });
    } finally {
      setSyncingTikTok(false);
    }
  };

  const prefRows = [
    {
      key: "haptics",
      label: "Haptic Feedback",
      desc: "Tactile ticks on buttons & claims",
      icon: Vibrate,
    },
    {
      key: "animations",
      label: "Confetti & Rich Animations",
      desc: "Rolling counters & celebration bursts",
      icon: Sparkles,
    },
    {
      key: "toasts",
      label: "Real-Time Toast Alerts",
      desc: "Live pop-up updates for payouts & tasks",
      icon: Bell,
    },
  ];

  const botUrl = settings?.bot_username
    ? `https://t.me/${settings.bot_username}`
    : null;

  const utilityLinks = [
    {
      label: "Open Bot Chat",
      url: botUrl,
      icon: Bot,
      accent: "text-mint",
    },
    {
      label: "Official Channel",
      url: settings?.task_channel_url,
      icon: Radio,
      accent: "text-gold",
    },
    {
      label: "Live Payouts Channel",
      url: settings?.payout_channel_url,
      icon: Trophy,
      accent: "text-emerald-300",
    },
  ].filter((item) => Boolean(item.url));

  const canSyncX = Boolean(
    xAccount &&
      (xAccount.can_sync_now ||
        (xAccount.next_sync_at && Date.parse(xAccount.next_sync_at) <= Date.now()))
  );

  const canSyncTikTok = Boolean(
    tiktokAccount &&
      (tiktokAccount.can_sync_now ||
        (tiktokAccount.next_sync_at &&
          Date.parse(tiktokAccount.next_sync_at) <= Date.now()))
  );

  return (
    <div className="space-y-4">
      {/* 1. Identity & Trust Card */}
      <motion.section
        initial={animationsEnabled ? { opacity: 0, y: 8 } : false}
        animate={{ opacity: 1, y: 0 }}
        className="tm-hero-gradient p-5"
      >
        <div className="relative z-10 flex items-start justify-between gap-3">
          <div className="flex items-center gap-3.5 min-w-0">
            {photoUrl ? (
              <img
                src={photoUrl}
                alt={user?.full_name || "User"}
                onError={() => setAvatarFailed(true)}
                className="w-[52px] h-[52px] rounded-2xl object-cover border border-mint/45 shadow-[0_8px_20px_rgba(38,161,123,0.3)] shrink-0"
              />
            ) : (
              <div className="w-[52px] h-[52px] rounded-2xl bg-gradient-to-br from-emeraldBrand to-mint text-[#05110E] font-extrabold text-xl flex items-center justify-center shrink-0 shadow-emerald-glow">
                {(user?.full_name || "U").slice(0, 1).toUpperCase()}
              </div>
            )}

            <div className="min-w-0">
              <h2 className="text-base font-extrabold text-white truncate">
                {user?.full_name || "Miner"}
              </h2>
              {user?.username && (
                <p className="text-xs text-emerald-300/90 truncate">
                  @{user.username}
                </p>
              )}
              <button
                type="button"
                onClick={handleCopyId}
                className="mt-1 inline-flex items-center gap-1 text-[11px] font-mono text-slate-300/80 hover:text-white"
              >
                <span>ID: {user?.user_id}</span>
                {copiedId ? (
                  <Check className="w-3 h-3 text-mint" />
                ) : (
                  <Copy className="w-3 h-3" />
                )}
              </button>
            </div>
          </div>

          {user?.ip_is_duplicate ? (
            <span className="inline-flex items-center gap-1 px-2.5 py-1 rounded-full bg-gold/15 border border-gold/40 text-[10px] font-bold text-gold shrink-0">
              <ShieldAlert className="w-3.5 h-3.5" />
              <span>Shared Network</span>
            </span>
          ) : (
            <span className="inline-flex items-center gap-1 px-2.5 py-1 rounded-full bg-emeraldBrand/20 border border-mint/40 text-[10px] font-bold text-mint shadow-[0_0_12px_rgba(52,211,153,0.22)] shrink-0">
              <ShieldCheck className="w-3.5 h-3.5" />
              <span>IP Verified</span>
            </span>
          )}
        </div>

        {/* Account Health / Warning Meter */}
        <div className="relative z-10 mt-4 p-3.5 rounded-2xl bg-[#0B1215]/75 backdrop-blur-md border border-white/10">
          <div className="flex items-center justify-between text-xs mb-2">
            <span className="font-semibold text-slate-300 flex items-center gap-2">
              {warnings === 0 ? (
                <Icon3D
                  name="verified-shield"
                  alt="Verified Account Health"
                  className="w-7 h-7 shrink-0"
                />
              ) : (
                <AlertTriangle
                  className={`w-4 h-4 ${
                    warnings >= maxWarnings - 1 ? "text-red-400" : "text-gold"
                  }`}
                />
              )}
              <span>Account Health</span>
            </span>
            <span className="font-mono font-bold text-slate-200">
              {warnings} / {maxWarnings} Warnings
            </span>
          </div>

          <div
            className="grid gap-1.5"
            style={{
              gridTemplateColumns: `repeat(${maxWarnings}, minmax(0, 1fr))`,
            }}
          >
            {Array.from({ length: maxWarnings }).map((_, idx) => {
              const filled = idx < warnings;
              const segColor = !filled
                ? "bg-emeraldBrand/20 border-emerald-400/20"
                : warnings >= maxWarnings - 1
                ? "bg-red-500 border-red-400 shadow-[0_0_10px_rgba(239,68,68,0.5)]"
                : "bg-gold border-amber-300 shadow-[0_0_10px_rgba(243,186,47,0.4)]";
              return (
                <div
                  key={idx}
                  className={`h-2.5 rounded-full border transition-all ${segColor}`}
                />
              );
            })}
          </div>

          <p className="mt-2 text-[11px] text-slate-400">
            {warnings === 0
              ? "Excellent standing — stay in task channels until timers expire."
              : `Warning: reaching ${maxWarnings} early-leave warnings triggers an automatic ban.`}
          </p>
        </div>
      </motion.section>

      {/* 1.25 Account Health & Active Telegram Retention Holds */}
      <AccountHealthCard />

      {/* 1.5 Connected X (Twitter) Account Card */}
      {xTasksEnabled && (
        <section className="tm-glass-card p-4">
          {!xAccount ? (
            <div className="space-y-3">
              <div className="flex items-center gap-3">
                <Icon3D name="x-3d" alt="X Account" className="w-11 h-11" />
                <div className="min-w-0">
                  <h3 className="text-sm font-bold text-white">
                    X (Twitter) Account
                  </h3>
                  <p className="text-xs text-slate-400 leading-snug">
                    Connect your X account to unlock Follow, Retweet &amp; Reply USDT tasks.
                  </p>
                </div>
              </div>

              <button
                type="button"
                onClick={() => {
                  haptic("medium");
                  onOpenXConnect?.();
                }}
                className="w-full tm-btn-3d-emerald py-2.5 px-4 text-xs flex items-center justify-center gap-2"
              >
                <XBrandIcon className="w-3.5 h-3.5" />
                <span>Connect X Account</span>
              </button>
            </div>
          ) : (
            <div className="space-y-3">
              <div className="flex items-center justify-between gap-2">
                <div className="flex items-center gap-2.5 min-w-0">
                  <Icon3D name="x-3d" alt="Connected X" className="w-10 h-10" />
                  <div className="min-w-0">
                    <p className="text-sm font-extrabold text-white truncate">
                      @{xAccount.x_username}
                    </p>
                    <p className="text-[11px] text-slate-400 truncate">
                      {xAccount.display_name || "Connected X Profile"}
                    </p>
                  </div>
                </div>
                <span className="inline-flex items-center gap-1 px-2.5 py-0.5 rounded-full bg-emeraldBrand/20 border border-mint/40 text-[10px] font-bold text-mint shadow-[0_0_12px_rgba(52,211,153,0.2)] shrink-0">
                  <ShieldCheck className="w-3 h-3" />
                  <span>Verified</span>
                </span>
              </div>

              <div className="grid grid-cols-3 gap-2">
                <div className="p-2.5 rounded-xl bg-[#0B1215]/80 border border-white/5 text-center">
                  <p className="text-[10px] text-slate-400">Followers</p>
                  <RollingNumber
                    value={Number(xAccount.followers_count || 0)}
                    decimals={0}
                    prefix=""
                    animate={animationsEnabled}
                    className="block text-sm font-extrabold text-white mt-0.5"
                  />
                </div>
                <div className="p-2.5 rounded-xl bg-[#0B1215]/80 border border-white/5 text-center">
                  <p className="text-[10px] text-slate-400">Account Age</p>
                  <p className="font-mono text-xs font-extrabold text-gold mt-1">
                    {Number(xAccount.account_age_days || 0)} Days
                  </p>
                </div>
                <div className="p-2.5 rounded-xl bg-[#0B1215]/80 border border-white/5 text-center">
                  <p className="text-[10px] text-slate-400">Last Synced</p>
                  <p className="font-mono text-xs font-bold text-emerald-200 mt-1">
                    {formatRelativeAgo(xAccount.last_synced_at)}
                  </p>
                </div>
              </div>

              {canSyncX ? (
                <button
                  type="button"
                  disabled={syncingX}
                  onClick={handleSyncXStats}
                  className="w-full tm-btn-3d-emerald py-2.5 px-3 text-xs flex items-center justify-center gap-1.5 disabled:opacity-60"
                >
                  {syncingX ? (
                    <>
                      <Loader2 className="w-3.5 h-3.5 animate-spin" />
                      <span>Syncing X Stats...</span>
                    </>
                  ) : (
                    <>
                      <RefreshCw className="w-3.5 h-3.5" />
                      <span>Sync X Stats</span>
                    </>
                  )}
                </button>
              ) : (
                <div className="w-full py-2 px-3 rounded-full bg-white/5 border border-white/10 text-[11px] font-semibold text-slate-400 text-center">
                  {formatNextSyncRemaining(xAccount.next_sync_at)}
                </div>
              )}
            </div>
          )}
        </section>
      )}

      {/* 1.6 Connected TikTok Account Card */}
      {ttTasksEnabled && (
        <section className="tm-glass-card p-4">
          {!tiktokAccount ? (
            <div className="space-y-3">
              <div className="flex items-center gap-3">
                <Icon3D name="tiktok-3d" alt="TikTok Account" className="w-11 h-11" />
                <div className="min-w-0">
                  <h3 className="text-sm font-bold text-white">
                    TikTok Account
                  </h3>
                  <p className="text-xs text-slate-400 leading-snug">
                    Connect your TikTok to unlock Follow, Comment &amp; Like USDT tasks
                  </p>
                </div>
              </div>

              <button
                type="button"
                onClick={() => {
                  haptic("medium");
                  onOpenTikTokConnect?.();
                }}
                className="w-full tm-btn-3d-emerald py-2.5 px-4 text-xs flex items-center justify-center gap-2"
              >
                <TikTokLogo className="w-4 h-4" />
                <span>Connect TikTok</span>
              </button>
            </div>
          ) : (
            <div className="space-y-3">
              <div className="flex items-center justify-between gap-2">
                <div className="flex items-center gap-2.5 min-w-0">
                  <Icon3D name="tiktok-3d" alt="Connected TikTok" className="w-10 h-10" />
                  <div className="min-w-0">
                    <p className="text-sm font-extrabold text-white truncate">
                      @{tiktokAccount.tt_username}
                    </p>
                    <p className="text-[11px] text-slate-400 truncate">
                      {tiktokAccount.display_name || "Connected TikTok Profile"}
                    </p>
                  </div>
                </div>
                <span className="inline-flex items-center gap-1 px-2.5 py-0.5 rounded-full bg-emeraldBrand/20 border border-mint/40 text-[10px] font-bold text-mint shadow-[0_0_12px_rgba(52,211,153,0.2)] shrink-0">
                  <ShieldCheck className="w-3 h-3" />
                  <span>Verified</span>
                </span>
              </div>

              <div className="grid grid-cols-2 gap-2">
                <div className="p-2.5 rounded-xl bg-[#0B1215]/80 border border-white/5 text-center">
                  <p className="text-[10px] text-slate-400">Followers</p>
                  <RollingNumber
                    value={Number(tiktokAccount.followers_count || 0)}
                    decimals={0}
                    prefix=""
                    animate={animationsEnabled}
                    className="block text-sm font-extrabold text-white mt-0.5"
                  />
                </div>
                <div className="p-2.5 rounded-xl bg-[#0B1215]/80 border border-white/5 text-center">
                  <p className="text-[10px] text-slate-400">Total Likes</p>
                  <RollingNumber
                    value={Number(tiktokAccount.likes_count || 0)}
                    decimals={0}
                    prefix=""
                    animate={animationsEnabled}
                    className="block text-sm font-extrabold text-gold mt-0.5"
                  />
                </div>
                <div className="p-2.5 rounded-xl bg-[#0B1215]/80 border border-white/5 text-center">
                  <p className="text-[10px] text-slate-400">Videos</p>
                  <p className="font-mono text-xs font-extrabold text-white mt-1">
                    {Number(tiktokAccount.video_count || 0).toLocaleString()}
                  </p>
                </div>
                <div className="p-2.5 rounded-xl bg-[#0B1215]/80 border border-white/5 text-center">
                  <p className="text-[10px] text-slate-400">Last Synced</p>
                  <p className="font-mono text-xs font-bold text-emerald-200 mt-1">
                    {formatRelativeAgo(tiktokAccount.last_synced_at)}
                  </p>
                </div>
              </div>

              {canSyncTikTok ? (
                <button
                  type="button"
                  disabled={syncingTikTok}
                  onClick={handleSyncTikTokStats}
                  className="w-full tm-btn-3d-emerald py-2.5 px-3 text-xs flex items-center justify-center gap-1.5 disabled:opacity-60"
                >
                  {syncingTikTok ? (
                    <>
                      <Loader2 className="w-3.5 h-3.5 animate-spin" />
                      <span>Syncing TikTok Stats...</span>
                    </>
                  ) : (
                    <>
                      <RefreshCw className="w-3.5 h-3.5" />
                      <span>Sync TikTok Stats</span>
                    </>
                  )}
                </button>
              ) : (
                <div className="w-full py-2 px-3 rounded-full bg-white/5 border border-white/10 text-[11px] font-semibold text-slate-400 text-center">
                  {formatNextSyncRemaining(tiktokAccount.next_sync_at)}
                </div>
              )}
            </div>
          )}
        </section>
      )}

      {/* 2. Referral Hub */}
      <section className="tm-glass-card p-4 space-y-3.5">
        <div className="flex items-center justify-between gap-2">
          <div className="flex items-center gap-2">
            <Icon3D
              name="refer-earn"
              alt="Referral Hub"
              glow="gold"
              className="w-8 h-8"
            />
            <h3 className="text-sm font-bold text-white">Referral Hub</h3>
          </div>
          <span className="px-2.5 py-0.5 rounded-full bg-gold/15 border border-gold/30 text-[10px] font-bold text-gold">
            {ruleBadge}
          </span>
        </div>

        {/* Stats Grid */}
        <div className="grid grid-cols-2 gap-2">
          <div className="p-2.5 rounded-xl bg-[#0B1215]/80 border border-white/5 text-center">
            <p className="text-[10px] text-slate-400">Total Invited</p>
            <p className="font-mono text-sm font-extrabold text-white mt-0.5">
              {totalInvited}
            </p>
          </div>
          <div className="p-2.5 rounded-xl bg-[#0B1215]/80 border border-white/5 text-center">
            <p className="text-[10px] text-slate-400">Verified</p>
            <p className="font-mono text-sm font-extrabold text-mint mt-0.5">
              {verifiedRefs}
            </p>
          </div>
          <div className="p-2.5 rounded-xl bg-[#0B1215]/80 border border-white/5 text-center">
            <p className="text-[10px] text-slate-400">Ref Bonus</p>
            <p className="font-mono text-sm font-extrabold text-gold mt-0.5">
              ${formatUsdt(refEarnings, 2)}
            </p>
          </div>
          <div className="p-2.5 rounded-xl bg-[#0B1215]/80 border border-gold/20 text-center">
            <p className="text-[10px] text-slate-400">Commission Earned</p>
            <p className="font-mono text-sm font-extrabold text-gold mt-0.5">
              ${Number(commissionEarned || 0).toFixed(4)}
            </p>
          </div>
        </div>

        <button
          type="button"
          onClick={() => {
            haptic("light");
            onNavigateRewardsTiers?.();
          }}
          className="w-full py-2.5 px-3 rounded-full bg-emeraldBrand/15 border border-mint/35 hover:bg-emeraldBrand/25 text-xs font-bold text-mint flex items-center justify-center gap-1.5 active:scale-[0.98] transition-all"
        >
          <Trophy className="w-3.5 h-3.5 text-gold" />
          <span>View Tiers &amp; Rank &rarr;</span>
        </button>

        {/* Referral Link Box */}
        <div className="p-3 rounded-2xl bg-[#0B1215]/85 border border-emerald-400/20 space-y-2.5">
          <p className="text-[11px] font-mono text-emerald-200/90 truncate">
            {refLink || "Loading referral link..."}
          </p>
          <div className="grid grid-cols-2 gap-2">
            <button
              type="button"
              onClick={handleCopyRef}
              className="py-2 px-3 rounded-full bg-[#111C21] border border-emerald-400/25 text-xs font-bold text-slate-100 flex items-center justify-center gap-1.5 active:scale-95 transition-transform"
            >
              {copiedRef ? (
                <>
                  <Check className="w-3.5 h-3.5 text-mint" />
                  <span className="text-mint">Copied!</span>
                </>
              ) : (
                <>
                  <Copy className="w-3.5 h-3.5 text-emerald-300" />
                  <span>Copy</span>
                </>
              )}
            </button>
            <button
              type="button"
              onClick={handleShareTelegram}
              className="tm-btn-3d-emerald py-2 px-3 text-xs flex items-center justify-center gap-1.5"
            >
              <Send className="w-3.5 h-3.5" />
              <span>Share to Telegram</span>
            </button>
          </div>
        </div>

        {/* Invited Friends List */}
        <div>
          <p className="text-[11px] font-semibold uppercase tracking-wider text-slate-400 mb-2">
            Invited Friends
          </p>
          {recentRefs.length === 0 ? (
            <div className="p-4 rounded-xl bg-[#0B1215]/60 border border-white/5 text-center">
              <Gift className="w-5 h-5 text-slate-500 mx-auto mb-1" />
              <p className="text-xs text-slate-400">
                Invite friends to earn +${formatUsdt(refReward, 2)} USDT each!
              </p>
            </div>
          ) : (
            <div className="space-y-2 max-h-60 overflow-y-auto no-scrollbar">
              {recentRefs.map((ref, idx) => {
                let statusLabel = "Pending Task";
                let badgeCls =
                  "bg-white/10 text-slate-300 border-white/15";

                if (ref.status === "Credited") {
                  statusLabel = `Credited +$${formatUsdt(refReward, 2)}`;
                  badgeCls =
                    "bg-emeraldBrand/20 text-mint border-mint/35";
                } else if (ref.status === "Duplicate IP") {
                  statusLabel = "Duplicate IP — Skipped";
                  badgeCls = "bg-gold/15 text-gold border-gold/35";
                }

                return (
                  <div
                    key={`${ref.masked_name}-${idx}`}
                    className="p-2.5 rounded-xl bg-[#0B1215]/80 border border-white/5 flex items-center justify-between gap-2"
                  >
                    <div className="min-w-0">
                      <p className="text-xs font-bold text-slate-200 truncate">
                        {ref.masked_name}
                      </p>
                      <p className="text-[10px] text-slate-500">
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
        </div>
      </section>

      {/* 2.5 Bot Notifications Panel */}
      <NotificationPrefsCard
        notificationPrefs={notificationPrefs}
        onChange={onNotificationPrefsChange}
        onToast={onToast}
        reminderTime={streakReminderTime}
      />

      {/* 3. Settings Panel */}
      <section className="tm-glass-card p-4 space-y-3">
        <div className="flex items-center gap-2">
          <Sliders className="w-4 h-4 text-mint" />
          <h3 className="text-sm font-bold text-white">Settings &amp; Utilities</h3>
        </div>

        {/* Appearance (System | Light | Dark) */}
        <AppearanceSelector />

        <div className="space-y-2">
          {prefRows.map((row) => {
            const Icon = row.icon;
            const enabled = Boolean(preferences?.[row.key]);
            return (
              <div
                key={row.key}
                className="flex items-center justify-between gap-3 p-3 rounded-xl bg-[#0B1215]/80 border border-white/5"
              >
                <div className="flex items-center gap-2.5 min-w-0">
                  <Icon className="w-4 h-4 text-emerald-300 shrink-0" />
                  <div className="min-w-0">
                    <p className="text-xs font-bold text-slate-100">
                      {row.label}
                    </p>
                    <p className="text-[10px] text-slate-400 truncate">
                      {row.desc}
                    </p>
                  </div>
                </div>
                <button
                  type="button"
                  role="switch"
                  aria-checked={enabled}
                  onClick={() => handleTogglePref(row.key)}
                  className={`relative w-12 h-6 rounded-full transition-colors shrink-0 p-0.5 ${
                    enabled ? "bg-emeraldBrand" : "bg-slate-700"
                  }`}
                >
                  <motion.span
                    layout
                    transition={{ type: "spring", stiffness: 500, damping: 32 }}
                    className={`block w-5 h-5 rounded-full bg-white shadow ${
                      enabled ? "ml-auto" : "mr-auto"
                    }`}
                  />
                </button>
              </div>
            );
          })}
        </div>

        {/* Utility Actions */}
        <div className="pt-2 space-y-2 border-t border-white/10">
          <button
            type="button"
            disabled={recheckingFj}
            onClick={handleRecheckForceJoin}
            className="w-full py-2.5 px-3.5 rounded-xl bg-[#0B1215]/85 border border-emerald-400/20 hover:border-mint/40 text-xs font-bold text-slate-100 flex items-center justify-between active:scale-[0.99] transition-all"
          >
            <span className="inline-flex items-center gap-2">
              {recheckingFj ? (
                <Loader2 className="w-4 h-4 text-mint animate-spin" />
              ) : (
                <RefreshCw className="w-4 h-4 text-mint" />
              )}
              <span>Re-check Force-Join Status</span>
            </span>
            <span className="text-[10px] text-emerald-300/80 font-semibold">
              Verify
            </span>
          </button>

          {utilityLinks.map((item) => {
            const Icon = item.icon;
            return (
              <button
                key={item.label}
                type="button"
                onClick={() => {
                  haptic("light");
                  openTelegramLink(item.url);
                }}
                className="w-full py-2.5 px-3.5 rounded-xl bg-[#0B1215]/85 border border-white/10 hover:border-emerald-400/30 text-xs font-bold text-slate-200 flex items-center justify-between active:scale-[0.99] transition-all"
              >
                <span className="inline-flex items-center gap-2">
                  <Icon className={`w-4 h-4 ${item.accent}`} />
                  <span>{item.label}</span>
                </span>
                <ArrowUpRight className="w-4 h-4 text-slate-500" />
              </button>
            );
          })}
        </div>
      </section>
    </div>
  );
}

function AppearanceSelector() {
  const { mode, resolvedTheme, setThemeMode } = useTheme();
  const options = [
    { id: "system", label: "System", icon: Monitor },
    { id: "light", label: "Light", icon: Sun },
    { id: "dark", label: "Dark", icon: Moon },
  ];

  return (
    <div className="p-3 rounded-xl bg-[#0B1215]/80 border border-white/5 space-y-2.5">
      <div className="flex items-center justify-between gap-2">
        <div>
          <p className="text-xs font-bold text-slate-100">Appearance</p>
          <p className="text-[10px] text-slate-400">
            {mode === "system"
              ? `Synced with Telegram (${resolvedTheme === "light" ? "Light" : "Dark"})`
              : mode === "light"
              ? "Frosted Porcelain Light"
              : "Deep Obsidian Dark"}
          </p>
        </div>
      </div>

      <div
        role="radiogroup"
        aria-label="Appearance Theme"
        className="tm-segmented-bar grid grid-cols-3 gap-1"
      >
        {options.map((opt) => {
          const Icon = opt.icon;
          const active = mode === opt.id;
          return (
            <button
              key={opt.id}
              type="button"
              role="radio"
              aria-checked={active}
              onClick={() => {
                haptic("selection");
                setThemeMode(opt.id);
              }}
              className={`py-2 px-2 rounded-lg text-[11px] font-bold flex items-center justify-center gap-1.5 transition-all ${
                active
                  ? "tm-segmented-active text-white"
                  : "text-slate-400 hover:text-slate-200"
              }`}
            >
              <Icon className="w-3.5 h-3.5 shrink-0" />
              <span>{opt.label}</span>
            </button>
          );
        })}
      </div>
    </div>
  );
}

