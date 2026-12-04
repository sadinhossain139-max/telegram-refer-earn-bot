import { useCallback, useEffect, useMemo, useState } from "react";
import confetti from "canvas-confetti";
import { AnimatePresence, motion } from "framer-motion";
import {
  AlertCircle,
  ArrowRightLeft,
  Clock,
  Loader2,
  Lock,
  RefreshCw,
  Shield,
  Sparkles,
  X,
  Zap,
} from "lucide-react";
import { api } from "../lib/api";
import { haptic } from "../lib/tg";
import { Icon3D } from "./Icon3D";

function formatCountdown(isoTarget, nowMs) {
  if (!isoTarget) return "";
  const target = Date.parse(isoTarget);
  if (!Number.isFinite(target)) return "";
  const diffSec = Math.max(0, Math.floor((target - nowMs) / 1000));
  if (diffSec <= 0) return "Expired";
  const h = Math.floor(diffSec / 3600);
  const m = Math.floor((diffSec % 3600) / 60);
  const s = diffSec % 60;
  if (h > 0) return `${h}h ${String(m).padStart(2, "0")}m`;
  return `${m}m ${String(s).padStart(2, "0")}s`;
}

function fireGoldConfetti() {
  try {
    confetti({
      particleCount: 80,
      spread: 75,
      origin: { y: 0.68 },
      colors: ["#F3BA2F", "#34D399", "#26A17B", "#FFFFFF"],
      disableForReducedMotion: true,
    });
  } catch (_) {
    // Ignore confetti failure
  }
}

export function TMShopTab({
  onVaultUpdated,
  onToast,
  animationsEnabled = true,
}) {
  const [shop, setShop] = useState(null);
  const [loading, setLoading] = useState(true);
  const [swapInput, setSwapInput] = useState("1000");
  const [busyAction, setBusyAction] = useState(null);
  const [crateSpinning, setCrateSpinning] = useState(false);
  const [crateResult, setCrateResult] = useState(null);
  const [nowMs, setNowMs] = useState(() => Date.now());

  const fetchShop = useCallback(async (silent = false) => {
    if (!silent) setLoading(true);
    try {
      const res = await api.getTMShop();
      setShop(res);
    } catch (err) {
      if (!silent) {
        onToast?.({
          type: "error",
          title: "TM Vault Unavailable",
          message: err?.message || "Could not load TM Shop state.",
        });
      }
    } finally {
      setLoading(false);
    }
  }, [onToast]);

  useEffect(() => {
    fetchShop(false);
  }, [fetchShop]);

  // Live countdown ticker when booster is active
  useEffect(() => {
    if (!shop?.boost_active) return undefined;
    const id = setInterval(() => setNowMs(Date.now()), 1000);
    return () => clearInterval(id);
  }, [shop?.boost_active]);

  const tmBalance = Number(shop?.tm_balance || 0);
  const freezes = Number(shop?.streak_freezes || 0);
  const boostActive = Boolean(shop?.boost_active);
  const boostPct = Number(shop?.boost_pct || 0);
  const boostCountdown = formatCountdown(shop?.boost_expires_at, nowMs);

  const pool = shop?.swap_pool || {};
  const items = shop?.items || {};

  const rate = Number(pool.rate_tm_per_usdt || 10000);
  const minTm = Number(pool.min_tm || 500);
  const globalCap = Number(pool.global_cap_usdt || 10);
  const globalRem = Number(pool.global_remaining_usdt || 0);
  const poolPct = globalCap > 0 ? Math.min(100, Math.round((globalRem / globalCap) * 100)) : 0;

  const parsedSwapTm = Math.floor(Number(swapInput || 0));
  const estimatedUsdt =
    Number.isFinite(parsedSwapTm) && parsedSwapTm > 0 && rate > 0
      ? Number((parsedSwapTm / rate).toFixed(4))
      : 0;

  const sample1000Usdt = rate > 0 ? (1000 / rate).toFixed(2) : "0.10";

  const crateLimit = Number(items.crate_daily_limit || 3);
  const cratesOpened = Number(shop?.crates_opened_today || 0);
  const cratesLeft = Math.max(0, crateLimit - cratesOpened);

  const freezeCost = Number(items.freeze_cost || 100);
  const freezeMax = Number(items.freeze_max_hold || 3);
  const boosterCost = Number(items.booster_cost || 250);
  const boosterCfgPct = Number(items.booster_pct || 10);
  const boosterHours = Number(items.booster_hours || 24);
  const crateCost = Number(items.crate_cost || 50);

  const maxSwappableTm = useMemo(() => {
    const userRem = Number(pool.user_remaining_usdt ?? 0.5);
    const maxUsdtAllowed = Math.min(globalRem, userRem);
    const byCapTm = Math.floor(maxUsdtAllowed * rate);
    return Math.max(0, Math.min(Math.floor(tmBalance), byCapTm));
  }, [tmBalance, globalRem, pool.user_remaining_usdt, rate]);

  const handleSwap = async () => {
    if (busyAction || !parsedSwapTm || parsedSwapTm < minTm) return;
    setBusyAction("swap");
    haptic("medium");
    try {
      const res = await api.swapTMToUsdt(parsedSwapTm);
      if (res?.ok) {
        haptic("success");
        if (animationsEnabled) fireGoldConfetti();
        if (res.shop) setShop(res.shop);
        onVaultUpdated?.(res.shop || res);
        onToast?.({
          type: "success",
          title: "Swap Complete!",
          message: `Converted ${parsedSwapTm.toLocaleString()} TM -> +$${Number(res.usdt_received || 0).toFixed(4)} USDT.`,
        });
      }
    } catch (err) {
      haptic("error");
      onToast?.({
        type: "error",
        title: "Swap Failed",
        message: err?.message || "Could not complete TM swap.",
      });
    } finally {
      setBusyAction(null);
    }
  };

  const handleOpenCrate = async () => {
    if (busyAction || cratesLeft <= 0) return;
    setBusyAction("crate");
    setCrateSpinning(true);
    haptic("medium");
    try {
      const [res] = await Promise.all([
        api.openMysteryCrate(),
        new Promise((r) => setTimeout(r, animationsEnabled ? 650 : 120)),
      ]);
      if (res?.ok) {
        haptic("success");
        if (animationsEnabled) fireGoldConfetti();
        if (res.shop) setShop(res.shop);
        onVaultUpdated?.(res.shop || res);
        setCrateResult(res);
      }
    } catch (err) {
      haptic("error");
      onToast?.({
        type: "error",
        title: "Crate Unavailable",
        message: err?.message || "Could not open Mystery Crate.",
      });
    } finally {
      setCrateSpinning(false);
      setBusyAction(null);
    }
  };

  const handleBuyFreeze = async () => {
    if (busyAction) return;
    setBusyAction("freeze");
    haptic("medium");
    try {
      const res = await api.buyStreakFreeze();
      if (res?.ok) {
        haptic("success");
        if (res.shop) setShop(res.shop);
        onVaultUpdated?.(res.shop || res);
        onToast?.({
          type: "success",
          title: "Streak Freeze Purchased!",
          message: `You now hold ${res.streak_freezes}/${freezeMax} Streak Freeze Shields.`,
        });
      }
    } catch (err) {
      haptic("error");
      onToast?.({
        type: "error",
        title: "Purchase Failed",
        message: err?.message || "Could not purchase Streak Freeze.",
      });
    } finally {
      setBusyAction(null);
    }
  };

  const handleBuyBooster = async () => {
    if (busyAction) return;
    setBusyAction("booster");
    haptic("medium");
    try {
      const res = await api.buyRewardBooster();
      if (res?.ok) {
        haptic("success");
        if (animationsEnabled) fireGoldConfetti();
        if (res.shop) setShop(res.shop);
        onVaultUpdated?.(res.shop || res);
        onToast?.({
          type: "success",
          title: `+${boosterCfgPct}% Boost Activated!`,
          message: `Your task rewards & commissions are boosted for ${boosterHours}h!`,
        });
      }
    } catch (err) {
      haptic("error");
      onToast?.({
        type: "error",
        title: "Activation Failed",
        message: err?.message || "Could not activate Reward Booster.",
      });
    } finally {
      setBusyAction(null);
    }
  };

  if (loading && !shop) {
    return (
      <div className="space-y-3">
        <div className="tm-glass-card p-5 space-y-3">
          <div className="h-5 w-40 rounded tm-skeleton" />
          <div className="h-10 w-full rounded-xl tm-skeleton" />
        </div>
        <div className="tm-glass-card p-5 space-y-3">
          <div className="h-5 w-48 rounded tm-skeleton" />
          <div className="h-12 w-full rounded-xl tm-skeleton" />
        </div>
      </div>
    );
  }

  if (shop && !shop.enabled) {
    return (
      <section className="tm-glass-card p-6 text-center space-y-2 border-gold/30">
        <Lock className="w-7 h-7 text-gold mx-auto" />
        <h3 className="text-sm font-extrabold text-white">TM Vault Temporarily Paused</h3>
        <p className="text-xs text-slate-400">
          The TM Shop &amp; Exchange Pool is being updated by admin. Check back soon!
        </p>
      </section>
    );
  }

  return (
    <div className="space-y-4">
      {/* Top Header Banner */}
      <section className="tm-hero-gradient p-4 relative overflow-hidden">
        <div className="pointer-events-none absolute -top-10 -right-10 w-32 h-32 rounded-full bg-gold/20 blur-3xl" />
        <div className="relative z-10 flex items-center justify-between gap-3">
          <div className="flex items-center gap-3 min-w-0">
            <Icon3D
              name="tm-token"
              alt="TM Vault"
              float={animationsEnabled}
              glow="gold"
              className="w-14 h-14 shrink-0"
            />
            <div className="min-w-0">
              <p className="text-[10px] font-bold uppercase tracking-wider text-emerald-200/80">
                TM Token Vault
              </p>
              <p className="font-mono text-2xl font-extrabold text-gold tabular-nums leading-tight mt-0.5">
                {tmBalance.toLocaleString(undefined, { maximumFractionDigits: 2 })}{" "}
                <span className="text-xs font-extrabold text-amber-200">TM</span>
              </p>
              <div className="mt-1.5 flex items-center gap-1.5 flex-wrap">
                <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full bg-[#0B1215]/75 border border-mint/35 text-[10px] font-extrabold text-mint">
                  <Shield className="w-3 h-3" />
                  <span>x{freezes}</span>
                </span>
                {boostActive && (
                  <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full bg-gold/20 border border-gold/50 text-[10px] font-extrabold text-gold shadow-[0_0_12px_rgba(243,186,47,0.3)]">
                    <Zap className="w-3 h-3" />
                    <span>
                      +{boostPct}% &bull; {boostCountdown}
                    </span>
                  </span>
                )}
              </div>
            </div>
          </div>

          <button
            type="button"
            onClick={() => {
              haptic("light");
              fetchShop(false);
            }}
            className="p-2 rounded-xl bg-[#0B1215]/70 border border-white/10 text-slate-300 hover:text-white active:scale-95 transition-transform shrink-0"
            aria-label="Refresh TM Vault"
          >
            <RefreshCw className={`w-4 h-4 ${loading ? "animate-spin" : ""}`} />
          </button>
        </div>
      </section>

      {/* Card 1 — TM -> USDT Exchange Pool */}
      <section className="tm-glass-card p-4 space-y-3 border-gold/25">
        <div className="flex items-center justify-between gap-2">
          <div className="flex items-center gap-2.5 min-w-0">
            <Icon3D name="usdt-coin" alt="TM to USDT Swap" glow="gold" className="w-10 h-10 shrink-0" />
            <div className="min-w-0">
              <h3 className="text-sm font-extrabold text-white leading-tight">
                TM &rarr; USDT Exchange Pool
              </h3>
              <p className="text-[11px] text-slate-400">
                1,000 TM = <span className="font-mono font-bold text-mint">${sample1000Usdt} USDT</span>
              </p>
            </div>
          </div>
          <span className="px-2 py-0.5 rounded-full bg-gold/15 border border-gold/35 text-[9px] font-extrabold text-gold shrink-0">
            DAILY POOL
          </span>
        </div>

        {/* Daily Global Pool Meter */}
        <div className="p-3 rounded-2xl bg-[#0B1215]/80 border border-white/10 space-y-1.5">
          <div className="flex items-center justify-between text-[11px]">
            <span className="text-slate-400 font-semibold">Global Pool Remaining</span>
            <span className="font-mono font-extrabold text-mint tabular-nums">
              ${globalRem.toFixed(2)} / ${globalCap.toFixed(2)}
            </span>
          </div>
          <div className="h-2 w-full rounded-full bg-white/10 overflow-hidden">
            <div
              className="h-full rounded-full bg-gradient-to-r from-emeraldBrand via-mint to-gold transition-all duration-500"
              style={{ width: `${poolPct}%` }}
            />
          </div>
          <p className="text-[10px] text-slate-400 flex items-center justify-between">
            <span>Min: {minTm.toLocaleString()} TM</span>
            <span>Your Daily Limit: ${Number(pool.user_daily_cap_usdt || 0.5).toFixed(2)}</span>
          </p>
        </div>

        {pool.enabled === false ? (
          <div className="p-3 rounded-xl bg-gold/10 border border-gold/25 text-xs text-gold flex items-center gap-2">
            <AlertCircle className="w-4 h-4 shrink-0" />
            <span>USDT Swap Pool is currently paused by admin.</span>
          </div>
        ) : (
          <div className="space-y-2.5">
            <div className="relative">
              <input
                type="number"
                min={minTm}
                step="100"
                value={swapInput}
                onChange={(e) => setSwapInput(e.target.value)}
                placeholder={`Min ${minTm} TM`}
                className="w-full pl-3.5 pr-14 py-3 rounded-xl bg-[#0B1215] border border-white/15 focus:border-gold/60 font-mono text-sm font-bold text-white focus:outline-none"
              />
              <span className="absolute right-3.5 top-1/2 -translate-y-1/2 text-xs font-extrabold text-gold">
                TM
              </span>
            </div>

            <div className="grid grid-cols-4 gap-1.5">
              {[500, 1000, 2500].map((preset) => (
                <button
                  key={preset}
                  type="button"
                  onClick={() => {
                    haptic("selection");
                    setSwapInput(String(preset));
                  }}
                  className="py-1.5 rounded-full bg-[#0B1215]/85 border border-gold/25 hover:border-gold/60 text-[11px] font-extrabold text-gold active:scale-95 transition-all"
                >
                  {preset.toLocaleString()}
                </button>
              ))}
              <button
                type="button"
                onClick={() => {
                  haptic("selection");
                  setSwapInput(String(maxSwappableTm || minTm));
                }}
                className="py-1.5 rounded-full bg-[#0B1215]/85 border border-mint/30 hover:border-mint/60 text-[11px] font-extrabold text-mint active:scale-95 transition-all"
              >
                MAX
              </button>
            </div>

            <div className="flex items-center justify-between px-1 text-xs">
              <span className="text-slate-400">You Receive:</span>
              <span className="font-mono text-sm font-extrabold text-mint tabular-nums">
                +${estimatedUsdt.toFixed(4)} USDT
              </span>
            </div>

            <button
              type="button"
              disabled={
                busyAction !== null ||
                !Number.isFinite(parsedSwapTm) ||
                parsedSwapTm < minTm ||
                parsedSwapTm > tmBalance ||
                globalRem <= 0
              }
              onClick={handleSwap}
              className="w-full tm-btn-3d-gold py-3 px-4 text-xs font-extrabold flex items-center justify-center gap-2 disabled:opacity-45"
            >
              {busyAction === "swap" ? (
                <Loader2 className="w-4 h-4 animate-spin" />
              ) : (
                <ArrowRightLeft className="w-4 h-4" />
              )}
              <span>Swap to USDT</span>
            </button>
          </div>
        )}
      </section>

      {/* Card 2 — Lucky Mystery Crate */}
      {items.crate_enabled !== false && (
        <section className="tm-glass-card p-4 space-y-3 border-mint/25 relative overflow-hidden">
          <div className="flex items-center justify-between gap-3">
            <div className="flex items-center gap-3 min-w-0">
              <motion.div
                animate={crateSpinning ? { rotate: [0, -12, 12, -10, 10, 0], scale: [1, 1.12, 1] } : {}}
                transition={{ duration: 0.6, repeat: crateSpinning ? Infinity : 0 }}
                className="shrink-0"
              >
                <Icon3D
                  name="gift-box"
                  alt="Lucky Mystery Crate"
                  float={animationsEnabled && !crateSpinning}
                  glow="gold"
                  className="w-12 h-12"
                />
              </motion.div>
              <div className="min-w-0">
                <h3 className="text-sm font-extrabold text-white leading-tight">
                  Lucky Mystery Crate
                </h3>
                <p className="text-[11px] text-slate-400 mt-0.5">
                  Win up to <span className="font-bold text-gold">200 TM</span> or{" "}
                  <span className="font-bold text-mint">$0.10 USDT</span>!
                </p>
              </div>
            </div>
            <span className="px-2.5 py-1 rounded-full bg-mint/15 border border-mint/40 text-[10px] font-extrabold text-mint shrink-0 tabular-nums">
              {cratesLeft}/{crateLimit} left
            </span>
          </div>

          <button
            type="button"
            disabled={busyAction !== null || cratesLeft <= 0 || tmBalance < crateCost}
            onClick={handleOpenCrate}
            className="w-full tm-btn-3d-emerald py-3 px-4 text-xs font-extrabold flex items-center justify-center gap-2 disabled:opacity-45"
          >
            {busyAction === "crate" ? (
              <>
                <Loader2 className="w-4 h-4 animate-spin" />
                <span>Opening Crate...</span>
              </>
            ) : (
              <>
                <Sparkles className="w-4 h-4" />
                <span>Open Crate ({crateCost} TM)</span>
              </>
            )}
          </button>
        </section>
      )}

      {/* Card 3 — Power-Ups Grid */}
      <section className="grid grid-cols-2 gap-3">
        {/* Streak Freeze Shield */}
        <div className="tm-glass-card p-3.5 flex flex-col justify-between gap-3">
          <div className="space-y-2">
            <div className="flex items-center justify-between gap-1">
              <Icon3D
                name="verified-shield"
                alt="Streak Freeze Shield"
                glow="emerald"
                className="w-10 h-10 shrink-0"
              />
              <span className="px-2 py-0.5 rounded-full bg-mint/15 border border-mint/35 text-[9px] font-extrabold text-mint tabular-nums">
                Owned: {freezes}/{freezeMax}
              </span>
            </div>
            <div>
              <h4 className="text-xs font-extrabold text-white leading-tight">
                Streak Freeze Shield
              </h4>
              <p className="text-[10px] text-slate-400 mt-0.5 leading-snug">
                Auto-saves your streak if you miss 1 day
              </p>
            </div>
          </div>

          <button
            type="button"
            disabled={busyAction !== null || freezes >= freezeMax || tmBalance < freezeCost}
            onClick={handleBuyFreeze}
            className="w-full tm-btn-3d-emerald py-2 px-3 text-[11px] font-extrabold flex items-center justify-center gap-1 disabled:opacity-45"
          >
            {busyAction === "freeze" ? (
              <Loader2 className="w-3.5 h-3.5 animate-spin" />
            ) : (
              <span>{freezes >= freezeMax ? "Max Owned" : `Buy (${freezeCost} TM)`}</span>
            )}
          </button>
        </div>

        {/* 24h Reward Booster */}
        <div className="tm-glass-card p-3.5 flex flex-col justify-between gap-3">
          <div className="space-y-2">
            <div className="flex items-center justify-between gap-1">
              <Icon3D
                name="streak-bolt"
                alt="24h Reward Booster"
                glow="gold"
                className="w-10 h-10 shrink-0"
              />
              {boostActive ? (
                <span className="inline-flex items-center gap-0.5 px-2 py-0.5 rounded-full bg-gold/20 border border-gold/45 text-[9px] font-extrabold text-gold tabular-nums">
                  <Clock className="w-2.5 h-2.5" />
                  <span>{boostCountdown}</span>
                </span>
              ) : (
                <span className="px-2 py-0.5 rounded-full bg-gold/15 border border-gold/35 text-[9px] font-extrabold text-gold">
                  +{boosterCfgPct}% / {boosterHours}h
                </span>
              )}
            </div>
            <div>
              <h4 className="text-xs font-extrabold text-white leading-tight">
                {boosterHours}h +{boosterCfgPct}% Booster
              </h4>
              <p className="text-[10px] text-slate-400 mt-0.5 leading-snug">
                Boosts task rewards &amp; ref commissions
              </p>
            </div>
          </div>

          <button
            type="button"
            disabled={busyAction !== null || tmBalance < boosterCost}
            onClick={handleBuyBooster}
            className="w-full tm-btn-3d-gold py-2 px-3 text-[11px] font-extrabold flex items-center justify-center gap-1 disabled:opacity-45"
          >
            {busyAction === "booster" ? (
              <Loader2 className="w-3.5 h-3.5 animate-spin" />
            ) : (
              <span>{boostActive ? `Extend (${boosterCost} TM)` : `Activate (${boosterCost} TM)`}</span>
            )}
          </button>
        </div>
      </section>

      {/* Celebratory Mystery Crate Reveal Modal */}
      <AnimatePresence>
        {crateResult && (
          <motion.div
            initial={{ opacity: 0 }}
            animate={{ opacity: 1 }}
            exit={{ opacity: 0 }}
            className="fixed inset-0 z-50 bg-black/75 backdrop-blur-sm flex items-center justify-center p-5"
            onClick={() => setCrateResult(null)}
          >
            <motion.div
              initial={{ scale: 0.85, opacity: 0 }}
              animate={{ scale: 1, opacity: 1 }}
              exit={{ scale: 0.88, opacity: 0 }}
              transition={{ type: "spring", stiffness: 360, damping: 26 }}
              onClick={(e) => e.stopPropagation()}
              className="w-full max-w-xs tm-glass-card p-6 text-center space-y-4 border-gold/45 shadow-[0_0_48px_rgba(243,186,47,0.28)]"
            >
              <div className="flex justify-end">
                <button
                  type="button"
                  onClick={() => setCrateResult(null)}
                  className="p-1 rounded-lg bg-white/5 text-slate-400 hover:text-white"
                >
                  <X className="w-4 h-4" />
                </button>
              </div>
              <Icon3D
                name={crateResult.reward_type === "usdt" ? "usdt-coin" : "tm-token"}
                alt="Crate Reward"
                float
                glow="gold"
                className="w-20 h-20 mx-auto"
              />
              <div className="space-y-1">
                <span className="inline-block px-2.5 py-0.5 rounded-full bg-gold/20 border border-gold/45 text-[10px] font-extrabold uppercase tracking-wider text-gold">
                  {crateResult.label}
                </span>
                <p className="font-mono text-3xl font-extrabold text-white tabular-nums pt-1">
                  {crateResult.reward_type === "usdt"
                    ? `+$${Number(crateResult.reward_amount || 0).toFixed(4)}`
                    : `+${Number(crateResult.reward_amount || 0).toLocaleString()}`}
                  <span
                    className={`text-sm font-extrabold ml-1.5 ${
                      crateResult.reward_type === "usdt" ? "text-mint" : "text-gold"
                    }`}
                  >
                    {crateResult.reward_type === "usdt" ? "USDT" : "TM"}
                  </span>
                </p>
                <p className="text-xs text-slate-400">Credited directly to your vault!</p>
              </div>
              <button
                type="button"
                onClick={() => setCrateResult(null)}
                className="w-full tm-btn-3d-emerald py-2.5 text-xs font-extrabold"
              >
                Awesome!
              </button>
            </motion.div>
          </motion.div>
        )}
      </AnimatePresence>
    </div>
  );
}
