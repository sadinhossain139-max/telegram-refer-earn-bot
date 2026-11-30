/**
 * Compute offset = serverTimeMs - clientTimeMs so countdown clocks never drift
 * even if the user's device clock is skewed.
 */
export function computeServerOffset(serverNowIso) {
  if (!serverNowIso) return 0;
  const serverMs = Date.parse(serverNowIso);
  if (!Number.isFinite(serverMs)) return 0;
  return serverMs - Date.now();
}

export function getCountdownState(expiresAtIso, stayHours, serverOffsetMs = 0) {
  const expiresMs = Date.parse(expiresAtIso);
  if (!Number.isFinite(expiresMs)) {
    return {
      formatted: "00:00:00",
      remainingMs: 0,
      progressPct: 100,
      isExpired: true,
    };
  }

  const nowMs = Date.now() + serverOffsetMs;
  const remainingMs = Math.max(0, expiresMs - nowMs);
  const totalMs = Math.max(1, Number(stayHours || 24) * 3600 * 1000);
  const elapsedMs = Math.max(0, totalMs - remainingMs);
  const progressPct = Math.min(100, Math.max(0, (elapsedMs / totalMs) * 100));

  const totalSec = Math.floor(remainingMs / 1000);
  const hours = Math.floor(totalSec / 3600);
  const minutes = Math.floor((totalSec % 3600) / 60);
  const seconds = totalSec % 60;

  const pad = (n) => String(n).padStart(2, "0");

  return {
    formatted: `${pad(hours)}:${pad(minutes)}:${pad(seconds)}`,
    remainingMs,
    progressPct,
    isExpired: remainingMs <= 0,
  };
}

export function formatUsdt(value, decimals = 4) {
  const num = Number(value || 0);
  if (!Number.isFinite(num)) return (0).toFixed(decimals);
  return num.toFixed(decimals);
}

export function formatShortDate(iso) {
  if (!iso) return "";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "";
  return d.toLocaleDateString(undefined, {
    month: "short",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });
}
