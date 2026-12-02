import { useEffect, useRef, useState } from "react";
import { haptic } from "../lib/tg";
import { Icon3D } from "./Icon3D";

export function AdsgramTaskCard({ adsStatus, onFallbackRefresh, onToast }) {
  const taskCfg = adsStatus?.task;
  const blockId = String(taskCfg?.block_id || "").trim();
  const remainingToday = Math.max(0, Number(taskCfg?.remaining_today || 0));
  const usedToday = Math.max(0, Number(taskCfg?.used_today || 0));
  const dailyLimit = Math.max(1, Number(taskCfg?.daily_limit || 20));
  const payout = Number(taskCfg?.payout || 0);

  const shouldRender = Boolean(
    adsStatus?.enabled && taskCfg?.enabled && blockId && remainingToday > 0
  );

  const [hasBanner, setHasBanner] = useState(true);
  const taskRef = useRef(null);
  const fallbackTimerRef = useRef(null);

  // Reset banner visibility if blockId changes
  useEffect(() => {
    setHasBanner(true);
  }, [blockId]);

  useEffect(() => {
    const el = taskRef.current;
    if (!shouldRender || !hasBanner || !el) return undefined;

    const handleReward = () => {
      haptic("success");
      onToast?.({
        type: "success",
        title: "Sponsored Task Submitted!",
        message: "Sponsored task submitted! Crediting reward...",
      });
      clearTimeout(fallbackTimerRef.current);
      fallbackTimerRef.current = setTimeout(() => {
        onFallbackRefresh?.();
      }, 2500);
    };

    const handleHide = () => {
      setHasBanner(false);
    };

    el.addEventListener("reward", handleReward);
    el.addEventListener("onBannerNotFound", handleHide);
    el.addEventListener("onError", handleHide);
    el.addEventListener("onTooLongSession", handleHide);

    return () => {
      el.removeEventListener("reward", handleReward);
      el.removeEventListener("onBannerNotFound", handleHide);
      el.removeEventListener("onError", handleHide);
      el.removeEventListener("onTooLongSession", handleHide);
      clearTimeout(fallbackTimerRef.current);
    };
  }, [shouldRender, hasBanner, blockId, onFallbackRefresh, onToast]);

  if (!shouldRender || !hasBanner) {
    return null;
  }

  return (
    <div className="space-y-2">
      <div className="flex items-center justify-between px-1">
        <span className="inline-flex items-center gap-1.5 text-[11px] font-bold uppercase tracking-wider text-mint">
          <Icon3D
            name="megaphone"
            alt="Sponsored Tasks"
            glow="gold"
            className="w-6 h-6"
          />
          <span>Sponsored Tasks</span>
        </span>
        <span className="px-2.5 py-0.5 rounded-full bg-emeraldBrand/15 border border-mint/30 text-[10px] font-mono font-semibold text-emerald-200">
          Sponsored &bull; {usedToday}/{dailyLimit} Today
        </span>
      </div>

      <adsgram-task
        ref={taskRef}
        data-block-id={blockId}
        data-debug="false"
        className="tm-adsgram-task"
      >
        <p slot="reward">+{payout.toFixed(4)} USDT</p>
        <div slot="button">Go</div>
        <div slot="claim">Claim</div>
        <div slot="done">Done ✓</div>
      </adsgram-task>
    </div>
  );
}
