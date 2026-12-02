const BG_COLOR = "#0B1215";

let _hapticsEnabled = true;

export function getTelegramWebApp() {
  return typeof window !== "undefined" ? window.Telegram?.WebApp || null : null;
}

export function setHapticsEnabled(enabled) {
  _hapticsEnabled = Boolean(enabled);
}

export function isHapticsEnabled() {
  return _hapticsEnabled;
}

function applyViewportHeight(tg) {
  if (typeof document === "undefined") return;
  const h = tg?.viewportStableHeight || window.innerHeight;
  if (h && Number.isFinite(h)) {
    document.documentElement.style.setProperty(
      "--tg-viewport-stable-height",
      `${Math.round(h)}px`
    );
  }
}

export function initTelegramWebApp() {
  const tg = getTelegramWebApp();
  if (!tg) {
    applyViewportHeight(null);
    return null;
  }

  try {
    tg.ready();
    tg.expand();
  } catch (_) {
    // Ignore SDK version mismatches
  }

  try {
    const isLight =
      typeof document !== "undefined" &&
      document.documentElement?.dataset?.theme === "light";
    const bgHex = isLight ? "#F3F7F6" : BG_COLOR;
    const bottomHex = isLight ? "#FFFFFF" : BG_COLOR;
    if (typeof tg.setHeaderColor === "function") {
      tg.setHeaderColor(bgHex);
    }
    if (typeof tg.setBackgroundColor === "function") {
      tg.setBackgroundColor(bgHex);
    }
    if (typeof tg.setBottomBarColor === "function") {
      tg.setBottomBarColor(bottomHex);
    }
  } catch (_) {
    // Older Telegram clients may not support all color setters
  }

  applyViewportHeight(tg);

  try {
    tg.onEvent?.("viewportChanged", () => applyViewportHeight(tg));
  } catch (_) {
    // Ignore
  }

  return tg;
}

export function getInitData() {
  const tg = getTelegramWebApp();
  return tg?.initData || "";
}

export function getStartParam() {
  const tg = getTelegramWebApp();
  if (tg?.initDataUnsafe?.start_param) {
    return String(tg.initDataUnsafe.start_param);
  }
  if (typeof window !== "undefined") {
    const params = new URLSearchParams(window.location.search);
    return params.get("tgWebAppStartParam") || params.get("startapp") || null;
  }
  return null;
}

/**
 * Trigger Telegram HapticFeedback if enabled in user preferences.
 * Supported types: "light" | "medium" | "heavy" | "success" | "error" | "warning" | "selection"
 */
export function haptic(type = "light") {
  if (!_hapticsEnabled) return;
  const tg = getTelegramWebApp();
  const hf = tg?.HapticFeedback;
  if (!hf) return;

  try {
    if (type === "success" || type === "error" || type === "warning") {
      hf.notificationOccurred(type);
    } else if (type === "selection") {
      hf.selectionChanged();
    } else if (type === "medium" || type === "heavy" || type === "light") {
      hf.impactOccurred(type);
    } else {
      hf.impactOccurred("light");
    }
  } catch (_) {
    // Ignore unsupported haptic calls
  }
}

export function openTelegramLink(url) {
  if (!url) return;
  const tg = getTelegramWebApp();
  try {
    if (tg && typeof tg.openTelegramLink === "function" && url.includes("t.me/")) {
      tg.openTelegramLink(url);
      return;
    }
    if (tg && typeof tg.openLink === "function") {
      tg.openLink(url);
      return;
    }
  } catch (_) {
    // Fallback to browser window
  }
  window.open(url, "_blank", "noopener,noreferrer");
}

export function openExternalLink(url) {
  if (!url) return;
  const tg = getTelegramWebApp();
  try {
    if (tg && typeof tg.openLink === "function") {
      tg.openLink(url);
      return;
    }
  } catch (_) {
    // Fallback
  }
  window.open(url, "_blank", "noopener,noreferrer");
}

export function setupBackButton(isVisible, onBack) {
  const tg = getTelegramWebApp();
  const bb = tg?.BackButton;
  if (!bb) return () => {};

  const handler = () => {
    haptic("light");
    onBack?.();
  };

  try {
    if (isVisible) {
      bb.onClick(handler);
      bb.show();
    } else {
      bb.hide();
    }
  } catch (_) {
    // Ignore
  }

  return () => {
    try {
      bb.offClick(handler);
      bb.hide();
    } catch (_) {
      // Ignore
    }
  };
}

export async function copyToClipboard(text) {
  if (!text) return false;
  try {
    if (navigator.clipboard && navigator.clipboard.writeText) {
      await navigator.clipboard.writeText(text);
      return true;
    }
  } catch (_) {
    // Fallback below
  }
  try {
    const el = document.createElement("textarea");
    el.value = text;
    el.setAttribute("readonly", "");
    el.style.position = "fixed";
    el.style.opacity = "0";
    document.body.appendChild(el);
    el.select();
    const ok = document.execCommand("copy");
    document.body.removeChild(el);
    return ok;
  } catch (_) {
    return false;
  }
}
