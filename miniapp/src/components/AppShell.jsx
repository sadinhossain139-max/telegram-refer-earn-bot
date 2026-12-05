import { AnimatePresence, motion } from "framer-motion";
import {
  AlertTriangle,
  Gift,
  Home,
  ListChecks,
  Moon,
  Sun,
  User,
  Wallet,
  X,
} from "lucide-react";
import { useTheme } from "../context/ThemeContext";
import { haptic } from "../lib/tg";
import { RollingNumber } from "./RollingNumber";
import { TaskMineLogo } from "./TaskMineLogo";

const NAV_ITEMS = [
  { id: "home", label: "Home", icon: Home },
  { id: "tasks", label: "Tasks", icon: ListChecks },
  { id: "rewards", label: "Rewards", icon: Gift },
  { id: "payout", label: "Payout", icon: Wallet },
  { id: "profile", label: "Profile", icon: User },
];

export function AppShell({
  activeTab,
  onSelectTab,
  balance = 0,
  availableTasksCount = 0,
  unclaimedRewardsCount = 0,
  wsStatus = "connecting",
  showDuplicateIpNotice = false,
  onDismissDuplicateIpNotice,
  animationsEnabled = true,
  children,
}) {
  const { resolvedTheme, toggleQuickTheme } = useTheme();
  const isLight = resolvedTheme === "light";

  const wsDotClass =
    wsStatus === "connected"
      ? "bg-mint shadow-[0_0_8px_rgba(52,211,153,0.9)]"
      : wsStatus === "connecting"
      ? "bg-gold animate-pulse"
      : "bg-slate-500";

  return (
    <div className="tm-ambient-bg min-h-screen w-full">
      <div className="min-h-screen flex flex-col max-w-md mx-auto relative">
        {/* Persistent Glass Top Header */}
        <header className="tm-glass-header sticky top-0 z-30 pt-safe px-4 pb-2.5 bg-[#0B1215]/75 backdrop-blur-2xl border-b border-emerald-400/15 shadow-[0_8px_24px_rgba(0,0,0,0.35)]">
          <div className="flex items-center justify-between gap-2 pt-1">
            <div className="flex items-center gap-2.5 min-w-0">
              <div className="w-9 h-9 rounded-xl bg-gradient-to-br from-[#162830] to-[#0D171B] border border-emerald-400/25 shadow-[inset_0_1px_0_rgba(255,255,255,0.14),0_6px_16px_rgba(0,0,0,0.4)] flex items-center justify-center shrink-0">
                <TaskMineLogo size={24} />
              </div>
              <div className="min-w-0">
                <div className="flex items-center gap-2">
                  <span className="text-base font-extrabold tracking-tight text-white truncate">
                    Task Mine
                  </span>
                  <span
                    title={`Live sync: ${wsStatus}`}
                    className="relative inline-flex h-2 w-2 shrink-0"
                  >
                    {wsStatus === "connected" && (
                      <span className="animate-ping absolute inline-flex h-full w-full rounded-full bg-mint opacity-60" />
                    )}
                    <span
                      className={`relative inline-flex rounded-full h-2 w-2 ${wsDotClass}`}
                    />
                  </span>
                </div>
                <p className="text-[10px] font-medium text-emerald-300/75 tracking-wide uppercase">
                  Instant USDT Rewards
                </p>
              </div>
            </div>

            <div className="flex items-center gap-1.5 shrink-0">
              <button
                type="button"
                aria-label={isLight ? "Switch to dark mode" : "Switch to light mode"}
                onClick={() => {
                  haptic("selection");
                  toggleQuickTheme();
                }}
                className="w-8 h-8 rounded-full bg-gradient-to-b from-[#172830]/95 to-[#0D171B]/95 border border-emerald-400/25 hover:border-mint/55 flex items-center justify-center text-emerald-200 active:scale-95 transition-all"
              >
                {isLight ? (
                  <Moon className="w-3.5 h-3.5 text-slate-700" />
                ) : (
                  <Sun className="w-3.5 h-3.5 text-gold" />
                )}
              </button>

              <button
                type="button"
                onClick={() => {
                  haptic("light");
                  onSelectTab("payout");
                }}
                className="flex items-center gap-1.5 px-3 py-1.5 rounded-full bg-gradient-to-b from-[#172830]/95 to-[#0D171B]/95 border border-emerald-400/30 hover:border-mint/60 active:scale-95 transition-all shadow-[inset_0_1px_0_rgba(255,255,255,0.14),0_6px_16px_rgba(0,0,0,0.4)]"
              >
                <span className="w-2 h-2 rounded-full bg-mint shadow-[0_0_8px_rgba(52,211,153,0.9)]" />
                <RollingNumber
                  value={balance}
                  decimals={4}
                  prefix="$"
                  animate={animationsEnabled}
                  className="text-xs font-bold text-emerald-100 tabular-nums"
                />
              </button>
            </div>
          </div>
        </header>

        {/* Non-blocking Duplicate IP Gold Notice Banner */}
        <AnimatePresence>
          {showDuplicateIpNotice && (
            <motion.div
              initial={{ opacity: 0, y: -8 }}
              animate={{ opacity: 1, y: 0 }}
              exit={{ opacity: 0, height: 0, marginTop: 0 }}
              className="px-4 mt-3"
            >
              <div className="tm-glass-card flex items-start gap-2.5 p-3 border-[#F3BA2F]/35">
                <AlertTriangle className="w-4 h-4 text-gold shrink-0 mt-0.5" />
                <p className="text-xs text-amber-100/90 leading-snug flex-1">
                  Shared network detected — referral bonus skipped, but you can
                  complete tasks &amp; withdraw USDT normally!
                </p>
                <button
                  type="button"
                  aria-label="Dismiss notice"
                  onClick={() => {
                    haptic("light");
                    onDismissDuplicateIpNotice?.();
                  }}
                  className="text-amber-200/70 hover:text-amber-100 p-0.5"
                >
                  <X className="w-4 h-4" />
                </button>
              </div>
            </motion.div>
          )}
        </AnimatePresence>

        {/* Main Scrollable Content */}
        <main className="flex-1 px-4 pt-4 pb-28">{children}</main>

        {/* Floating Frosted-Glass 5-Tab Bottom Dock */}
        <nav className="fixed bottom-0 left-0 right-0 z-40 px-3 pb-safe pointer-events-none">
          <div className="max-w-md mx-auto pointer-events-auto mb-1.5">
            <div className="tm-bottom-dock grid grid-cols-5 gap-1 p-1.5 rounded-2xl bg-[#111C21]/85 backdrop-blur-xl border border-emerald-400/25 shadow-[inset_0_1px_0_rgba(255,255,255,0.16),0_16px_40px_rgba(0,0,0,0.68),0_0_24px_rgba(38,161,123,0.12)]">
              {NAV_ITEMS.map((item) => {
                const Icon = item.icon;
                const isActive = activeTab === item.id;
                return (
                  <button
                    key={item.id}
                    type="button"
                    onClick={() => {
                      if (!isActive) {
                        haptic("selection");
                        onSelectTab(item.id);
                      }
                    }}
                    className={`relative flex flex-col items-center justify-center py-2 px-0.5 rounded-xl transition-colors min-w-0 ${
                      isActive
                        ? "text-[#05110E]"
                        : "text-slate-400 hover:text-slate-200"
                    }`}
                  >
                    {isActive && (
                      <motion.div
                        layoutId="activeNavPill"
                        transition={{
                          type: "spring",
                          stiffness: 420,
                          damping: 32,
                        }}
                        className="absolute inset-0 rounded-xl tm-segmented-active"
                      />
                    )}

                    <div className="relative z-10 flex items-center justify-center">
                      <Icon
                        className="w-[19px] h-[19px]"
                        strokeWidth={isActive ? 2.4 : 2}
                      />
                      {item.id === "tasks" && availableTasksCount > 0 && (
                        <span
                          className={`absolute -top-1.5 -right-2.5 min-w-[16px] h-[16px] px-1 rounded-full text-[9px] font-extrabold flex items-center justify-center ${
                            isActive
                              ? "bg-[#0B1215] text-mint border border-mint/40"
                              : "bg-gold text-[#0B1215] shadow-gold-glow"
                          }`}
                        >
                          {availableTasksCount > 99 ? "99+" : availableTasksCount}
                        </span>
                      )}
                      {item.id === "rewards" && unclaimedRewardsCount > 0 && (
                        <span
                          className={`absolute -top-1.5 -right-2.5 min-w-[16px] h-[16px] px-1 rounded-full text-[9px] font-extrabold flex items-center justify-center animate-pulse ${
                            isActive
                              ? "bg-[#0B1215] text-gold border border-gold/50"
                              : "bg-gradient-to-r from-[#F3BA2F] to-[#34D399] text-[#05110E] shadow-gold-glow"
                          }`}
                        >
                          {unclaimedRewardsCount > 99 ? "99+" : unclaimedRewardsCount}
                        </span>
                      )}
                    </div>
                    <span className="relative z-10 mt-0.5 text-[10px] font-bold tracking-tight whitespace-nowrap truncate max-w-full">
                      {item.label}
                    </span>
                  </button>
                );
              })}
            </div>
          </div>
        </nav>
      </div>
    </div>
  );
}
