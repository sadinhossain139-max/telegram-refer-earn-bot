import { useCallback, useEffect, useState } from "react";
import {
  AlertTriangle,
  ChevronDown,
  ChevronUp,
  Clock,
  RefreshCw,
  ShieldAlert,
  ShieldCheck,
} from "lucide-react";
import { api } from "../lib/api";
import { haptic } from "../lib/tg";
import { Icon3D } from "./Icon3D";

function formatHoldRemaining(seconds) {
  const s = Math.max(0, Math.floor(Number(seconds || 0)));
  if (s <= 0) return "Hold complete";
  const d = Math.floor(s / 86400);
  const h = Math.floor((s % 86400) / 3600);
  const m = Math.floor((s % 3600) / 60);
  if (d > 0) return `${d}d ${h}h left`;
  if (h > 0) return `${h}h ${m}m left`;
  return `${Math.max(1, m)}m left`;
}

export function AccountHealthCard() {
  const [health, setHealth] = useState(null);
  const [loading, setLoading] = useState(true);
  const [expanded, setExpanded] = useState(false);
  const [nowSec, setNowSec] = useState(() => Math.floor(Date.now() / 1000));
  const [fetchedAtSec, setFetchedAtSec] = useState(() => Math.floor(Date.now() / 1000));

  const loadHealth = useCallback(async () => {
    setLoading(true);
    try {
      const data = await api.getAccountHealth();
      setHealth(data);
      const t = Math.floor(Date.now() / 1000);
      setFetchedAtSec(t);
      setNowSec(t);
    } catch (_) {
      // Ignore transient errors
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    loadHealth();
  }, [loadHealth]);

  useEffect(() => {
    if (!expanded) return undefined;
    const id = setInterval(() => setNowSec(Math.floor(Date.now() / 1000)), 30000);
    return () => clearInterval(id);
  }, [expanded]);

  const warningCount = Number(health?.warning_count || 0);
  const maxWarnings = Math.max(1, Number(health?.max_warnings || 5));
  const activeWatches = Array.isArray(health?.active_watches) ? health.active_watches : [];
  const elapsed = Math.max(0, nowSec - fetchedAtSec);

  const isRestricted = warningCount >= maxWarnings;
  const isCaution = !isRestricted && warningCount > 0;
  const statusTone = isRestricted
    ? {
        badge: "bg-rose-500/15 border-rose-400/40 text-rose-400",
        barActive: "bg-rose-500 shadow-[0_0_8px_rgba(244,63,94,0.5)]",
        label: "Restricted",
        subtitle: "Max warnings reached — organic tasks & auto-payouts paused",
      }
    : isCaution
      ? {
          badge: "bg-amber-400/15 border-amber-400/40 text-amber-400",
          barActive: "bg-amber-400 shadow-[0_0_8px_rgba(251,191,36,0.5)]",
          label: "Caution",
          subtitle: "Stay joined in task channels for the full hold period",
        }
      : {
          badge: "bg-emerald-500/15 border-emerald-400/40 text-emerald-400",
          barActive: "bg-emerald-400",
          label: "Excellent Standing",
          subtitle: "Zero early-leave warnings • Full organic access",
        };

  return (
    <section className="tm-glass-card p-4 space-y-3">
      <div className="flex items-start justify-between gap-3">
        <div className="flex items-center gap-2.5 min-w-0">
          <Icon3D
            name="verified-shield"
            alt="Account Health"
            glow={isRestricted ? "none" : "emerald"}
            className="w-10 h-10 shrink-0"
          />
          <div className="min-w-0">
            <div className="flex items-center gap-2 flex-wrap">
              <h3 className="text-[14px] font-extrabold text-[var(--tm-text-primary)] leading-tight">
                Account Health
              </h3>
              <span
                className={`inline-flex items-center gap-1 rounded-full border px-2 py-0.5 text-[10px] font-extrabold ${statusTone.badge}`}
              >
                {isRestricted ? (
                  <ShieldAlert className="w-3 h-3" />
                ) : isCaution ? (
                  <AlertTriangle className="w-3 h-3" />
                ) : (
                  <ShieldCheck className="w-3 h-3" />
                )}
                {statusTone.label}
              </span>
            </div>
            <p className="text-[11px] text-[var(--tm-text-secondary)] mt-0.5">
              {statusTone.subtitle}
            </p>
          </div>
        </div>

        <button
          type="button"
          onClick={() => {
            haptic("light");
            loadHealth();
          }}
          disabled={loading}
          className="p-1.5 rounded-xl bg-white/5 hover:bg-white/10 text-[var(--tm-text-secondary)] active:scale-95"
          aria-label="Refresh account health"
        >
          <RefreshCw className={`w-3.5 h-3.5 ${loading ? "animate-spin text-emerald-400" : ""}`} />
        </button>
      </div>

      {/* 5-Segment Health Bar */}
      <div className="space-y-1.5">
        <div className="flex items-center justify-between text-[11px]">
          <span className="font-bold text-[var(--tm-text-secondary)]">Early-Leave Warnings</span>
          <span className="font-mono font-extrabold text-[var(--tm-text-primary)]">
            {warningCount}/{maxWarnings} Warnings
          </span>
        </div>
        <div
          className="grid gap-1.5"
          style={{ gridTemplateColumns: `repeat(${Math.min(maxWarnings, 10)}, minmax(0, 1fr))` }}
        >
          {Array.from({ length: Math.min(maxWarnings, 10) }).map((_, idx) => {
            const filled = idx < warningCount;
            return (
              <div
                key={idx}
                className={`h-2 rounded-full transition-all ${
                  filled
                    ? warningCount >= maxWarnings - 1
                      ? "bg-rose-500 shadow-[0_0_8px_rgba(244,63,94,0.45)]"
                      : "bg-amber-400 shadow-[0_0_8px_rgba(251,191,36,0.45)]"
                    : warningCount === 0
                      ? "bg-emerald-400/75"
                      : "bg-white/10"
                }`}
              />
            );
          })}
        </div>
      </div>

      {/* Expandable Active Retention Holds */}
      <div className="pt-1 border-t border-white/10">
        <button
          type="button"
          onClick={() => {
            haptic("selection");
            setExpanded((v) => !v);
          }}
          className="w-full flex items-center justify-between gap-2 py-1 text-left"
        >
          <span className="inline-flex items-center gap-1.5 text-[12px] font-extrabold text-[var(--tm-text-primary)]">
            <Clock className="w-3.5 h-3.5 text-emerald-400" />
            Active Retention Holds ({activeWatches.length})
          </span>
          {expanded ? (
            <ChevronUp className="w-4 h-4 text-[var(--tm-text-secondary)]" />
          ) : (
            <ChevronDown className="w-4 h-4 text-[var(--tm-text-secondary)]" />
          )}
        </button>

        {expanded && (
          <div className="mt-2 space-y-1.5">
            {activeWatches.length === 0 ? (
              <div className="rounded-xl bg-black/15 border border-white/10 p-3 text-center text-[11.5px] text-[var(--tm-text-secondary)]">
                No active channel holds right now. You&apos;re all clear!
              </div>
            ) : (
              activeWatches.map((w) => {
                const rem = Math.max(0, Number(w.seconds_remaining || 0) - elapsed);
                return (
                  <div
                    key={w.id}
                    className="rounded-xl bg-black/15 border border-emerald-400/20 px-3 py-2 flex items-center justify-between gap-2"
                  >
                    <div className="min-w-0">
                      <div className="text-[12px] font-bold text-[var(--tm-text-primary)] truncate">
                        {w.task_title}
                      </div>
                      <div className="text-[10.5px] text-[var(--tm-text-secondary)]">
                        Reward: +${Number(w.reward_usdt || 0).toFixed(4)} USDT • {w.retention_hours}h hold
                      </div>
                    </div>
                    <span className="shrink-0 rounded-full bg-emerald-500/15 border border-emerald-400/35 px-2.5 py-0.5 text-[10.5px] font-extrabold text-emerald-400">
                      Stay joined: {formatHoldRemaining(rem)}
                    </span>
                  </div>
                );
              })
            )}
          </div>
        )}
      </div>
    </section>
  );
}
