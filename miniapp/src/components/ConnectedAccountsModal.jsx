import {
  CheckCircle2,
  Link2,
  Loader2,
  PauseCircle,
  RefreshCw,
  X,
} from "lucide-react";
import { haptic } from "../lib/tg";
import { TikTokLogo } from "./BrandIcons";
import { Icon3D } from "./Icon3D";
import { XBrandIcon } from "./XConnectModal";

function formatRelativeAgo(iso) {
  if (!iso) return "Just now";
  const ms = Date.parse(iso);
  if (!Number.isFinite(ms)) return "Just now";
  const diffSec = Math.max(0, Math.floor((Date.now() - ms) / 1000));
  if (diffSec < 60) return "Just now";
  const mins = Math.floor(diffSec / 60);
  if (mins < 60) return `${mins}m ago`;
  const hrs = Math.floor(mins / 60);
  if (hrs < 24) return `${hrs}h ago`;
  const days = Math.floor(hrs / 24);
  return `${days}d ago`;
}

function formatNextSyncRemaining(nextSyncIso) {
  if (!nextSyncIso) return "Synced recently";
  const ms = Date.parse(nextSyncIso);
  if (!Number.isFinite(ms)) return "Synced recently";
  const remSec = Math.max(0, Math.floor((ms - Date.now()) / 1000));
  if (remSec <= 0) return "Ready to sync";
  const days = Math.floor(remSec / 86400);
  const hours = Math.floor((remSec % 86400) / 3600);
  if (days > 0) return `Next sync in ${days}d ${hours}h`;
  const mins = Math.max(1, Math.floor((remSec % 3600) / 60));
  return hours > 0 ? `Next sync in ${hours}h ${mins}m` : `Next sync in ${mins}m`;
}

export function ConnectedAccountsModal({
  open,
  onClose,
  xAccount,
  tiktokAccount,
  xEnabled = true,
  tiktokEnabled = true,
  syncingX = false,
  syncingTikTok = false,
  onOpenXConnect,
  onOpenTikTokConnect,
  onSyncX,
  onSyncTikTok,
}) {
  if (!open) return null;

  const canSyncX = Boolean(
    xAccount &&
      (xAccount.can_sync_now ||
        (xAccount.next_sync_at && Date.parse(xAccount.next_sync_at) <= Date.now()))
  );
  const canSyncTikTok = Boolean(
    tiktokAccount &&
      (tiktokAccount.can_sync_now ||
        (tiktokAccount.next_sync_at &&
          Date.parse(tiktokAccount.next_sync_at) <= Date.now()))
  );

  return (
    <div
      className="fixed inset-0 z-50 flex items-end sm:items-center justify-center bg-black/65 backdrop-blur-sm p-2 sm:p-4"
      onClick={onClose}
    >
      <div
        className="w-full max-w-md max-h-[88vh] overflow-y-auto tm-glass-card border border-emerald-400/25 rounded-3xl p-4 sm:p-5 space-y-4 shadow-2xl"
        onClick={(e) => e.stopPropagation()}
      >
        {/* Header */}
        <div className="flex items-center justify-between gap-2">
          <div className="flex items-center gap-2.5">
            <div className="w-9 h-9 rounded-xl bg-emerald-500/15 border border-emerald-400/35 flex items-center justify-center text-emerald-400 shrink-0">
              <Link2 className="w-4 h-4" />
            </div>
            <div>
              <h2 className="text-[15.5px] font-extrabold text-[var(--tm-text-primary)] leading-tight">
                Connected Accounts
              </h2>
              <p className="text-[11px] text-[var(--tm-text-secondary)]">
                Link social accounts to unlock high-paying social tasks
              </p>
            </div>
          </div>
          <button
            type="button"
            onClick={() => {
              haptic("light");
              onClose();
            }}
            className="w-8 h-8 rounded-full bg-white/10 hover:bg-white/15 flex items-center justify-center text-[var(--tm-text-primary)] active:scale-95"
            aria-label="Close modal"
          >
            <X className="w-4 h-4" />
          </button>
        </div>

        {/* Provider 1: X (Twitter) */}
        <div className="rounded-2xl bg-black/15 border border-white/10 p-3.5 space-y-3">
          <div className="flex items-center justify-between gap-2">
            <div className="flex items-center gap-2.5 min-w-0">
              <Icon3D name="x-3d" alt="X Account" className="w-10 h-10 shrink-0" />
              <div className="min-w-0">
                <div className="flex items-center gap-1.5 flex-wrap">
                  <span className="text-[13.5px] font-extrabold text-[var(--tm-text-primary)]">
                    X (Twitter)
                  </span>
                  {xAccount ? (
                    <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full bg-emerald-500/15 border border-emerald-400/35 text-[10px] font-bold text-emerald-400">
                      <CheckCircle2 className="w-3 h-3" />
                      Verified ✓
                    </span>
                  ) : !xEnabled ? (
                    <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full bg-amber-400/15 border border-amber-400/35 text-[10px] font-bold text-amber-400">
                      <PauseCircle className="w-3 h-3" />
                      Currently Paused
                    </span>
                  ) : null}
                </div>
                <p className="text-[11px] text-[var(--tm-text-secondary)] truncate">
                  {xAccount
                    ? `@${xAccount.x_username}`
                    : "Follow, Like & Repost tasks"}
                </p>
              </div>
            </div>

            {!xAccount && xEnabled && (
              <button
                type="button"
                onClick={() => {
                  haptic("medium");
                  onClose();
                  onOpenXConnect?.();
                }}
                className="tm-btn-3d-emerald px-3.5 py-2 text-[11.5px] inline-flex items-center gap-1.5 shrink-0"
              >
                <XBrandIcon className="w-3 h-3" />
                Connect
              </button>
            )}
          </div>

          {xAccount && (
            <>
              <div className="grid grid-cols-3 gap-2 pt-1 border-t border-white/10">
                <div className="rounded-xl bg-black/15 px-2.5 py-1.5">
                  <div className="text-[9.5px] uppercase tracking-wider text-[var(--tm-text-secondary)] font-bold">
                    Followers
                  </div>
                  <div className="text-[12.5px] font-extrabold text-[var(--tm-text-primary)]">
                    {Number(xAccount.followers_count || 0).toLocaleString()}
                  </div>
                </div>
                <div className="rounded-xl bg-black/15 px-2.5 py-1.5">
                  <div className="text-[9.5px] uppercase tracking-wider text-[var(--tm-text-secondary)] font-bold">
                    Age
                  </div>
                  <div className="text-[12.5px] font-extrabold text-[var(--tm-text-primary)]">
                    {Number(xAccount.account_age_days || 0)}d
                  </div>
                </div>
                <div className="rounded-xl bg-black/15 px-2.5 py-1.5">
                  <div className="text-[9.5px] uppercase tracking-wider text-[var(--tm-text-secondary)] font-bold">
                    Synced
                  </div>
                  <div className="text-[11px] font-bold text-[var(--tm-text-primary)] truncate">
                    {formatRelativeAgo(xAccount.last_synced_at)}
                  </div>
                </div>
              </div>

              <div className="flex items-center justify-between gap-2">
                <span className="text-[10.5px] text-[var(--tm-text-secondary)]">
                  {canSyncX ? "Profile stats ready to refresh" : formatNextSyncRemaining(xAccount.next_sync_at)}
                </span>
                <button
                  type="button"
                  disabled={!canSyncX || syncingX}
                  onClick={onSyncX}
                  className="px-3 py-1.5 rounded-xl bg-emerald-500/15 border border-emerald-400/35 text-[11px] font-bold text-emerald-400 inline-flex items-center gap-1 disabled:opacity-45 active:scale-95"
                >
                  {syncingX ? (
                    <Loader2 className="w-3 h-3 animate-spin" />
                  ) : (
                    <RefreshCw className="w-3 h-3" />
                  )}
                  Sync
                </button>
              </div>
            </>
          )}
        </div>

        {/* Provider 2: TikTok */}
        <div className="rounded-2xl bg-black/15 border border-white/10 p-3.5 space-y-3">
          <div className="flex items-center justify-between gap-2">
            <div className="flex items-center gap-2.5 min-w-0">
              <Icon3D name="tiktok-3d" alt="TikTok Account" className="w-10 h-10 shrink-0" />
              <div className="min-w-0">
                <div className="flex items-center gap-1.5 flex-wrap">
                  <span className="text-[13.5px] font-extrabold text-[var(--tm-text-primary)]">
                    TikTok
                  </span>
                  {tiktokAccount ? (
                    <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full bg-emerald-500/15 border border-emerald-400/35 text-[10px] font-bold text-emerald-400">
                      <CheckCircle2 className="w-3 h-3" />
                      Verified ✓
                    </span>
                  ) : !tiktokEnabled ? (
                    <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full bg-amber-400/15 border border-amber-400/35 text-[10px] font-bold text-amber-400">
                      <PauseCircle className="w-3 h-3" />
                      Currently Paused
                    </span>
                  ) : null}
                </div>
                <p className="text-[11px] text-[var(--tm-text-secondary)] truncate">
                  {tiktokAccount
                    ? `@${tiktokAccount.tt_username}`
                    : "Follow & Video Like tasks"}
                </p>
              </div>
            </div>

            {!tiktokAccount && tiktokEnabled && (
              <button
                type="button"
                onClick={() => {
                  haptic("medium");
                  onClose();
                  onOpenTikTokConnect?.();
                }}
                className="tm-btn-3d-emerald px-3.5 py-2 text-[11.5px] inline-flex items-center gap-1.5 shrink-0"
              >
                <TikTokLogo className="w-3 h-3" />
                Connect
              </button>
            )}
          </div>

          {tiktokAccount && (
            <>
              <div className="grid grid-cols-3 gap-2 pt-1 border-t border-white/10">
                <div className="rounded-xl bg-black/15 px-2.5 py-1.5">
                  <div className="text-[9.5px] uppercase tracking-wider text-[var(--tm-text-secondary)] font-bold">
                    Followers
                  </div>
                  <div className="text-[12.5px] font-extrabold text-[var(--tm-text-primary)]">
                    {Number(tiktokAccount.followers_count || 0).toLocaleString()}
                  </div>
                </div>
                <div className="rounded-xl bg-black/15 px-2.5 py-1.5">
                  <div className="text-[9.5px] uppercase tracking-wider text-[var(--tm-text-secondary)] font-bold">
                    Videos
                  </div>
                  <div className="text-[12.5px] font-extrabold text-[var(--tm-text-primary)]">
                    {Number(tiktokAccount.video_count || 0).toLocaleString()}
                  </div>
                </div>
                <div className="rounded-xl bg-black/15 px-2.5 py-1.5">
                  <div className="text-[9.5px] uppercase tracking-wider text-[var(--tm-text-secondary)] font-bold">
                    Synced
                  </div>
                  <div className="text-[11px] font-bold text-[var(--tm-text-primary)] truncate">
                    {formatRelativeAgo(tiktokAccount.last_synced_at)}
                  </div>
                </div>
              </div>

              <div className="flex items-center justify-between gap-2">
                <span className="text-[10.5px] text-[var(--tm-text-secondary)]">
                  {canSyncTikTok
                    ? "Profile stats ready to refresh"
                    : formatNextSyncRemaining(tiktokAccount.next_sync_at)}
                </span>
                <button
                  type="button"
                  disabled={!canSyncTikTok || syncingTikTok}
                  onClick={onSyncTikTok}
                  className="px-3 py-1.5 rounded-xl bg-emerald-500/15 border border-emerald-400/35 text-[11px] font-bold text-emerald-400 inline-flex items-center gap-1 disabled:opacity-45 active:scale-95"
                >
                  {syncingTikTok ? (
                    <Loader2 className="w-3 h-3 animate-spin" />
                  ) : (
                    <RefreshCw className="w-3 h-3" />
                  )}
                  Sync
                </button>
              </div>
            </>
          )}
        </div>
      </div>
    </div>
  );
}
