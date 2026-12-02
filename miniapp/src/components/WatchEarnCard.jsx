import { useEffect, useRef, useState } from "react";
import { Clock, Loader2, Play, Sparkles } from "lucide-react";
import { useAdsgramController } from "../hooks/useAdsgram";
import { haptic } from "../lib/tg";
import { Icon3D } from "./Icon3D";

function formatMMSS(totalSeconds) {
  const s = Math.max(0, Math.floor(Number(totalSeconds || 0)));
  const mins = Math.floor(s / 60);
  const secs = s % 60;
  return `${String(mins).padStart(2, "0")}:${String(secs).padStart(2, "0")}`;
}

export function WatchEarnCard({
  adsStatus,
  compact = false,
  onFallbackRefresh,
  onToast,
}) {
  const rewarded = adsStatus?.rewarded;
  const blockId = String(rewarded?.block_id || "").trim();
  const isVisible = Boolean(adsStatus?.enabled && rewarded?.enabled && blockId);

  const { showAd } = useAdsgramController(isVisible ? blockId : "");

  const [cooldownSec, setCooldownSec] = useState(() =>
    Math.max(0, Number(rewarded?.cooldown_remaining_sec || 0))
  );
  const [phase, setPhase] = useState("idle"); // idle | loading | confirming
  const fallbackTimerRef = useRef(null);
  const prevUsedRef = useRef(Number(rewarded?.used_today || 0));

  // Sync cooldown whenever server/WS updates adsStatus
  useEffect(() => {
    const nextCd = Math.max(0, Number(rewarded?.cooldown_remaining_sec || 0));
    setCooldownSec(nextCd);
  }, [rewarded?.cooldown_remaining_sec, rewarded?.used_today]);

  // If WS already delivered the updated count while confirming, clear confirming immediately
  useEffect(() => {
    const curUsed = Number(rewarded?.used_today || 0);
    if (phase === "confirming" && curUsed > prevUsedRef.current) {
      clearTimeout(fallbackTimerRef.current);
      setPhase("idle");
    }
    prevUsedRef.current = curUsed;
  }, [rewarded?.used_today, phase]);

  // 1-second live cooldown countdown
  useEffect(() => {
    if (cooldownSec <= 0) return undefined;
    const id = setInterval(() => {
      setCooldownSec((prev) => (prev > 1 ? prev - 1 : 0));
    }, 1000);
    return () => clearInterval(id);
  }, [cooldownSec > 0]);

  useEffect(() => {
    return () => {
      clearTimeout(fallbackTimerRef.current);
    };
  }, []);

  if (!isVisible) {
    return null;
  }

  const payout = Number(rewarded?.payout || 0);
  const dailyLimit = Math.max(1, Number(rewarded?.daily_limit || 15));
  const usedToday = Math.max(0, Number(rewarded?.used_today || 0));
  const remainingToday = Math.max(0, Number(rewarded?.remaining_today ?? dailyLimit - usedToday));
  const progressPct = Math.min(100, Math.round((usedToday / dailyLimit) * 100));

  const isLimitReached = remainingToday <= 0;
  const isCoolingDown = !isLimitReached && cooldownSec > 0;
  const isBusy = phase === "loading" || phase === "confirming";
  const canClick = !isLimitReached && !isCoolingDown && !isBusy;

  const handleWatch = async () => {
    if (!canClick) return;
    haptic("medium");
    prevUsedRef.current = usedToday;
    setPhase("loading");

    const res = await showAd();
    if (!res?.ok) {
      setPhase("idle");
      haptic("warning");
      const isNoFill =
        res?.reason === "no_fill" || res?.reason === "sdk_unavailable";
      onToast?.({
        type: "warning",
        title: isNoFill ? "No Ad Available" : "Ad Incomplete",
        message: isNoFill
          ? "No ad available right now — please try again shortly"
          : "Watch the full ad to receive your reward",
      });
      return;
    }

    // Ad finished: wait briefly for S2S webhook + WS event, with a 2.5s fallback refresh
    setPhase("confirming");
    clearTimeout(fallbackTimerRef.current);
    fallbackTimerRef.current = setTimeout(async () => {
      try {
        await onFallbackRefresh?.();
      } catch (_) {
        // Ignore fallback errors
      } finally {
        setPhase("idle");
      }
    }, 2500);
  };

  return (
    <section
      className={`tm-glass-card relative overflow-hidden border-gold/25 ring-1 ring-inset ring-emerald-400/15 ${
        compact ? "p-3.5 space-y-3" : "p-4 space-y-3.5"
      }`}
    >
      <div className="pointer-events-none absolute -top-12 -right-12 w-32 h-32 rounded-full bg-mint/15 blur-2xl" />
      <div className="pointer-events-none absolute -bottom-10 -left-10 w-28 h-28 rounded-full bg-gold/10 blur-2xl" />

      {/* Header */}
      <div className="relative z-10 flex items-start gap-3">
        <div className="relative shrink-0 flex items-center justify-center">
          <div className="pointer-events-none absolute inset-1 rounded-full bg-mint/20 blur-md" />
          <Icon3D
            name="watch-ads"
            alt="Watch & Earn"
            float
            glow="gold"
            className="relative z-10 w-12 h-12 shrink-0"
          />
        </div>
        <div className="min-w-0 flex-1 space-y-1">
          <div className="flex items-center justify-between gap-2">
            <h3 className="text-[15px] leading-tight font-extrabold text-white">
              Watch &amp; Earn USDT
            </h3>
            <span className="shrink-0 inline-flex items-center gap-1 px-2 py-0.5 rounded-full bg-gradient-to-r from-emeraldBrand/25 to-gold/15 border border-mint/40 text-[10px] font-mono font-bold text-mint whitespace-nowrap shadow-[0_0_16px_rgba(52,211,153,0.18)]">
              <Sparkles className="w-2.5 h-2.5 text-gold shrink-0" />
              <span>+${payout.toFixed(4)} / Ad</span>
            </span>
          </div>
          <p className="text-[11px] text-slate-300/85 leading-snug">
            {isCoolingDown
              ? `Next ad in ${formatMMSS(cooldownSec)}`
              : "Watch a short video for instant S2S USDT"}
          </p>
        </div>
      </div>

      {/* Daily Quota Bar */}
      <div className="relative z-10 space-y-1.5">
        <div className="flex items-center justify-between text-[11px]">
          <span className="font-semibold text-slate-300">
            {usedToday} / {dailyLimit} Watched Today
          </span>
          <span className="font-mono font-bold text-emerald-200/90">
            {remainingToday} left
          </span>
        </div>
        <div className="w-full h-2 rounded-full bg-[#0B1215]/90 border border-white/10 overflow-hidden p-[1px]">
          <div
            className="h-full rounded-full bg-gradient-to-r from-[#26A17B] via-[#34D399] to-[#6EE7B7] shadow-[0_0_12px_rgba(52,211,153,0.65)] transition-all duration-500"
            style={{ width: `${progressPct}%` }}
          />
        </div>
      </div>

      {/* Action Button */}
      <div className="relative z-10">
        {isLimitReached ? (
          <div className="w-full py-2.5 px-3 rounded-full bg-[#0B1215]/80 border border-white/10 text-center text-xs font-semibold text-slate-400">
            Daily Limit Reached &bull; Resets 00:00 UTC
          </div>
        ) : isCoolingDown ? (
          <div className="w-full py-2.5 px-3 rounded-full bg-[#0B1215]/80 border border-emerald-400/20 text-center text-xs font-mono font-bold text-slate-200 flex items-center justify-center gap-1.5">
            <Clock className="w-3.5 h-3.5 text-mint" />
            <span>Cooldown: {formatMMSS(cooldownSec)}</span>
          </div>
        ) : phase === "loading" ? (
          <button
            type="button"
            disabled
            className="w-full py-2.5 px-4 rounded-full bg-emeraldBrand/25 border border-mint/35 text-mint text-xs font-bold flex items-center justify-center gap-2 cursor-wait"
          >
            <Loader2 className="w-4 h-4 animate-spin" />
            <span>Loading Ad...</span>
          </button>
        ) : phase === "confirming" ? (
          <button
            type="button"
            disabled
            className="w-full py-2.5 px-4 rounded-full bg-emeraldBrand/20 border border-mint/40 text-mint text-xs font-bold flex items-center justify-center gap-2 cursor-wait"
          >
            <Loader2 className="w-4 h-4 animate-spin" />
            <span>Confirming Reward...</span>
          </button>
        ) : (
          <button
            type="button"
            onClick={handleWatch}
            className="w-full tm-btn-3d-emerald py-2.5 px-4 text-xs flex items-center justify-center gap-2"
          >
            <Play className="w-3.5 h-3.5 fill-current" />
            <span>Watch Ad &amp; Earn</span>
          </button>
        )}
      </div>
    </section>
  );
}
