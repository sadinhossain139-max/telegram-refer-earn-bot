import { useState } from "react";
import { motion } from "framer-motion";
import {
  ArrowUpRight,
  Bell,
  Bot,
  Check,
  ChevronRight,
  Copy,
  Globe,
  Headphones,
  Instagram,
  Link2,
  Loader2,
  Megaphone,
  Monitor,
  Moon,
  Radio,
  RefreshCw,
  ShieldAlert,
  ShieldCheck,
  Sliders,
  Sparkles,
  Sun,
  Trophy,
  Users,
  Vibrate,
  Youtube,
} from "lucide-react";
import { useTheme } from "../context/ThemeContext";
import { api } from "../lib/api";
import {
  copyToClipboard,
  getTelegramWebApp,
  haptic,
  openExternalLink,
  openTelegramLink,
  setHapticsEnabled,
} from "../lib/tg";
import { TikTokLogo } from "../components/BrandIcons";
import { AccountHealthCard } from "../components/AccountHealthCard";
import { ConnectedAccountsModal } from "../components/ConnectedAccountsModal";
import { Icon3D } from "../components/Icon3D";
import { NotificationPrefsCard } from "../components/NotificationPrefsCard";
import { XBrandIcon } from "../components/XConnectModal";

export function ProfilePage({
  user,
  settings,
  xAccount,
  tiktokAccount = null,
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
  onToast,
  animationsEnabled = true,
}) {
  const [copiedId, setCopiedId] = useState(false);
  const [recheckingFj, setRecheckingFj] = useState(false);
  const [syncingX, setSyncingX] = useState(false);
  const [syncingTikTok, setSyncingTikTok] = useState(false);
  const [avatarFailed, setAvatarFailed] = useState(false);
  const [accountsModalOpen, setAccountsModalOpen] = useState(false);

  const tgUser = getTelegramWebApp()?.initDataUnsafe?.user;
  const photoUrl = !avatarFailed ? tgUser?.photo_url : null;

  const trustStatus = String(user?.trust_status || "organic").toLowerCase();
  const isOrganic =
    trustStatus === "organic" ||
    trustStatus === "whitelisted" ||
    (!user?.trust_status && !user?.ip_is_duplicate);

  const socialCfg = settings?.social_providers_config || {};
  const xTasksEnabled =
    socialCfg.x_enabled !== undefined
      ? Boolean(socialCfg.x_enabled)
      : settings?.x_tasks_enabled !== false;
  const ttTasksEnabled =
    socialCfg.tiktok_enabled !== undefined
      ? Boolean(socialCfg.tiktok_enabled)
      : settings?.tt_tasks_enabled !== false;

  const connectedCount = (xAccount ? 1 : 0) + (tiktokAccount ? 1 : 0);

  const handleCopyId = async () => {
    if (!user?.user_id) return;
    const ok = await copyToClipboard(String(user.user_id));
    if (ok) {
      haptic("success");
      setCopiedId(true);
      setTimeout(() => setCopiedId(false), 1600);
    }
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

  const links = settings?.community_links || {};
  const telegramEcosystemRows = [
    {
      key: "official_channel",
      label: "Official Channel",
      url: links.official_channel || settings?.official_channel_url || "",
      icon: Radio,
      accent: "text-amber-400",
    },
    {
      key: "task_channel",
      label: "Task Notice Channel",
      url: links.task_channel || settings?.task_channel_url || "",
      icon: Megaphone,
      accent: "text-emerald-400",
    },
    {
      key: "payouts_channel",
      label: "Live Payouts Channel",
      url: links.payouts_channel || settings?.payout_channel_url || "",
      icon: Trophy,
      accent: "text-emerald-300",
    },
    {
      key: "community_group",
      label: "Community Group",
      url: links.community_group || "",
      icon: Users,
      accent: "text-sky-400",
    },
    {
      key: "support",
      label: "Support",
      url: links.support || "",
      icon: Headphones,
      accent: "text-violet-400",
    },
  ].filter((item) => Boolean(item.url));

  const socialFollowItems = [
    {
      key: "youtube",
      label: "YouTube",
      url: links.youtube || "",
      icon: Youtube,
      accent: "text-rose-400",
    },
    {
      key: "twitter",
      label: "X (Twitter)",
      url: links.twitter || "",
      icon: XBrandIcon,
      accent: "text-[var(--tm-text-primary)]",
    },
    {
      key: "tiktok",
      label: "TikTok",
      url: links.tiktok || "",
      icon: TikTokLogo,
      accent: "text-cyan-400",
    },
    {
      key: "instagram",
      label: "Instagram",
      url: links.instagram || "",
      icon: Instagram,
      accent: "text-pink-400",
    },
  ].filter((item) => Boolean(item.url));

  const hasCommunitySection =
    telegramEcosystemRows.length > 0 || socialFollowItems.length > 0;

  const botUrl = settings?.bot_username
    ? `https://t.me/${settings.bot_username}`
    : null;

  return (
    <div className="space-y-4">
      {/* 1. Clean Profile Identity & Trust Hero Card */}
      <motion.section
        initial={animationsEnabled ? { opacity: 0, y: 8 } : false}
        animate={{ opacity: 1, y: 0 }}
        className="tm-hero-gradient p-5"
      >
        <div className="relative z-10 flex items-center justify-between gap-3">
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
              <h2 className="text-base font-extrabold text-[var(--tm-text-primary)] truncate">
                {user?.full_name || "Miner"}
              </h2>
              {user?.username && (
                <p className="text-xs font-semibold text-emerald-500 dark:text-emerald-300 truncate">
                  @{user.username}
                </p>
              )}
              <button
                type="button"
                onClick={handleCopyId}
                className="mt-1 inline-flex items-center gap-1.5 text-[11px] font-mono font-medium text-slate-600 dark:text-slate-300 hover:text-[var(--tm-text-primary)] transition-colors"
              >
                <span>ID: {user?.user_id}</span>
                {copiedId ? (
                  <Check className="w-3 h-3 text-emerald-500 dark:text-mint" />
                ) : (
                  <Copy className="w-3 h-3 text-slate-500 dark:text-slate-300" />
                )}
              </button>
            </div>
          </div>

          {isOrganic ? (
            <span className="inline-flex items-center gap-1 px-2.5 py-1 rounded-full bg-emerald-500/15 border border-emerald-400/40 text-[10px] font-extrabold text-emerald-500 dark:text-mint shadow-[0_0_12px_rgba(52,211,153,0.2)] shrink-0">
              <ShieldCheck className="w-3.5 h-3.5" />
              <span>Organic Verified</span>
            </span>
          ) : (
            <span className="inline-flex items-center gap-1 px-2.5 py-1 rounded-full bg-amber-400/15 border border-amber-400/40 text-[10px] font-extrabold text-amber-500 dark:text-amber-300 shrink-0">
              <ShieldAlert className="w-3.5 h-3.5" />
              <span>Duplicate Device</span>
            </span>
          )}
        </div>
      </motion.section>

      {/* 2. Dedicated Account Health & Active Retention Holds Card (Single Source) */}
      <AccountHealthCard />

      {/* 3. Unified Connected Accounts Row -> Modal */}
      <button
        type="button"
        onClick={() => {
          haptic("light");
          setAccountsModalOpen(true);
        }}
        className="w-full tm-glass-card p-4 flex items-center justify-between gap-3 text-left hover:border-emerald-400/35 active:scale-[0.99] transition-all"
      >
        <div className="flex items-center gap-3 min-w-0">
          <div className="w-10 h-10 rounded-xl bg-emerald-500/15 border border-emerald-400/30 flex items-center justify-center text-emerald-400 shrink-0">
            <Link2 className="w-5 h-5" />
          </div>
          <div className="min-w-0">
            <h3 className="text-[13.5px] font-extrabold text-[var(--tm-text-primary)] leading-tight">
              Connected Accounts
            </h3>
            <p className="text-[11px] text-[var(--tm-text-secondary)] truncate mt-0.5">
              {connectedCount > 0
                ? `${connectedCount} Connected • Manage X, TikTok`
                : "Link social accounts for social tasks"}
            </p>
          </div>
        </div>

        <div className="flex items-center gap-1.5 shrink-0">
          {xAccount && (
            <span className="px-2 py-0.5 rounded-full bg-emerald-500/15 border border-emerald-400/35 text-[10px] font-extrabold text-emerald-400">
              X ✓
            </span>
          )}
          {tiktokAccount && (
            <span className="px-2 py-0.5 rounded-full bg-emerald-500/15 border border-emerald-400/35 text-[10px] font-extrabold text-emerald-400">
              TT ✓
            </span>
          )}
          <ChevronRight className="w-4 h-4 text-[var(--tm-text-secondary)]" />
        </div>
      </button>

      {/* 4. Community & Channels (Admin-Managed) */}
      {hasCommunitySection && (
        <section className="tm-glass-card p-4 space-y-3">
          <div className="flex items-center gap-2">
            <Globe className="w-4 h-4 text-emerald-400" />
            <h3 className="text-sm font-extrabold text-[var(--tm-text-primary)]">
              Community &amp; Channels
            </h3>
          </div>

          {telegramEcosystemRows.length > 0 && (
            <div className="space-y-2">
              {telegramEcosystemRows.map((item) => {
                const Icon = item.icon;
                return (
                  <button
                    key={item.key}
                    type="button"
                    onClick={() => {
                      haptic("light");
                      openTelegramLink(item.url);
                    }}
                    className="w-full py-2.5 px-3.5 rounded-xl bg-black/15 border border-white/10 hover:border-emerald-400/30 text-xs font-bold text-[var(--tm-text-primary)] flex items-center justify-between active:scale-[0.99] transition-all"
                  >
                    <span className="inline-flex items-center gap-2.5">
                      <Icon className={`w-4 h-4 ${item.accent}`} />
                      <span>{item.label}</span>
                    </span>
                    <ArrowUpRight className="w-4 h-4 text-[var(--tm-text-secondary)]" />
                  </button>
                );
              })}
            </div>
          )}

          {socialFollowItems.length > 0 && (
            <div className="pt-2 border-t border-white/10 space-y-2">
              <div className="text-[10.5px] font-extrabold uppercase tracking-wider text-[var(--tm-text-secondary)]">
                Follow Us
              </div>
              <div className="grid grid-cols-2 gap-2">
                {socialFollowItems.map((item) => {
                  const Icon = item.icon;
                  return (
                    <button
                      key={item.key}
                      type="button"
                      onClick={() => {
                        haptic("light");
                        openExternalLink(item.url);
                      }}
                      className="py-2.5 px-3 rounded-xl bg-black/15 border border-white/10 hover:border-emerald-400/30 text-xs font-bold text-[var(--tm-text-primary)] flex items-center justify-between gap-2 active:scale-[0.98] transition-all"
                    >
                      <span className="inline-flex items-center gap-2 min-w-0">
                        <Icon className={`w-3.5 h-3.5 shrink-0 ${item.accent}`} />
                        <span className="truncate">{item.label}</span>
                      </span>
                      <ArrowUpRight className="w-3.5 h-3.5 text-[var(--tm-text-secondary)] shrink-0" />
                    </button>
                  );
                })}
              </div>
            </div>
          )}
        </section>
      )}

      {/* 5. Bot Notifications Panel */}
      <NotificationPrefsCard
        notificationPrefs={notificationPrefs}
        onChange={onNotificationPrefsChange}
        onToast={onToast}
        reminderTime={streakReminderTime}
      />

      {/* 6. Settings & Utilities */}
      <section className="tm-glass-card p-4 space-y-3">
        <div className="flex items-center gap-2">
          <Sliders className="w-4 h-4 text-mint" />
          <h3 className="text-sm font-bold text-[var(--tm-text-primary)]">
            Settings &amp; Utilities
          </h3>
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

          {botUrl && (
            <button
              type="button"
              onClick={() => {
                haptic("light");
                openTelegramLink(botUrl);
              }}
              className="w-full py-2.5 px-3.5 rounded-xl bg-[#0B1215]/85 border border-white/10 hover:border-emerald-400/30 text-xs font-bold text-slate-200 flex items-center justify-between active:scale-[0.99] transition-all"
            >
              <span className="inline-flex items-center gap-2">
                <Bot className="w-4 h-4 text-mint" />
                <span>Open Bot Chat</span>
              </span>
              <ArrowUpRight className="w-4 h-4 text-slate-500" />
            </button>
          )}
        </div>
      </section>

      {/* Connected Accounts Modal */}
      <ConnectedAccountsModal
        open={accountsModalOpen}
        onClose={() => setAccountsModalOpen(false)}
        xAccount={xAccount}
        tiktokAccount={tiktokAccount}
        xEnabled={xTasksEnabled}
        tiktokEnabled={ttTasksEnabled}
        syncingX={syncingX}
        syncingTikTok={syncingTikTok}
        onOpenXConnect={onOpenXConnect}
        onOpenTikTokConnect={onOpenTikTokConnect}
        onSyncX={handleSyncXStats}
        onSyncTikTok={handleSyncTikTokStats}
      />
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
