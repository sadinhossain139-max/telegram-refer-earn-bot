import { getDeviceHeaders, saveDeviceId } from "./deviceIdentity";

const API_BASE = "/api/app";

let _authToken = null;

export class BannedError extends Error {
  constructor(message = "Account suspended") {
    super(message);
    this.name = "BannedError";
    this.status = 403;
  }
}

export class ApiError extends Error {
  constructor(message, status, data = null) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.data = data;
  }
}

export function setAuthToken(token) {
  _authToken = token || null;
}

export function getAuthToken() {
  return _authToken;
}

async function request(path, options = {}) {
  const headers = {
    "Content-Type": "application/json",
    ...(options.headers || {}),
  };

  if (_authToken && !options.skipAuth) {
    headers.Authorization = `Bearer ${_authToken}`;
  }

  if (options.includeDeviceHeaders) {
    const devHeaders = await getDeviceHeaders();
    Object.assign(headers, devHeaders);
  }

  const controller = new AbortController();
  const timeoutMs = options.timeoutMs || 12000;
  const timer = setTimeout(() => controller.abort(), timeoutMs);

  let res;
  try {
    res = await fetch(`${API_BASE}${path}`, {
      ...options,
      credentials: "include",
      headers,
      signal: controller.signal,
    });
  } catch (err) {
    if (err?.name === "AbortError") {
      throw new ApiError("Request timed out. Please try again.", 408);
    }
    throw err;
  } finally {
    clearTimeout(timer);
  }

  const data = await res.json().catch(() => ({}));

  if (data?.device_id && typeof data.device_id === "string") {
    saveDeviceId(data.device_id).catch(() => {});
  }

  if (res.status === 403 && data?.error === "banned") {
    throw new BannedError();
  }

  if (!res.ok) {
    const msg =
      data?.message || data?.detail || data?.error || `Request failed (${res.status})`;
    throw new ApiError(msg, res.status, data);
  }

  return data;
}

export const api = {
  auth(initData, startParam = null) {
    return request("/auth", {
      method: "POST",
      skipAuth: true,
      includeDeviceHeaders: true,
      body: JSON.stringify({ initData, startParam }),
    });
  },

  bootstrap() {
    return request("/bootstrap", {
      method: "GET",
      includeDeviceHeaders: true,
    });
  },

  verifyForceJoin() {
    return request("/force-join/verify", { method: "POST" });
  },

  acceptTerms() {
    return request("/terms/accept", { method: "POST" });
  },

  getTasks() {
    return request("/tasks", {
      method: "GET",
      includeDeviceHeaders: true,
    });
  },

  startTask(taskId) {
    return request(`/tasks/${taskId}/start`, {
      method: "POST",
      body: JSON.stringify({}),
    });
  },

  verifyTask(taskId) {
    return request(`/tasks/${taskId}/verify`, {
      method: "POST",
      includeDeviceHeaders: true,
    });
  },

  saveWallet(methodOrAddress, maybeAddress) {
    const body =
      maybeAddress !== undefined
        ? { method: methodOrAddress, address: maybeAddress }
        : { method: "bep20", address: methodOrAddress, wallet_bep20: methodOrAddress };
    return request("/wallet", {
      method: "POST",
      body: JSON.stringify(body),
    });
  },

  getWithdrawals() {
    return request("/withdrawals", { method: "GET" });
  },

  requestWithdrawal(amount, method = "bep20") {
    return request("/withdrawals", {
      method: "POST",
      body: JSON.stringify({ amount, method }),
    });
  },

  createWithdrawal(amount, method = "bep20") {
    return request("/withdrawals", {
      method: "POST",
      body: JSON.stringify({ amount, method }),
    });
  },

  getPreferences() {
    return request("/settings/preferences", { method: "GET" });
  },

  savePreferences(prefs) {
    return request("/settings/preferences", {
      method: "POST",
      body: JSON.stringify(prefs),
    });
  },

  startXConnect(username) {
    return request("/x/connect/start", {
      method: "POST",
      body: JSON.stringify({ username }),
    });
  },

  verifyXConnect() {
    return request("/x/connect/verify", {
      method: "POST",
    });
  },

  syncXAccount() {
    return request("/x/sync", {
      method: "POST",
    });
  },

  startTikTokConnect(username) {
    return request("/tiktok/connect/start", {
      method: "POST",
      body: JSON.stringify({ username }),
    });
  },

  verifyTikTokConnect() {
    return request("/tiktok/connect/verify", {
      method: "POST",
    });
  },

  syncTikTokAccount() {
    return request("/tiktok/sync", {
      method: "POST",
    });
  },

  getSocialBindSessions() {
    return request("/social/bind-sessions", { method: "GET" });
  },

  startInstagramBind(username) {
    return request("/social/instagram/start-bind", {
      method: "POST",
      body: JSON.stringify({ username }),
    });
  },

  verifyInstagramBind(username) {
    return request("/social/instagram/verify-bind", {
      method: "POST",
      body: JSON.stringify({ username }),
    });
  },

  syncInstagramAccount() {
    return request("/social/instagram/sync", {
      method: "POST",
    });
  },

  getRewards() {
    return request("/rewards", { method: "GET" });
  },

  claimRefTier(tierId) {
    return request(`/rewards/claim/tier/${tierId}`, {
      method: "POST",
    });
  },

  claimQuest(questId) {
    return request(`/rewards/claim/quest/${questId}`, {
      method: "POST",
    });
  },

  getLeaderboard(category = "earners") {
    return request(`/leaderboard?category=${encodeURIComponent(category)}`, {
      method: "GET",
    });
  },

  getAdsStatus() {
    return request("/ads/status", { method: "GET" });
  },

  logInterstitialImpression() {
    return request("/ads/interstitial/log", { method: "POST" });
  },

  getStreakStatus() {
    return request("/streak/status", { method: "GET" });
  },

  claimDailyStreak() {
    return request("/streak/checkin", { method: "POST" });
  },

  updateNotificationPrefs(prefs) {
    return request("/notifications/preferences", {
      method: "PATCH",
      body: JSON.stringify(prefs),
    });
  },

  getTMShop() {
    return request("/tm-shop", { method: "GET" });
  },

  buyStreakFreeze() {
    return request("/tm-shop/buy-freeze", { method: "POST" });
  },

  buyRewardBooster() {
    return request("/tm-shop/buy-booster", { method: "POST" });
  },

  openMysteryCrate() {
    return request("/tm-shop/open-crate", { method: "POST" });
  },

  swapTMToUsdt(tmAmount) {
    return request("/tm-shop/swap", {
      method: "POST",
      body: JSON.stringify({ tm_amount: Number(tmAmount) }),
    });
  },

  redeemPromoCode(code) {
    return request("/promo/redeem", {
      method: "POST",
      body: JSON.stringify({ code: String(code || "").trim().toUpperCase() }),
    });
  },

  getSprintLeaderboard() {
    return request("/sprint/leaderboard", { method: "GET" });
  },

  getAccountHealth() {
    return request("/account-health", { method: "GET" });
  },
};

/**
 * Managed WebSocket connection to /ws/app?token=<jwt> with auto-reconnect and heartbeat pong.
 */
export function createAppSocket(token, { onEvent, onStatus } = {}) {
  let ws = null;
  let closedManually = false;
  let reconnectTimer = null;
  let attempt = 0;

  const buildUrl = () => {
    const proto = window.location.protocol === "https:" ? "wss:" : "ws:";
    return `${proto}//${window.location.host}/ws/app?token=${encodeURIComponent(token)}`;
  };

  const connect = () => {
    if (closedManually || !token) return;
    onStatus?.("connecting");

    try {
      ws = new WebSocket(buildUrl());
    } catch (_) {
      scheduleReconnect();
      return;
    }

    ws.onopen = () => {
      attempt = 0;
      onStatus?.("connected");
    };

    ws.onmessage = (evt) => {
      try {
        const msg = JSON.parse(evt.data);
        if (msg?.type === "ping") {
          ws?.readyState === WebSocket.OPEN &&
            ws.send(JSON.stringify({ type: "pong" }));
          return;
        }
        if (msg?.type === "pong") return;
        onEvent?.(msg);
      } catch (_) {
        // Ignore malformed frames
      }
    };

    ws.onclose = (evt) => {
      onStatus?.("disconnected");
      if (closedManually) return;
      // Do not retry if server explicitly rejected auth or banned user
      if (evt.code === 4001 || evt.code === 4003) {
        return;
      }
      scheduleReconnect();
    };

    ws.onerror = () => {
      try {
        ws?.close();
      } catch (_) {
        // Ignore
      }
    };
  };

  const scheduleReconnect = () => {
    if (closedManually) return;
    attempt += 1;
    const delay = Math.min(15000, 1000 * Math.pow(1.7, attempt - 1));
    clearTimeout(reconnectTimer);
    reconnectTimer = setTimeout(connect, delay);
  };

  connect();

  return {
    close() {
      closedManually = true;
      clearTimeout(reconnectTimer);
      try {
        ws?.close();
      } catch (_) {
        // Ignore
      }
    },
  };
}
