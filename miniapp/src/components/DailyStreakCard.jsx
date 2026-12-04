import { useState } from "react";
import confetti from "canvas-confetti";
import { motion } from "framer-motion";
import { ArrowRight, Check, Flame, Loader2, Sparkles } from "lucide-react";

import { api } from "../lib/api";
import { haptic } from "../lib/tg";
import { Icon3D } from "./Icon3D";

function fireStreakConfetti() {
  try {
    confetti({
      particleCount: 60,
      spread: 72,
      origin: { y: 0.65 },
      colors: ["#F3BA2F", "#34D399", "#26A17B", "#FFFFFF"],
      disableForReducedMotion: true,
    });
  } catch (_) {
    // Ignore canvas errors in restricted webviews
  }
}

export function DailyStreakCard({
  streak,
  onStreakClaimed,
  onGoToTasks,
  onToast,
  animationsEnabled = true,
}) {
  const [claiming, setClaiming] = useState(false);

  if (!streak || !streak.enabled) {
    return null;
  }

  const streakDays = Number(streak.streak_days || 0);
  const todayReward = Number(streak.today_reward_tm || 10);
  const checkedIn = Boolean(streak.checked_in_today);
  const schedule = Array.isArray(streak.schedule) ? streak.schedule : [];
  const req = streak.requirement || {
    type: "none",
    required: 0,
    current: 0,
    met: true,
    description: "",
  };
  const canCheckIn = Boolean(streak.can_checkin && !checkedIn && req.met);

  const reqProgressPct =
    req.required > 0
      ? Math.min(100, Math.round((Number(req.current || 0) / req.required) * 100))
      : 100;

  const handleCheckIn = async () => {
    if (claiming || !canCheckIn) return;
    setClaiming(true);
    haptic("medium");
    try {
      const res = await api.claimDailyStreak();
      if (res?.ok) {
        haptic("success");
        if (animationsEnabled) fireStreakConfetti();
        onStreakClaimed?.(res);
        onToast?.({
          type: "success",
          title: `+${Number(res.reward_tm || todayReward)} TM Claimed!`,
          message: `Day ${res.streak_days} streak active — keep it going tomorrow!`,
        });
      }
    } catch (err) {
      haptic("error");
      onToast?.({
        type: "error",
        title: "Check-In Unavailable",
        message: err?.message || "Could not complete daily check-in right now.",
      });
    } finally {
      setClaiming(false);
    }
  };

  return (
    <motion.section
      initial={animationsEnabled ? { opacity: 0, y: 10 } : false}
      animate={{ opacity: 1, y: 0 }}
      className="tm-glass-card relative overflow-hidden p-4 space-y-3.5"
    >
      {/* Subtle gold & emerald specular sheen */}
      <div className="pointer-events-none absolute -top-12 -right-8 w-36 h-36 rounded-full bg-gold/15 blur-2xl" />
      <div className="pointer-events-none absolute -bottom-10 -left-8 w-32 h-32 rounded-full bg-mint/12 blur-2xl" />

      {/* Header */}
      <div className="relative z-10 flex items-center justify-between gap-3">
        <div className="flex items-center gap-3 min-w-0">
          <div className="relative shrink-0">
            <Icon3D
              name="streak-flame"
              alt="Daily Streak"
              float={animationsEnabled}
              glow="gold"
              className="w-12 h-12"
            />
          </div>
          <div className="min-w-0">
            <div className="flex items-center gap-1.5 flex-wrap">
              <h3 className="text-sm font-extrabold text-white tracking-tight">
                Daily Streak
              </h3>
              <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full bg-gold/15 border border-gold/35 text-[10px] font-extrabold text-gold tabular-nums">
                <Flame className="w-3 h-3 shrink-0" />
                <span>{streakDays}d Streak</span>
              </span>
              {Number(streak?.streak_freezes || 0) > 0 && (
                <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full bg-mint/15 border border-mint/35 text-[10px] font-extrabold text-mint tabular-nums">
                  <span>🛡️ {Number(streak.streak_freezes)} Shield</span>
                </span>
              )}
            </div>
            <p className="text-[11px] text-slate-400 mt-0.5 truncate">
              {streak?.freeze_will_apply ? (
                <span className="text-mint font-semibold">
                  🛡️ Freeze Shield ready — check in now to save your streak!
                </span>
              ) : (
                <>
                  Check in daily to mine <span className="font-bold text-mint">TM</span> tokens
                </>
              )}
            </p>
          </div>
        </div>

        {/* Today's TM Reward Pill */}
        <div className="shrink-0 inline-flex items-center gap-1.5 px-2.5 py-1.5 rounded-xl bg-[#0B1215]/75 border border-gold/30 shadow-inner">
          <Icon3D
            name="tm-token"
            alt="TM Token"
            glow="gold"
            className="w-5 h-5"
          />
          <span className="text-xs font-extrabold text-gold tabular-nums">
            +{todayReward} TM
          </span>
        </div>
      </div>

      {/* 7-Day Horizontal Milestone Row */}
      {schedule.length > 0 && (
        <div className="relative z-10 grid grid-cols-7 gap-1.5">
          {schedule.map((item) => {
            const isClaimed = item.status === "claimed";
            const isToday = item.status === "today";
            const isDay7 = Number(item.day) === 7;
            return (
              <div
                key={item.day}
                className={`flex flex-col items-center justify-center py-2 px-1 rounded-xl border text-center transition-all ${
                  isClaimed
                    ? "bg-emeraldBrand/20 border-mint/40 text-mint"
                    : isToday
                    ? "bg-gradient-to-b from-gold/25 to-emeraldBrand/20 border-gold/60 ring-1 ring-gold/40 shadow-[0_0_16px_rgba(243,186,47,0.22)]"
                    : "bg-[#0B1215]/60 border-white/10 text-slate-400"
                }`}
              >
                <span
                  className={`text-[9px] font-bold uppercase tracking-wider ${
                    isToday
                      ? "text-gold"
                      : isClaimed
                      ? "text-mint"
                      : "text-slate-400"
                  }`}
                >
                  D{item.day}
                </span>

                <div className="mt-1 h-4 flex items-center justify-center">
                  {isClaimed ? (
                    <span className="w-4 h-4 rounded-full bg-emeraldBrand text-white flex items-center justify-center">
                      <Check className="w-2.5 h-2.5 stroke-[3]" />
                    </span>
                  ) : (
                    <span
                      className={`text-[10px] font-extrabold tabular-nums ${
                        isToday || isDay7 ? "text-gold" : "text-slate-200"
                      }`}
                    >
                      +{item.reward_tm}
                    </span>
                  )}
                </div>
              </div>
            );
          })}
        </div>
      )}

      {/* Action / Status Footer */}
      <div className="relative z-10">
        {checkedIn ? (
          <div className="w-full py-2.5 px-3.5 rounded-xl bg-emeraldBrand/15 border border-mint/35 flex items-center justify-center gap-2 text-xs font-extrabold text-mint">
            <Sparkles className="w-4 h-4 shrink-0" />
            <span>Checked In Today ✓ • See you tomorrow!</span>
          </div>
        ) : !req.met ? (
          <div className="p-3 rounded-xl bg-[#0B1215]/75 border border-gold/25 space-y-2.5">
            <div className="flex items-center justify-between gap-2 text-[11px]">
              <span className="font-semibold text-slate-200">
                {req.description || "Complete today's activity to unlock check-in"}
              </span>
              <span className="font-mono font-bold text-gold shrink-0 tabular-nums">
                {req.current}/{req.required}
              </span>
            </div>
            <div className="h-1.5 w-full rounded-full bg-white/10 overflow-hidden">
              <div
                className="h-full rounded-full bg-gradient-to-r from-emeraldBrand via-mint to-gold transition-all duration-300"
                style={{ width: `${reqProgressPct}%` }}
              />
            </div>
            {onGoToTasks && (
              <button
                type="button"
                onClick={() => {
                  haptic("light");
                  onGoToTasks();
                }}
                className="w-full py-2 px-3 rounded-xl bg-emeraldBrand/20 hover:bg-emeraldBrand/30 border border-mint/35 text-xs font-extrabold text-mint flex items-center justify-center gap-1.5 active:scale-[0.98] transition-all"
              >
                <span>Go to Tasks</span>
                <ArrowRight className="w-3.5 h-3.5" />
              </button>
            )}
          </div>
        ) : (
          <button
            type="button"
            disabled={claiming}
            onClick={handleCheckIn}
            className="w-full tm-btn-3d-gold py-3 px-4 text-sm font-extrabold flex items-center justify-center gap-2 disabled:opacity-60"
          >
            {claiming ? (
              <>
                <Loader2 className="w-4 h-4 animate-spin" />
                <span>Claiming +{todayReward} TM...</span>
              </>
            ) : (
              <>
                <Icon3D
                  name="tm-token"
                  alt=""
                  glow="none"
                  className="w-5 h-5"
                />
                <span>Check In &amp; Claim +{todayReward} TM</span>
              </>
            )}
          </button>
        )}
      </div>
    </motion.section>
  );
}
