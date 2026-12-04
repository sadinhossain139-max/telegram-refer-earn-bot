import { useCallback, useEffect, useRef, useState } from "react";
import confetti from "canvas-confetti";
import { motion } from "framer-motion";
import { RefreshCw, ShieldAlert } from "lucide-react";

import { api, BannedError, setAuthToken } from "./lib/api";
import {
  getInitData,
  getStartParam,
  haptic,
  initTelegramWebApp,
  openExternalLink,
  setHapticsEnabled,
} from "./lib/tg";
import { computeServerOffset, formatUsdt } from "./lib/time";
import { useInterstitialAd } from "./hooks/useAdsgram";
import { useRealtime } from "./hooks/useRealtime";

import { AppShell } from "./components/AppShell";
import { BannedScreen } from "./components/BannedScreen";
import { ErrorBoundary } from "./components/ErrorBoundary";
import { ForceJoinGate } from "./components/ForceJoinGate";
import { SplashScreen } from "./components/SplashScreen";
import { TermsGate } from "./components/TermsGate";
import { ToastProvider, useToast } from "./components/ToastProvider";
import { TikTokConnectModal } from "./components/TikTokConnectModal";
import { XConnectModal } from "./components/XConnectModal";
import { ThemeProvider } from "./context/ThemeContext";
import { HomePage } from "./pages/HomePage";
import { PayoutPage } from "./pages/PayoutPage";
import { ProfilePage } from "./pages/ProfilePage";
import { RewardsPage } from "./pages/RewardsPage";
import { TasksPage } from "./pages/TasksPage";

const DEFAULT_PREFS = { haptics: true, animations: true, toasts: true };
const LB_CACHE_TTL_MS = 45000;

function fireAdsRewardConfetti() {
  try {
    confetti({
      particleCount: 55,
      spread: 68,
      origin: { y: 0.68 },
      colors: ["#26A17B", "#34D399", "#F3BA2F", "#FFFFFF"],
      disableForReducedMotion: true,
    });
  } catch (_) {
    // Ignore canvas errors in restricted webviews
  }
}

function TaskMineApp({ preferences, setPreferences }) {
  const { pushToast } = useToast();

  const [phase, setPhase] = useState("booting"); // booting | force_join | terms | ready | banned | error
  const [bootMessage, setBootMessage] = useState("Verifying Telegram session...");
  const [bootError, setBootError] = useState("");

  const [token, setToken] = useState(null);
  const [user, setUser] = useState(null);
  const [xAccount, setXAccount] = useState(null);
  const [tiktokAccount, setTikTokAccount] = useState(null);
  const [settings, setSettings] = useState(null);
  const [referrals, setReferrals] = useState(null);
  const [recentPayouts, setRecentPayouts] = useState([]);
  const [missingChannels, setMissingChannels] = useState([]);
  const [forceJoinChannels, setForceJoinChannels] = useState([]);
  const [termsAccepted, setTermsAccepted] = useState(true);
  const [adsStatus, setAdsStatus] = useState(null);
  const [streak, setStreak] = useState(null);
  const [tmBalance, setTmBalance] = useState(0);
  const [notificationPrefs, setNotificationPrefs] = useState({
    commission: true,
    tasks: true,
    streak: true,
  });

  const [tasksData, setTasksData] = useState({
    available: [],
    monitoring: [],
    history: [],
  });
  const [tasksLoading, setTasksLoading] = useState(true);
  const [withdrawals, setWithdrawals] = useState([]);
  const [serverOffsetMs, setServerOffsetMs] = useState(0);

  const [showDuplicateIpNotice, setShowDuplicateIpNotice] = useState(false);
  const [deepLinkTaskId, setDeepLinkTaskId] = useState(null);
  const [xModalOpen, setXModalOpen] = useState(false);
  const [ttModalOpen, setTtModalOpen] = useState(false);

  const [activeTab, setActiveTab] = useState("home");
  const [tasksSubTab, setTasksSubTab] = useState("available");
  const [tasksPlatformFilter, setTasksPlatformFilter] = useState("all");

  const [rewardsSummary, setRewardsSummary] = useState(null);
  const [rewardsData, setRewardsData] = useState(null);
  const [rewardsLoading, setRewardsLoading] = useState(false);
  const [rewardsSubTab, setRewardsSubTab] = useState("quests");
  const [leaderboardCache, setLeaderboardCache] = useState({});
  const lbCacheRef = useRef({});
  const animationsEnabledRef = useRef(Boolean(preferences.animations));
  animationsEnabledRef.current = Boolean(preferences.animations);

  const refreshStreak = useCallback(async () => {
    try {
      const data = await api.getStreakStatus();
      if (data) {
        setStreak(data);
        if (data.tm_balance !== undefined) {
          setTmBalance(Number(data.tm_balance || 0));
        }
      }
    } catch (err) {
      if (err instanceof BannedError) {
        setPhase("banned");
      }
    }
  }, []);

  const refreshAdsStatus = useCallback(async () => {
    try {
      const data = await api.getAdsStatus();
      if (data) {
        setAdsStatus(data);
      }
    } catch (err) {
      if (err instanceof BannedError) {
        setPhase("banned");
      }
    }
  }, []);

  const refreshBalanceAndAds = useCallback(async () => {
    try {
      const [adsRes, bootRes] = await Promise.all([
        api.getAdsStatus().catch(() => null),
        api.bootstrap().catch(() => null),
      ]);
      if (adsRes) {
        setAdsStatus(adsRes);
      } else if (bootRes?.ads_status) {
        setAdsStatus(bootRes.ads_status);
      }
      if (bootRes?.user) {
        setUser(bootRes.user);
      }
    } catch (err) {
      if (err instanceof BannedError) {
        setPhase("banned");
      }
    }
  }, []);

  const { maybeShowInterstitialAfterTask } = useInterstitialAd(
    adsStatus,
    refreshAdsStatus
  );

  const refreshRewards = useCallback(async () => {
    try {
      const data = await api.getRewards();
      setRewardsData(data);
      setRewardsSummary((prev) => ({
        ...(prev || {}),
        unclaimed_count: Number(data?.unclaimed_count || 0),
        active_commission_percent: Number(data?.commission?.active_percent || 0),
        qualified_ref_count: Number(data?.advanced_ref?.qualified_count || 0),
        adv_ref_enabled: Boolean(data?.advanced_ref?.enabled),
        simple_ref_enabled: Boolean(data?.simple_ref?.enabled),
      }));
    } catch (err) {
      if (err instanceof BannedError) {
        setPhase("banned");
      }
    } finally {
      setRewardsLoading(false);
    }
  }, []);

  const fetchLeaderboard = useCallback(async (category = "earners", force = false) => {
    const cached = lbCacheRef.current?.[category];
    if (!force && cached && Date.now() - cached.fetchedAt < LB_CACHE_TTL_MS) {
      return cached.data;
    }
    try {
      const data = await api.getLeaderboard(category);
      const entry = { data, fetchedAt: Date.now() };
      lbCacheRef.current = { ...lbCacheRef.current, [category]: entry };
      setLeaderboardCache((prev) => ({ ...prev, [category]: entry }));
      return data;
    } catch (err) {
      if (err instanceof BannedError) {
        setPhase("banned");
      }
      return null;
    }
  }, []);

  const refreshTasks = useCallback(async () => {
    try {
      const data = await api.getTasks();
      setTasksData({
        available: data.available || [],
        monitoring: data.monitoring || [],
        history: data.history || [],
      });
      if (data.server_now) {
        setServerOffsetMs(computeServerOffset(data.server_now));
      }
    } catch (err) {
      if (err instanceof BannedError) {
        setPhase("banned");
      }
    } finally {
      setTasksLoading(false);
    }
  }, []);

  const refreshWithdrawals = useCallback(async () => {
    try {
      const data = await api.getWithdrawals();
      setWithdrawals(data.withdrawals || []);
      if (data.payment_methods) {
        setSettings((prev) =>
          prev ? { ...prev, payment_methods: data.payment_methods } : prev
        );
      }
    } catch (err) {
      if (err instanceof BannedError) {
        setPhase("banned");
      }
    }
  }, []);

  const refreshAuthToken = useCallback(async () => {
    const initData = getInitData();
    if (!initData) return false;
    try {
      const authRes = await api.auth(initData, null);
      if (authRes?.token) {
        setAuthToken(authRes.token);
        setToken(authRes.token);
        return true;
      }
    } catch (err) {
      if (err instanceof BannedError) {
        setPhase("banned");
      }
    }
    return false;
  }, []);

  const loadPostAuthData = useCallback(async () => {
    const [bootRes, tasksRes, wdRes, prefsRes, rewardsRes] = await Promise.all([
      api.bootstrap(),
      api.getTasks(),
      api.getWithdrawals(),
      api.getPreferences().catch(() => DEFAULT_PREFS),
      api.getRewards().catch(() => null),
    ]);

    setUser(bootRes.user);
    setXAccount(bootRes.x_account || null);
    setTikTokAccount(bootRes.tiktok_account || null);
    setSettings(bootRes.settings);
    setReferrals(bootRes.referrals);
    setRecentPayouts(bootRes.recent_payouts || []);
    if (bootRes.ads_status) {
      setAdsStatus(bootRes.ads_status);
    }
    if (bootRes.streak) {
      setStreak(bootRes.streak);
    }
    if (bootRes.tm_balance !== undefined) {
      setTmBalance(Number(bootRes.tm_balance || 0));
    } else if (bootRes.user?.tm_balance !== undefined) {
      setTmBalance(Number(bootRes.user.tm_balance || 0));
    }
    if (bootRes.notification_prefs) {
      setNotificationPrefs({
        commission: Boolean(bootRes.notification_prefs.commission ?? true),
        tasks: Boolean(bootRes.notification_prefs.tasks ?? true),
        streak: Boolean(bootRes.notification_prefs.streak ?? true),
      });
    }
    if (bootRes.rewards_summary) {
      setRewardsSummary(bootRes.rewards_summary);
    }
    if (rewardsRes) {
      setRewardsData(rewardsRes);
      setRewardsSummary((prev) => ({
        ...(prev || {}),
        unclaimed_count: Number(rewardsRes.unclaimed_count || 0),
        active_commission_percent: Number(rewardsRes.commission?.active_percent || 0),
        qualified_ref_count: Number(rewardsRes.advanced_ref?.qualified_count || 0),
        adv_ref_enabled: Boolean(rewardsRes.advanced_ref?.enabled),
        simple_ref_enabled: Boolean(rewardsRes.simple_ref?.enabled),
      }));
    }

    if (bootRes.server_now) {
      setServerOffsetMs(computeServerOffset(bootRes.server_now));
    }
    setTasksData({
      available: tasksRes.available || [],
      monitoring: tasksRes.monitoring || [],
      history: tasksRes.history || [],
    });
    setTasksLoading(false);
    setWithdrawals(wdRes.withdrawals || []);

    const mergedPrefs = { ...DEFAULT_PREFS, ...(prefsRes || {}) };
    setPreferences(mergedPrefs);
    setHapticsEnabled(mergedPrefs.haptics);

    const fj = bootRes.force_join || {};
    const fjChannels = fj.channels || [];
    const fjMissing = fj.missing || [];
    const fjBlocked =
      (fj.required !== undefined ? Boolean(fj.required) : fjMissing.length > 0) &&
      !fj.passed;
    const accepted = Boolean(
      bootRes.terms_accepted ?? bootRes.user?.terms_accepted ?? false
    );

    setForceJoinChannels(fjChannels);
    setTermsAccepted(accepted);

    if (fjBlocked) {
      setMissingChannels(fjMissing);
      setPhase("force_join");
    } else if (!accepted) {
      setMissingChannels([]);
      setPhase("terms");
    } else {
      setMissingChannels([]);
      setPhase("ready");
    }
  }, [setPreferences]);

  const bootApp = useCallback(async () => {
    setPhase("booting");
    setBootError("");
    setBootMessage("Verifying Telegram session...");

    initTelegramWebApp();

    const initData = getInitData();
    const startParam = getStartParam();

    if (!initData) {
      setBootError(
        "Please open Task Mine from inside the official Telegram bot."
      );
      setPhase("error");
      return;
    }

    try {
      const authRes = await api.auth(initData, startParam);
      setAuthToken(authRes.token);
      setToken(authRes.token);
      setUser(authRes.user);
      setSettings(authRes.settings);
      setTermsAccepted(
        Boolean(authRes.terms_accepted ?? authRes.user?.terms_accepted ?? false)
      );

      if (authRes.user?.ip_is_duplicate) {
        const key = `tm_dup_ip_dismissed_${authRes.user.user_id}`;
        if (!sessionStorage.getItem(key)) {
          setShowDuplicateIpNotice(true);
        }
      }

      if (authRes.deep_link_task_id) {
        setDeepLinkTaskId(authRes.deep_link_task_id);
        setActiveTab("tasks");
        setTasksSubTab("available");
      }

      const fjStatus = authRes.force_join_status || {};
      const fjRequired =
        fjStatus.required !== undefined
          ? Boolean(fjStatus.required)
          : (fjStatus.missing || []).length > 0;
      if (fjRequired && !fjStatus.passed) {
        setForceJoinChannels(fjStatus.channels || []);
        setMissingChannels(fjStatus.missing || []);
        setPhase("force_join");
        return;
      }

      setBootMessage("Loading your mining dashboard...");
      await loadPostAuthData();
    } catch (err) {
      if (err instanceof BannedError) {
        setPhase("banned");
        return;
      }
      setBootError(err?.message || "Failed to connect to Task Mine server.");
      setPhase("error");
    }
  }, [loadPostAuthData]);

  useEffect(() => {
    bootApp();
  }, [bootApp]);

  const handleXAccountUpdated = useCallback(
    (nextXAccount) => {
      setXAccount(nextXAccount || null);
      refreshTasks();
    },
    [refreshTasks]
  );

  const handleTikTokAccountUpdated = useCallback(
    (nextTikTokAccount) => {
      setTikTokAccount(nextTikTokAccount || null);
      refreshTasks();
      refreshRewards();
    },
    [refreshTasks, refreshRewards]
  );

  const handleRealtimeEvent = useCallback(
    (msg) => {
      const type = msg?.type;
      const payload = msg?.payload || {};

      if (type === "x_account_updated") {
        setXAccount(payload);
        refreshTasks();
        refreshRewards();
      } else if (type === "tiktok_account_updated") {
        setTikTokAccount(payload);
        refreshTasks();
        refreshRewards();
      } else if (type === "rewards_updated") {
        refreshRewards();
      } else if (type === "ads_status_updated") {
        if (payload && typeof payload === "object") {
          setAdsStatus(payload);
        }
      } else if (type === "streak_updated") {
        if (payload && typeof payload === "object") {
          setStreak(payload);
          if (payload.tm_balance !== undefined) {
            const nextTm = Number(payload.tm_balance || 0);
            setTmBalance(nextTm);
            setUser((prev) => (prev ? { ...prev, tm_balance: nextTm } : prev));
          }
        }
      } else if (type === "commission_received") {
        if (payload.new_balance !== undefined) {
          setUser((prev) =>
            prev ? { ...prev, balance: Number(payload.new_balance) } : prev
          );
        }
        haptic("success");
        const amt = Number(payload.amount || 0);
        const friend = payload.friend || "your referral";
        const pctLabel =
          payload.pct !== undefined ? ` (${Number(payload.pct).toFixed(0)}%)` : "";
        pushToast({
          type: "success",
          title: `💰 +$${amt.toFixed(4)} USDT commission from ${friend}!`,
          message: `Lifetime Referral Commission${pctLabel} credited to your balance.`,
        });
        refreshRewards();
      } else if (type === "settings_updated") {
        if (!payload?.section || payload.section === "ads") {
          refreshAdsStatus();
        }
        if (!payload?.section || payload.section === "payments") {
          refreshWithdrawals();
        }
        if (payload?.section === "gates") {
          loadPostAuthData().catch(() => {});
        }
        if (payload?.section === "streak") {
          refreshStreak();
        }
      } else if (type === "balance_updated") {
        setUser((prev) =>
          prev
            ? {
                ...prev,
                balance:
                  payload.balance !== undefined
                    ? Number(payload.balance)
                    : prev.balance,
                total_earned:
                  payload.amount > 0 &&
                  (payload.reason === "referral" ||
                    payload.reason === "commission" ||
                    payload.reason === "quest_claim" ||
                    payload.reason === "ref_tier_claim" ||
                    payload.reason === "ads_rewarded" ||
                    payload.reason === "ads_task")
                    ? Number(prev.total_earned || 0) + Number(payload.amount)
                    : prev.total_earned,
              }
            : prev
        );
        if (payload.reason === "ads_rewarded" && payload.amount) {
          haptic("success");
          if (animationsEnabledRef.current) fireAdsRewardConfetti();
          refreshStreak();
          pushToast({
            type: "success",
            title: `+$${Number(payload.amount || 0).toFixed(4)} USDT credited from Watch & Earn!`,
            message: "Reward verified and added to your balance.",
          });
        } else if (payload.reason === "ads_task" && payload.amount) {
          haptic("success");
          if (animationsEnabledRef.current) fireAdsRewardConfetti();
          refreshStreak();
          pushToast({
            type: "success",
            title: `+$${Number(payload.amount || 0).toFixed(4)} USDT credited from Sponsored Task!`,
            message: "Reward verified and added to your balance.",
          });
        } else if (payload.reason === "referral" && payload.amount) {
          haptic("success");
          pushToast({
            type: "success",
            title: `+$${formatUsdt(payload.amount, 2)} USDT Referral Bonus!`,
            message: "Your invited friend completed the verification requirements.",
          });
        } else if (payload.reason === "commission" && payload.amount) {
          // Toast is shown by the dedicated `commission_received` event with friend details
          refreshRewards();
        }
      } else if (type === "tasks_updated") {
        refreshTasks();
      } else if (type === "task_updated") {
        refreshTasks();
        if (payload.action === "created") {
          haptic("light");
          pushToast({
            type: "info",
            title:
              payload.platform === "tiktok"
                ? "New TikTok Task Dropped!"
                : payload.platform === "twitter"
                ? "New X Task Dropped!"
                : "New Task Dropped!",
            message: payload.title
              ? `${payload.title} (+$${formatUsdt(payload.reward || 0, 4)} USDT)`
              : "A new earning task is now live in the Tasks tab.",
          });
        }
      } else if (type === "task_penalized") {
        haptic("error");
        setUser((prev) =>
          prev
            ? {
                ...prev,
                balance:
                  payload.balance !== undefined
                    ? Number(payload.balance)
                    : prev.balance,
                warnings_count:
                  payload.warnings !== undefined
                    ? Number(payload.warnings)
                    : prev.warnings_count,
                is_banned: Boolean(payload.is_banned),
              }
            : prev
        );
        if (payload.is_banned) {
          setPhase("banned");
          return;
        }
        setTasksData((prev) => {
          const match = prev.monitoring.find(
            (m) => Number(m.task_id) === Number(payload.task_id)
          );
          if (!match) return prev;
          return {
            ...prev,
            monitoring: prev.monitoring.filter(
              (m) => Number(m.task_id) !== Number(payload.task_id)
            ),
            history: [{ ...match, status: "penalized" }, ...prev.history],
          };
        });
        refreshTasks();
        pushToast({
          type: "error",
          title: "Early Leave Penalty",
          message: `-$${formatUsdt(payload.deducted, 4)} USDT deducted (Warning ${payload.warnings}).`,
        });
      } else if (type === "task_safe") {
        haptic("success");
        setTasksData((prev) => {
          const match = prev.monitoring.find(
            (m) => Number(m.task_id) === Number(payload.task_id)
          );
          if (!match) return prev;
          return {
            ...prev,
            monitoring: prev.monitoring.filter(
              (m) => Number(m.task_id) !== Number(payload.task_id)
            ),
            history: [{ ...match, status: "completed_safe" }, ...prev.history],
          };
        });
        refreshTasks();
        pushToast({
          type: "success",
          title: "Reward Locked Safely!",
          message: "Task stay time completed — reward locked safely!",
        });
      } else if (type === "withdrawal_updated") {
        if (payload.balance !== undefined && payload.balance !== null) {
          setUser((prev) =>
            prev ? { ...prev, balance: Number(payload.balance) } : prev
          );
        }
        setWithdrawals((prev) =>
          prev.map((w) =>
            Number(w.id) === Number(payload.id)
              ? {
                  ...w,
                  status: payload.status,
                  tx_hash: payload.tx_hash ?? w.tx_hash,
                }
              : w
          )
        );
        refreshWithdrawals();

        if (payload.status === "approved" || payload.status === "paid") {
          const isXr = String(payload.payment_method || "").toLowerCase() === "xrocket";
          haptic("success");
          pushToast({
            type: "success",
            title: isXr ? `Instant Payout #${payload.id} Paid! ⚡` : `Payout #${payload.id} Paid!`,
            message: isXr
              ? "Your USDT payout has been sent to your Telegram @xRocket wallet."
              : "Your USDT withdrawal has been sent.",
            actionLabel: !isXr && payload.tx_hash ? "View on BscScan" : undefined,
            onAction:
              !isXr && payload.tx_hash
                ? () => openExternalLink(`https://bscscan.com/tx/${payload.tx_hash}`)
                : undefined,
          });
        } else if (payload.status === "rejected") {
          haptic("warning");
          pushToast({
            type: "warning",
            title: `Payout #${payload.id} Refunded`,
            message: "Your withdrawal was rejected and refunded to your balance.",
          });
        }
      } else if (type === "new_payout") {
        setRecentPayouts((prev) => [
          {
            id: `live-${Date.now()}`,
            masked_user: payload.masked_user,
            amount: payload.amount,
            tx_hash: payload.tx_hash,
            created_at: payload.created_at,
          },
          ...prev.slice(0, 14),
        ]);
      }
    },
    [
      loadPostAuthData,
      pushToast,
      refreshAdsStatus,
      refreshRewards,
      refreshStreak,
      refreshTasks,
      refreshWithdrawals,
    ]
  );

  const handleStreakClaimed = useCallback((res) => {
    if (res?.status) {
      setStreak(res.status);
    }
    if (res?.tm_balance !== undefined) {
      const nextTm = Number(res.tm_balance || 0);
      setTmBalance(nextTm);
      setUser((prev) =>
        prev
          ? {
              ...prev,
              tm_balance: nextTm,
              streak_days: Number(res.streak_days ?? prev.streak_days ?? 0),
            }
          : prev
      );
    }
  }, []);

  const { wsStatus } = useRealtime({
    token,
    enabled: Boolean(token) && phase !== "banned",
    onEvent: handleRealtimeEvent,
    onRefreshToken: refreshAuthToken,
    onBanned: () => setPhase("banned"),
  });

  const handleForceJoinVerify = async () => {
    const res = await api.verifyForceJoin();
    if (res?.channels) {
      setForceJoinChannels(res.channels);
    }
    if (res?.passed) {
      setMissingChannels([]);
      setPhase("booting");
      setBootMessage("Unlocking Task Mine...");
      await loadPostAuthData();
    } else {
      setMissingChannels(res?.missing || []);
    }
    return res;
  };

  const handleAcceptTerms = async () => {
    const res = await api.acceptTerms();
    if (res?.ok || res?.terms_accepted) {
      setTermsAccepted(true);
      setUser((prev) => (prev ? { ...prev, terms_accepted: true } : prev));
      setPhase("ready");
    }
    return res;
  };

  const handleRecheckForceJoinFromProfile = async () => {
    try {
      const res = await api.verifyForceJoin();
      if (res?.channels) {
        setForceJoinChannels(res.channels);
      }
      if (res?.passed) {
        haptic("success");
        pushToast({
          type: "success",
          title: "All Channels Verified",
          message: "Your membership in all required partner channels is active!",
        });
      } else {
        haptic("warning");
        setMissingChannels(res?.missing || []);
        setPhase("force_join");
      }
    } catch (err) {
      haptic("error");
      pushToast({
        type: "error",
        title: "Check Failed",
        message: err?.message || "Could not verify channel membership.",
      });
    }
  };

  const handleTaskClaimed = (res, claimedTask) => {
    if (res.server_now) {
      setServerOffsetMs(computeServerOffset(res.server_now));
    }
    setUser((prev) =>
      prev
        ? {
            ...prev,
            balance: Number(res.balance),
            total_earned: Number(prev.total_earned || 0) + Number(res.reward || 0),
            tasks_completed_count: Number(prev.tasks_completed_count || 0) + 1,
          }
        : prev
    );

    const isInstantSafe =
      res.monitor?.status === "completed_safe" || Number(claimedTask.stay_hours || 0) <= 0;

    setTasksData((prev) => ({
      ...prev,
      available: prev.available.filter((t) => t.id !== claimedTask.id),
      monitoring:
        !isInstantSafe && res.monitor
          ? [res.monitor, ...prev.monitoring]
          : prev.monitoring,
      history:
        isInstantSafe && res.monitor
          ? [res.monitor, ...prev.history]
          : prev.history,
    }));
    setTasksSubTab(isInstantSafe ? "history" : "monitoring");
    refreshRewards();
    refreshStreak();
  };

  const handleRewardClaimed = useCallback(
    ({ type, id, claimed_usdt, new_balance }) => {
      setUser((prev) =>
        prev
          ? {
              ...prev,
              balance:
                new_balance !== undefined && new_balance !== null
                  ? Number(new_balance)
                  : Number(prev.balance || 0) + Number(claimed_usdt || 0),
              total_earned:
                Number(prev.total_earned || 0) + Number(claimed_usdt || 0),
            }
          : prev
      );
      setRewardsData((prev) => {
        if (!prev) return prev;
        if (type === "quest") {
          const nextQuests = (prev.quests || []).map((q) =>
            Number(q.id) === Number(id)
              ? { ...q, claimed: true, can_claim: false }
              : q
          );
          return {
            ...prev,
            quests: nextQuests,
            unclaimed_count: Math.max(0, Number(prev.unclaimed_count || 0) - 1),
          };
        }
        if (type === "tier") {
          const nextTiers = (prev.tiers || []).map((t) =>
            Number(t.id) === Number(id)
              ? { ...t, claimed: true, can_claim: false }
              : t
          );
          return {
            ...prev,
            tiers: nextTiers,
            unclaimed_count: Math.max(0, Number(prev.unclaimed_count || 0) - 1),
          };
        }
        return prev;
      });
      setRewardsSummary((prev) =>
        prev
          ? {
              ...prev,
              unclaimed_count: Math.max(0, Number(prev.unclaimed_count || 0) - 1),
            }
          : prev
      );
      refreshRewards();
    },
    [refreshRewards]
  );

  const handleSelectTab = useCallback(
    (nextTab) => {
      setActiveTab(nextTab);
      if (nextTab === "rewards") {
        if (!rewardsData) setRewardsLoading(true);
        refreshRewards();
      }
    },
    [refreshRewards, rewardsData]
  );

  const handleDismissDuplicateIp = () => {
    setShowDuplicateIpNotice(false);
    if (user?.user_id) {
      sessionStorage.setItem(`tm_dup_ip_dismissed_${user.user_id}`, "1");
    }
  };

  if (phase === "booting") {
    return <SplashScreen statusText={bootMessage} />;
  }

  if (phase === "banned") {
    const supportUrl = settings?.bot_username
      ? `https://t.me/${settings.bot_username}`
      : null;
    return (
      <BannedScreen
        warnings={user?.warnings_count ?? 3}
        maxWarnings={settings?.max_warnings_ban ?? 3}
        supportUrl={supportUrl}
      />
    );
  }

  if (phase === "error") {
    return (
      <div className="tm-ambient-bg min-h-screen flex items-center justify-center px-5">
        <div className="tm-glass-card p-6 max-w-sm w-full text-center">
          <div className="mx-auto mb-4 w-14 h-14 rounded-2xl bg-red-500/15 border border-red-500/30 flex items-center justify-center">
            <ShieldAlert className="w-7 h-7 text-red-400" />
          </div>
          <h1 className="text-lg font-extrabold text-white">
            Unable to Launch
          </h1>
          <p className="mt-2 text-xs text-slate-400 leading-relaxed">
            {bootError}
          </p>
          <button
            type="button"
            onClick={bootApp}
            className="mt-5 w-full tm-btn-3d-emerald py-3 px-4 text-sm flex items-center justify-center gap-2"
          >
            <RefreshCw className="w-4 h-4" />
            <span>Retry</span>
          </button>
        </div>
      </div>
    );
  }

  if (phase === "force_join") {
    return (
      <ForceJoinGate
        channels={forceJoinChannels}
        missing={missingChannels}
        onVerify={handleForceJoinVerify}
      />
    );
  }

  if (phase === "terms" || !termsAccepted) {
    return <TermsGate onAccept={handleAcceptTerms} />;
  }

  const animationsEnabled = Boolean(preferences.animations);
  const unclaimedRewardsCount = Number(
    rewardsSummary?.unclaimed_count ?? rewardsData?.unclaimed_count ?? 0
  );

  return (
    <>
      <AppShell
        activeTab={activeTab}
        onSelectTab={handleSelectTab}
        balance={user?.balance ?? 0}
        availableTasksCount={tasksData.available.length}
        unclaimedRewardsCount={unclaimedRewardsCount}
        wsStatus={wsStatus}
        showDuplicateIpNotice={showDuplicateIpNotice}
        onDismissDuplicateIpNotice={handleDismissDuplicateIp}
        animationsEnabled={animationsEnabled}
      >
        {activeTab === "home" && (
          <motion.div
            key="tab-home"
            initial={animationsEnabled ? { opacity: 0, y: 6 } : false}
            animate={{ opacity: 1, y: 0 }}
            transition={{ duration: 0.16 }}
          >
            <ErrorBoundary title="Home View Interrupted">
              <HomePage
                loading={!user}
                user={user}
                settings={settings}
                referrals={referrals}
                xAccount={xAccount}
                tiktokAccount={tiktokAccount}
                rewardsSummary={rewardsSummary}
                adsStatus={adsStatus}
                streak={streak}
                tmBalance={tmBalance}
                recentPayouts={recentPayouts}
                monitoringTasks={tasksData.monitoring}
                serverOffsetMs={serverOffsetMs}
                animationsEnabled={animationsEnabled}
                onNavigateTasks={() => {
                  setTasksPlatformFilter("all");
                  setTasksSubTab("available");
                  handleSelectTab("tasks");
                }}
                onNavigateMonitoring={() => {
                  setTasksSubTab("monitoring");
                  handleSelectTab("tasks");
                }}
                onNavigatePayout={() => handleSelectTab("payout")}
                onNavigateRewards={() => {
                  setRewardsSubTab("quests");
                  handleSelectTab("rewards");
                }}
                onNavigateTMVault={() => {
                  setRewardsSubTab("vault");
                  handleSelectTab("rewards");
                }}
                onNavigatePromo={() => {
                  setRewardsSubTab("quests");
                  handleSelectTab("rewards");
                }}
                onOpenXConnect={() => setXModalOpen(true)}
                onOpenTikTokConnect={() => setTtModalOpen(true)}
                onAdsFallbackRefresh={refreshBalanceAndAds}
                onStreakClaimed={handleStreakClaimed}
                onToast={pushToast}
              />
            </ErrorBoundary>
          </motion.div>
        )}

        {activeTab === "tasks" && (
          <motion.div
            key="tab-tasks"
            initial={animationsEnabled ? { opacity: 0, y: 6 } : false}
            animate={{ opacity: 1, y: 0 }}
            transition={{ duration: 0.16 }}
          >
            <ErrorBoundary title="Tasks View Interrupted">
              <TasksPage
                loading={tasksLoading}
                subTab={tasksSubTab}
                onSubTabChange={setTasksSubTab}
                initialPlatformFilter={tasksPlatformFilter}
                available={tasksData.available}
                monitoring={tasksData.monitoring}
                history={tasksData.history}
                xAccount={xAccount}
                tiktokAccount={tiktokAccount}
                adsStatus={adsStatus}
                serverOffsetMs={serverOffsetMs}
                deepLinkTaskId={deepLinkTaskId}
                onClearDeepLink={() => setDeepLinkTaskId(null)}
                onTaskClaimed={handleTaskClaimed}
                onForceJoinRequired={(missing) => {
                  setMissingChannels(missing);
                  setPhase("force_join");
                }}
                onOpenXConnect={() => setXModalOpen(true)}
                onXAccountUpdated={handleXAccountUpdated}
                onOpenTikTokConnect={() => setTtModalOpen(true)}
                onTikTokAccountUpdated={handleTikTokAccountUpdated}
                onAdsFallbackRefresh={refreshBalanceAndAds}
                maybeShowInterstitialAfterTask={maybeShowInterstitialAfterTask}
                onToast={pushToast}
                animationsEnabled={animationsEnabled}
              />
            </ErrorBoundary>
          </motion.div>
        )}

        {activeTab === "rewards" && (
          <motion.div
            key="tab-rewards"
            initial={animationsEnabled ? { opacity: 0, y: 6 } : false}
            animate={{ opacity: 1, y: 0 }}
            transition={{ duration: 0.16 }}
          >
            <ErrorBoundary
              title="Rewards View Interrupted"
              onReset={() => refreshRewards()}
            >
              <RewardsPage
                subTab={rewardsSubTab}
                onSubTabChange={setRewardsSubTab}
                rewardsData={rewardsData}
                rewardsLoading={rewardsLoading}
                onRefreshRewards={refreshRewards}
                leaderboardCache={leaderboardCache}
                onFetchLeaderboard={fetchLeaderboard}
                referrals={referrals}
                adsStatus={adsStatus}
                streak={streak}
                onStreakClaimed={handleStreakClaimed}
                onAdsFallbackRefresh={refreshBalanceAndAds}
                animationsEnabled={animationsEnabled}
                onRewardClaimed={handleRewardClaimed}
                onVaultUpdated={(data) => {
                  if (!data) return;
                  const newTm =
                    data.tm_balance !== undefined
                      ? Number(data.tm_balance)
                      : data.new_tm_balance !== undefined
                      ? Number(data.new_tm_balance)
                      : undefined;
                  const newUsdt =
                    data.usdt_balance !== undefined
                      ? Number(data.usdt_balance)
                      : data.new_usdt_balance !== undefined
                      ? Number(data.new_usdt_balance)
                      : undefined;
                  if (newTm !== undefined && Number.isFinite(newTm)) {
                    setTmBalance(newTm);
                  }
                  setUser((prev) =>
                    prev
                      ? {
                          ...prev,
                          ...(newTm !== undefined && Number.isFinite(newTm) ? { tm_balance: newTm } : {}),
                          ...(newUsdt !== undefined && Number.isFinite(newUsdt) ? { balance: newUsdt } : {}),
                          ...(data.streak_freezes !== undefined
                            ? { streak_freezes: Number(data.streak_freezes) }
                            : {}),
                          ...(data.boost_pct !== undefined ? { boost_pct: Number(data.boost_pct) } : {}),
                          ...(data.boost_expires_at !== undefined
                            ? { boost_expires_at: data.boost_expires_at }
                            : {}),
                          ...(data.boost_active !== undefined
                            ? { boost_active: Boolean(data.boost_active) }
                            : {}),
                        }
                      : prev
                  );
                  if (data.streak_freezes !== undefined || newTm !== undefined) {
                    setStreak((prev) =>
                      prev
                        ? {
                            ...prev,
                            ...(newTm !== undefined && Number.isFinite(newTm) ? { tm_balance: newTm } : {}),
                            ...(data.streak_freezes !== undefined
                              ? { streak_freezes: Number(data.streak_freezes) }
                              : {}),
                          }
                        : prev
                    );
                  }
                }}
                onGoToTasks={(platformFilter) => {
                  setTasksPlatformFilter(platformFilter || "all");
                  setTasksSubTab("available");
                  handleSelectTab("tasks");
                }}
                onToast={pushToast}
              />
            </ErrorBoundary>
          </motion.div>
        )}

        {activeTab === "payout" && (
          <motion.div
            key="tab-payout"
            initial={animationsEnabled ? { opacity: 0, y: 6 } : false}
            animate={{ opacity: 1, y: 0 }}
            transition={{ duration: 0.16 }}
          >
            <ErrorBoundary title="Payout View Interrupted">
              <PayoutPage
                user={user}
                settings={settings}
                paymentMethods={settings?.payment_methods}
                withdrawals={withdrawals}
                animationsEnabled={animationsEnabled}
                onWalletUpdated={(res) => {
                  if (typeof res === "string") {
                    setUser((prev) => (prev ? { ...prev, wallet_bep20: res } : prev));
                    return;
                  }
                  setUser((prev) =>
                    prev
                      ? {
                          ...prev,
                          wallet_bep20:
                            res?.method === "bep20"
                              ? res.address
                              : res?.wallet_bep20 ?? prev.wallet_bep20,
                          binance_uid:
                            res?.method === "binance_uid"
                              ? res.address
                              : res?.binance_uid ?? prev.binance_uid,
                        }
                      : prev
                  );
                }}
                onWithdrawalCreated={(res) => {
                  setUser((prev) =>
                    prev ? { ...prev, balance: Number(res.balance) } : prev
                  );
                  if (res.withdrawal) {
                    setWithdrawals((prev) => [res.withdrawal, ...prev]);
                  }
                }}
                onToast={pushToast}
              />
            </ErrorBoundary>
          </motion.div>
        )}

        {activeTab === "profile" && (
          <motion.div
            key="tab-profile"
            initial={animationsEnabled ? { opacity: 0, y: 6 } : false}
            animate={{ opacity: 1, y: 0 }}
            transition={{ duration: 0.16 }}
          >
            <ErrorBoundary title="Profile View Interrupted">
              <ProfilePage
                user={user}
                settings={settings}
                referrals={referrals}
                xAccount={xAccount}
                tiktokAccount={tiktokAccount}
                commissionEarned={rewardsData?.commission?.total_earned ?? 0}
                preferences={preferences}
                onPreferencesChange={setPreferences}
                notificationPrefs={notificationPrefs}
                onNotificationPrefsChange={setNotificationPrefs}
                streakReminderTime={streak?.reminder_time || "19:30"}
                onRecheckForceJoin={handleRecheckForceJoinFromProfile}
                onOpenXConnect={() => setXModalOpen(true)}
                onXAccountUpdated={handleXAccountUpdated}
                onOpenTikTokConnect={() => setTtModalOpen(true)}
                onTikTokAccountUpdated={handleTikTokAccountUpdated}
                onNavigateRewardsTiers={() => {
                  setRewardsSubTab("tiers");
                  handleSelectTab("rewards");
                }}
                onToast={pushToast}
                animationsEnabled={animationsEnabled}
              />
            </ErrorBoundary>
          </motion.div>
        )}
      </AppShell>

      <XConnectModal
        isOpen={xModalOpen}
        onClose={() => setXModalOpen(false)}
        onConnected={handleXAccountUpdated}
        onToast={pushToast}
        animationsEnabled={animationsEnabled}
      />

      <TikTokConnectModal
        isOpen={ttModalOpen}
        onClose={() => setTtModalOpen(false)}
        onConnected={handleTikTokAccountUpdated}
        onToast={pushToast}
        animationsEnabled={animationsEnabled}
      />
    </>
  );
}

export default function App() {
  const [preferences, setPreferences] = useState(DEFAULT_PREFS);
  return (
    <ThemeProvider>
      <ToastProvider enabled={Boolean(preferences.toasts)}>
        <TaskMineApp preferences={preferences} setPreferences={setPreferences} />
      </ToastProvider>
    </ThemeProvider>
  );
}
