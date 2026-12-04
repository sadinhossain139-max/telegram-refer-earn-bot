import { useCallback, useEffect, useState } from "react";
import {
  Clock,
  Crown,
  Flame,
  Pickaxe,
  RefreshCw,
  Sparkles,
  Trophy,
  Users,
} from "lucide-react";
import { api } from "../lib/api";
import { haptic } from "../lib/tg";
import { Icon3D } from "./Icon3D";

function formatSprintCountdown(seconds) {
  const s = Math.max(0, Math.floor(Number(seconds || 0)));
  const d = Math.floor(s / 86400);
  const h = Math.floor((s % 86400) / 3600);
  const m = Math.floor((s % 3600) / 60);
  return `${d}d ${h}h ${m}m`;
}

function formatPrizeBadge(type, amount) {
  if (!amount || Number(amount) <= 0) return "—";
  if (String(type).toLowerCase() === "usdt") {
    return `$${Number(amount).toFixed(2)} USDT`;
  }
  return `+${Math.round(Number(amount))} TM`;
}

const PODIUM_STYLES = {
  1: {
    card: "border-amber-400/50 bg-gradient-to-br from-amber-500/20 via-amber-400/10 to-transparent",
    badge: "bg-amber-400 text-[#09120E]",
    crown: "text-amber-400",
    label: "#1 Gold",
  },
  2: {
    card: "border-slate-300/40 bg-gradient-to-br from-slate-300/15 via-slate-400/5 to-transparent",
    badge: "bg-slate-300 text-[#09120E]",
    crown: "text-slate-300",
    label: "#2 Silver",
  },
  3: {
    card: "border-orange-400/45 bg-gradient-to-br from-orange-500/20 via-orange-400/10 to-transparent",
    badge: "bg-orange-400 text-[#09120E]",
    crown: "text-orange-400",
    label: "#3 Bronze",
  },
};

export function WeeklySprintTab() {
  const [board, setBoard] = useState(null);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [subView, setSubView] = useState("referrers"); // 'referrers' | 'miners' | 'last_week'
  const [tickSec, setTickSec] = useState(0);

  const loadBoard = useCallback(async (isRefresh = false) => {
    if (isRefresh) setRefreshing(true);
    else setLoading(true);
    try {
      const data = await api.getSprintLeaderboard();
      setBoard(data);
      setTickSec(0);
    } catch (_) {
      // Ignore transient errors
    } finally {
      setLoading(false);
      setRefreshing(false);
    }
  }, []);

  useEffect(() => {
    loadBoard(false);
  }, [loadBoard]);

  useEffect(() => {
    const id = setInterval(() => setTickSec((s) => s + 30), 30000);
    return () => clearInterval(id);
  }, []);

  const secondsLeft = Math.max(0, Number(board?.seconds_remaining || 0) - tickSec);
  const activeList = subView === "miners" ? board?.miners || [] : board?.referrers || [];
  const podium = activeList.slice(0, 3);
  const rest = activeList.slice(3, 10);
  const lastWinners = board?.last_sprint_winners || [];

  const isMiners = subView === "miners";
  const myRank = isMiners ? board?.viewer_miner_rank : board?.viewer_ref_rank;
  const myScore = isMiners ? Number(board?.viewer_miner_score || 0) : Number(board?.viewer_ref_score || 0);
  const needed = isMiners
    ? Number(board?.viewer_miner_needed_for_top10 || 0)
    : Number(board?.viewer_ref_needed_for_top10 || 0);
  const unitLabel = isMiners ? "tasks" : "organic refs";

  return (
    <div className="space-y-4 pb-24">
      {/* Luminous Sprint Hero Banner */}
      <section className="tm-hero-gradient p-4">
        <div className="pointer-events-none absolute -top-10 -right-8 w-36 h-36 rounded-full bg-amber-400/20 blur-2xl" />
        <div className="relative z-10 flex items-center justify-between gap-3">
          <div className="min-w-0 flex-1 space-y-1.5">
            <div className="flex items-center gap-1.5 flex-wrap">
              <span className="inline-flex items-center gap-1 px-2.5 py-0.5 rounded-full bg-black/40 border border-amber-400/40 text-[10px] font-extrabold text-amber-300">
                <Flame className="w-3 h-3" />
                <span>{board?.week_key || "Weekly Sprint"}</span>
              </span>
              <span className="inline-flex items-center gap-1 px-2.5 py-0.5 rounded-full bg-emerald-500/20 border border-emerald-400/40 text-[10px] font-extrabold text-emerald-300">
                <Clock className="w-3 h-3" />
                <span>Ends in {formatSprintCountdown(secondsLeft)}</span>
              </span>
            </div>
            <h2 className="text-[16px] font-black text-[var(--tm-text-primary)] leading-tight">
              Weekly Sprint Arena
            </h2>
            <div className="inline-flex items-center gap-1.5 rounded-full bg-amber-400/15 border border-amber-400/35 px-2.5 py-0.5 text-[11px] font-extrabold text-amber-300">
              <Sparkles className="w-3 h-3" />
              <span>
                Pool: ${Number(board?.total_usdt_pool || 0).toFixed(2)} USDT +{" "}
                {Number(board?.total_tm_pool || 0).toLocaleString()} TM
              </span>
            </div>
          </div>

          <div className="relative shrink-0 flex items-center justify-center">
            <div className="pointer-events-none absolute inset-0 rounded-full bg-amber-400/25 blur-lg scale-110" />
            <Icon3D
              name="trophy-3d"
              alt="Weekly Sprint Trophy"
              float
              glow="gold"
              className="relative z-10 w-14 h-14 shrink-0"
            />
          </div>
        </div>
      </section>

      {/* Sub-Switcher Pills + Refresh */}
      <div className="flex items-center gap-1.5">
        <div className="flex-1 tm-segmented-bar grid grid-cols-3 gap-1 p-1">
          {[
            { id: "referrers", label: "Top Referrers", icon: Users },
            { id: "miners", label: "Top Miners", icon: Pickaxe },
            { id: "last_week", label: "Last Week", icon: Trophy },
          ].map((tab) => {
            const active = subView === tab.id;
            return (
              <button
                key={tab.id}
                type="button"
                onClick={() => {
                  if (!active) {
                    haptic("selection");
                    setSubView(tab.id);
                  }
                }}
                className={`py-2 px-1.5 rounded-xl text-[11px] font-extrabold whitespace-nowrap transition-all ${
                  active
                    ? "tm-segmented-active text-[#05110E]"
                    : "text-[var(--tm-text-secondary)]"
                }`}
              >
                {tab.label}
              </button>
            );
          })}
        </div>
        <button
          type="button"
          onClick={() => {
            haptic("light");
            loadBoard(true);
          }}
          disabled={refreshing}
          aria-label="Refresh sprint leaderboard"
          className="tm-glass-card p-2.5 text-[var(--tm-text-secondary)] hover:text-emerald-400 active:scale-95 disabled:opacity-50"
        >
          <RefreshCw className={`w-4 h-4 ${refreshing ? "animate-spin text-emerald-400" : ""}`} />
        </button>
      </div>

      {/* Main Leaderboard Content */}
      {loading && !board ? (
        <div className="space-y-3">
          <div className="tm-glass-card h-24 tm-skeleton" />
          <div className="tm-glass-card h-16 tm-skeleton" />
          <div className="tm-glass-card h-16 tm-skeleton" />
        </div>
      ) : subView === "last_week" ? (
        <div className="space-y-2.5">
          {lastWinners.length === 0 ? (
            <div className="tm-glass-card p-6 text-center space-y-2">
              <Trophy className="w-8 h-8 text-amber-400/60 mx-auto" />
              <p className="text-[13.5px] font-extrabold text-[var(--tm-text-primary)]">
                First Weekly Sprint in Progress!
              </p>
              <p className="text-[11.5px] text-[var(--tm-text-secondary)]">
                Winners are automatically settled and paid every Sunday at 23:59 UTC.
              </p>
            </div>
          ) : (
            <>
              <div className="text-[11.5px] font-bold text-[var(--tm-text-secondary)] px-1">
                Hall of Fame — Week {board?.last_week_key}
              </div>
              {lastWinners.map((w, idx) => (
                <div
                  key={`${w.category}-${w.rank}-${idx}`}
                  className="tm-glass-card px-3.5 py-2.5 flex items-center justify-between gap-2"
                >
                  <div className="flex items-center gap-2.5 min-w-0">
                    <span className="w-7 h-7 rounded-lg bg-amber-400/15 border border-amber-400/35 flex items-center justify-center text-[11px] font-black text-amber-300 shrink-0">
                      #{w.rank}
                    </span>
                    <div className="min-w-0">
                      <div className="text-[12.5px] font-extrabold text-[var(--tm-text-primary)] truncate">
                        {w.display_name} {w.is_me ? "(You)" : ""}
                      </div>
                      <div className="text-[10.5px] text-[var(--tm-text-secondary)]">
                        {w.category === "referrers" ? "Referrer Sprint" : "Miner Sprint"} •{" "}
                        {w.score} {w.category === "referrers" ? "refs" : "tasks"}
                      </div>
                    </div>
                  </div>
                  <span className="shrink-0 rounded-full bg-emerald-500/15 border border-emerald-400/35 px-2.5 py-0.5 text-[11px] font-extrabold text-emerald-400">
                    {formatPrizeBadge(w.prize_type, w.prize_amount)}
                  </span>
                </div>
              ))}
            </>
          )}
        </div>
      ) : activeList.length === 0 ? (
        <div className="tm-glass-card p-6 text-center space-y-2">
          <Trophy className="w-8 h-8 text-amber-400/70 mx-auto" />
          <p className="text-[14px] font-extrabold text-[var(--tm-text-primary)]">
            Claim the #1 Spot!
          </p>
          <p className="text-[12px] text-[var(--tm-text-secondary)]">
            {isMiners
              ? `Complete at least ${board?.min_miner_score || 5} valid tasks this week to qualify for USDT & TM prizes.`
              : `Invite at least ${board?.min_ref_score || 3} verified organic friends this week to win USDT & TM prizes.`}
          </p>
        </div>
      ) : (
        <>
          {/* Top 3 Podium Cards */}
          <div className="grid grid-cols-1 gap-2">
            {podium.map((entry) => {
              const st = PODIUM_STYLES[entry.rank] || PODIUM_STYLES[3];
              return (
                <div
                  key={entry.rank}
                  className={`tm-glass-card border p-3.5 flex items-center justify-between gap-3 ${st.card} ${
                    entry.is_me ? "ring-2 ring-emerald-400/70" : ""
                  }`}
                >
                  <div className="flex items-center gap-3 min-w-0">
                    <div
                      className={`w-9 h-9 rounded-xl flex items-center justify-center text-[12px] font-black shrink-0 ${st.badge}`}
                    >
                      #{entry.rank}
                    </div>
                    <div className="min-w-0">
                      <div className="flex items-center gap-1.5">
                        <Crown className={`w-3.5 h-3.5 shrink-0 ${st.crown}`} />
                        <span className="text-[13.5px] font-black text-[var(--tm-text-primary)] truncate">
                          {entry.display_name}
                        </span>
                        {entry.is_me && (
                          <span className="text-[10px] font-extrabold px-1.5 py-0.2 rounded-full bg-emerald-500/20 text-emerald-300">
                            YOU
                          </span>
                        )}
                      </div>
                      <div className="text-[11px] font-semibold text-[var(--tm-text-secondary)]">
                        {entry.score.toLocaleString()} {unitLabel}
                        {!entry.qualified && (
                          <span className="ml-1.5 text-amber-400">
                            (min {isMiners ? board?.min_miner_score : board?.min_ref_score} to qualify)
                          </span>
                        )}
                      </div>
                    </div>
                  </div>

                  <div className="text-right shrink-0">
                    <div className="rounded-full bg-emerald-500/20 border border-emerald-400/40 px-2.5 py-1 text-[11.5px] font-black text-emerald-300">
                      {formatPrizeBadge(entry.prize_type, entry.prize_amount)}
                    </div>
                  </div>
                </div>
              );
            })}
          </div>

          {/* Ranks #4 - #10 */}
          {rest.length > 0 && (
            <div className="space-y-1.5">
              {rest.map((entry) => (
                <div
                  key={entry.rank}
                  className={`tm-glass-card px-3.5 py-2.5 flex items-center justify-between gap-2 ${
                    entry.is_me ? "border-emerald-400/60 bg-emerald-500/10" : ""
                  }`}
                >
                  <div className="flex items-center gap-2.5 min-w-0">
                    <span className="w-7 h-7 rounded-lg bg-white/10 flex items-center justify-center text-[11.5px] font-extrabold text-[var(--tm-text-secondary)] shrink-0">
                      #{entry.rank}
                    </span>
                    <div className="min-w-0">
                      <div className="text-[12.5px] font-bold text-[var(--tm-text-primary)] truncate">
                        {entry.display_name} {entry.is_me ? "(You)" : ""}
                      </div>
                      <div className="text-[10.5px] text-[var(--tm-text-secondary)]">
                        {entry.score.toLocaleString()} {unitLabel}
                      </div>
                    </div>
                  </div>
                  <span className="shrink-0 rounded-full bg-amber-400/15 border border-amber-400/35 px-2.5 py-0.5 text-[11px] font-extrabold text-amber-300">
                    {formatPrizeBadge(entry.prize_type, entry.prize_amount)}
                  </span>
                </div>
              ))}
            </div>
          )}
        </>
      )}

      {/* Sticky Bottom "Your Sprint Position" Bar */}
      {subView !== "last_week" && board && (
        <div className="sticky bottom-20 z-20 tm-glass-card border border-emerald-400/40 px-4 py-3 shadow-xl backdrop-blur-xl">
          <div className="flex items-center justify-between gap-2">
            <div className="min-w-0">
              <div className="text-[10.5px] font-extrabold uppercase tracking-wider text-emerald-400">
                Your Sprint Position
              </div>
              <div className="text-[13px] font-black text-[var(--tm-text-primary)]">
                {myRank ? `Ranked #${myRank}` : "Not in Top 10 yet"} •{" "}
                <span className="text-emerald-400">
                  {myScore.toLocaleString()} {unitLabel}
                </span>
              </div>
            </div>
            <div className="text-right shrink-0">
              {myRank ? (
                <span className="inline-flex items-center gap-1 rounded-full bg-emerald-500/20 border border-emerald-400/40 px-2.5 py-1 text-[11px] font-extrabold text-emerald-300">
                  In Prize Zone 🏆
                </span>
              ) : (
                <span className="inline-flex items-center gap-1 rounded-full bg-amber-400/15 border border-amber-400/35 px-2.5 py-1 text-[11px] font-extrabold text-amber-300">
                  +{needed} more for Top 10
                </span>
              )}
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
