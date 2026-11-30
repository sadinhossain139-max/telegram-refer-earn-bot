import { useCallback, useEffect, useState } from "react";
import { AnimatePresence, motion } from "framer-motion";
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
import { useRealtime } from "./hooks/useRealtime";

import { AppShell } from "./components/AppShell";
import { BannedScreen } from "./components/BannedScreen";
import { ForceJoinGate } from "./components/ForceJoinGate";
import { SplashScreen } from "./components/SplashScreen";
import { ToastProvider, useToast } from "./components/ToastProvider";
import { XConnectModal } from "./components/XConnectModal";
import { HomePage } from "./pages/HomePage";
import { PayoutPage } from "./pages/PayoutPage";
import { ProfilePage } from "./pages/ProfilePage";
import { TasksPage } from "./pages/TasksPage";

const DEFAULT_PREFS = { haptics: true, animations: true, toasts: true };

function TaskMineApp({ preferences, setPreferences }) {
  const { pushToast } = useToast();

  const [phase, setPhase] = useState("booting"); // booting | ready | force_join | banned | error
  const [bootMessage, setBootMessage] = useState("Authenticating with Telegram...");
  const [bootError, setBootError] = useState("");

  const [token, setToken] = useState(null);
  const [user, setUser] = useState(null);
  const [xAccount, setXAccount] = useState(null);
  const [settings, setSettings] = useState(null);
  const [referrals, setReferrals] = useState(null);
  const [recentPayouts, setRecentPayouts] = useState([]);
  const [missingChannels, setMissingChannels] = useState([]);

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

  const [activeTab, setActiveTab] = useState("home");
  const [tasksSubTab, setTasksSubTab] = useState("available");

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
    const [bootRes, tasksRes, wdRes, prefsRes] = await Promise.all([
      api.bootstrap(),
      api.getTasks(),
      api.getWithdrawals(),
      api.getPreferences().catch(() => DEFAULT_PREFS),
    ]);

    setUser(bootRes.user);
    setXAccount(bootRes.x_account || null);
    setSettings(bootRes.settings);
    setReferrals(bootRes.referrals);
    setRecentPayouts(bootRes.recent_payouts || []);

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

    if (bootRes.force_join && !bootRes.force_join.passed) {
      setMissingChannels(bootRes.force_join.missing || []);
      setPhase("force_join");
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

      if (
        authRes.force_join_status &&
        !authRes.force_join_status.passed &&
        (authRes.force_join_status.missing || []).length > 0
      ) {
        setMissingChannels(authRes.force_join_status.missing);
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

  const handleRealtimeEvent = useCallback(
    (msg) => {
      const type = msg?.type;
      const payload = msg?.payload || {};

      if (type === "x_account_updated") {
        setXAccount(payload);
        refreshTasks();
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
                  payload.amount > 0 && payload.reason === "referral"
                    ? Number(prev.total_earned || 0) + Number(payload.amount)
                    : prev.total_earned,
              }
            : prev
        );
        if (payload.reason === "referral" && payload.amount) {
          haptic("success");
          pushToast({
            type: "success",
            title: `+$${formatUsdt(payload.amount, 2)} USDT Referral Bonus!`,
            message: "Your invited friend completed the verification requirements.",
          });
        }
      } else if (type === "task_updated") {
        refreshTasks();
        if (payload.action === "created") {
          haptic("light");
          pushToast({
            type: "info",
            title:
              payload.platform === "twitter"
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

        if (payload.status === "approved") {
          haptic("success");
          pushToast({
            type: "success",
            title: `Payout #${payload.id} Paid!`,
            message: "Your USDT (BEP-20) withdrawal has been sent.",
            actionLabel: payload.tx_hash ? "View on BscScan" : undefined,
            onAction: payload.tx_hash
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
    [pushToast, refreshTasks, refreshWithdrawals]
  );

  const { wsStatus } = useRealtime({
    token,
    enabled: Boolean(token) && phase !== "banned",
    onEvent: handleRealtimeEvent,
    onRefreshToken: refreshAuthToken,
    onBanned: () => setPhase("banned"),
  });

  const handleForceJoinVerify = async () => {
    const res = await api.verifyForceJoin();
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

  const handleRecheckForceJoinFromProfile = async () => {
    try {
      const res = await api.verifyForceJoin();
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
  };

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
      <div className="min-h-screen flex items-center justify-center px-5">
        <div className="tm-card p-6 max-w-sm w-full text-center">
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
            className="mt-5 w-full tm-btn-emerald py-3 px-4 text-sm flex items-center justify-center gap-2"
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
        missing={missingChannels}
        onVerify={handleForceJoinVerify}
      />
    );
  }

  const animationsEnabled = Boolean(preferences.animations);

  return (
    <>
      <AppShell
        activeTab={activeTab}
        onSelectTab={setActiveTab}
        balance={user?.balance ?? 0}
        availableTasksCount={tasksData.available.length}
        wsStatus={wsStatus}
        showDuplicateIpNotice={showDuplicateIpNotice}
        onDismissDuplicateIpNotice={handleDismissDuplicateIp}
        animationsEnabled={animationsEnabled}
      >
        <AnimatePresence mode="wait">
          {activeTab === "home" && (
            <motion.div
              key="tab-home"
              initial={animationsEnabled ? { opacity: 0, x: -8 } : false}
              animate={{ opacity: 1, x: 0 }}
              exit={animationsEnabled ? { opacity: 0, x: 8 } : undefined}
              transition={{ duration: 0.18 }}
            >
              <HomePage
                loading={!user}
                user={user}
                settings={settings}
                referrals={referrals}
                xAccount={xAccount}
                recentPayouts={recentPayouts}
                monitoringTasks={tasksData.monitoring}
                serverOffsetMs={serverOffsetMs}
                animationsEnabled={animationsEnabled}
                onNavigateTasks={() => {
                  setTasksSubTab("available");
                  setActiveTab("tasks");
                }}
                onNavigateMonitoring={() => {
                  setTasksSubTab("monitoring");
                  setActiveTab("tasks");
                }}
                onNavigatePayout={() => setActiveTab("payout")}
                onOpenXConnect={() => setXModalOpen(true)}
                onToast={pushToast}
              />
            </motion.div>
          )}

          {activeTab === "tasks" && (
            <motion.div
              key="tab-tasks"
              initial={animationsEnabled ? { opacity: 0, x: -8 } : false}
              animate={{ opacity: 1, x: 0 }}
              exit={animationsEnabled ? { opacity: 0, x: 8 } : undefined}
              transition={{ duration: 0.18 }}
            >
              <TasksPage
                loading={tasksLoading}
                subTab={tasksSubTab}
                onSubTabChange={setTasksSubTab}
                available={tasksData.available}
                monitoring={tasksData.monitoring}
                history={tasksData.history}
                xAccount={xAccount}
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
                onToast={pushToast}
                animationsEnabled={animationsEnabled}
              />
            </motion.div>
          )}

          {activeTab === "payout" && (
            <motion.div
              key="tab-payout"
              initial={animationsEnabled ? { opacity: 0, x: -8 } : false}
              animate={{ opacity: 1, x: 0 }}
              exit={animationsEnabled ? { opacity: 0, x: 8 } : undefined}
              transition={{ duration: 0.18 }}
            >
              <PayoutPage
                user={user}
                settings={settings}
                withdrawals={withdrawals}
                animationsEnabled={animationsEnabled}
                onWalletUpdated={(wallet_bep20) =>
                  setUser((prev) => (prev ? { ...prev, wallet_bep20 } : prev))
                }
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
            </motion.div>
          )}

          {activeTab === "profile" && (
            <motion.div
              key="tab-profile"
              initial={animationsEnabled ? { opacity: 0, x: -8 } : false}
              animate={{ opacity: 1, x: 0 }}
              exit={animationsEnabled ? { opacity: 0, x: 8 } : undefined}
              transition={{ duration: 0.18 }}
            >
              <ProfilePage
                user={user}
                settings={settings}
                referrals={referrals}
                xAccount={xAccount}
                preferences={preferences}
                onPreferencesChange={setPreferences}
                onRecheckForceJoin={handleRecheckForceJoinFromProfile}
                onOpenXConnect={() => setXModalOpen(true)}
                onXAccountUpdated={handleXAccountUpdated}
                onToast={pushToast}
                animationsEnabled={animationsEnabled}
              />
            </motion.div>
          )}
        </AnimatePresence>
      </AppShell>

      <XConnectModal
        isOpen={xModalOpen}
        onClose={() => setXModalOpen(false)}
        onConnected={handleXAccountUpdated}
        onToast={pushToast}
        animationsEnabled={animationsEnabled}
      />
    </>
  );
}

export default function App() {
  const [preferences, setPreferences] = useState(DEFAULT_PREFS);
  return (
    <ToastProvider enabled={Boolean(preferences.toasts)}>
      <TaskMineApp preferences={preferences} setPreferences={setPreferences} />
    </ToastProvider>
  );
}
