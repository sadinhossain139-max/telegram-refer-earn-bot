import { getInitData, getTelegramWebApp } from "./tg";

const TOKEN_STORAGE_KEY = "tm_order_token";
let _memToken = "";

export function getOrderToken() {
  if (_memToken) return _memToken;
  try {
    const saved = window.sessionStorage.getItem(TOKEN_STORAGE_KEY);
    if (saved) {
      _memToken = saved;
      return saved;
    }
  } catch (_) {
    // Ignore storage errors in restricted webviews
  }
  return "";
}

export function setOrderToken(token) {
  _memToken = token || "";
  try {
    if (token) {
      window.sessionStorage.setItem(TOKEN_STORAGE_KEY, token);
    } else {
      window.sessionStorage.removeItem(TOKEN_STORAGE_KEY);
    }
  } catch (_) {
    // Ignore storage errors
  }
}

async function orderRequest(path, { method = "GET", body = null, auth = true } = {}) {
  const headers = {
    Accept: "application/json",
  };
  if (body !== null) {
    headers["Content-Type"] = "application/json";
  }
  if (auth) {
    const token = getOrderToken();
    if (token) {
      headers.Authorization = `Bearer ${token}`;
    }
  }

  const res = await fetch(`/api/order${path}`, {
    method,
    headers,
    body: body !== null ? JSON.stringify(body) : undefined,
  });

  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    const msg =
      data?.detail ||
      data?.message ||
      (res.status === 401
        ? "Session expired. Please reopen from @TaskMineOrderBot."
        : `Request failed (${res.status})`);
    const err = new Error(msg);
    err.status = res.status;
    err.data = data;
    throw err;
  }
  return data;
}

export async function authenticateOrderClient() {
  const tg = getTelegramWebApp();
  try {
    tg?.ready?.();
    tg?.expand?.();
  } catch (_) {
    // Ignore SDK mismatches
  }

  const initData = getInitData();
  if (!initData) {
    throw new Error("Please open the Order Marketplace directly inside @TaskMineOrderBot on Telegram.");
  }

  const data = await orderRequest("/auth", {
    method: "POST",
    body: { init_data: initData },
    auth: false,
  });

  if (data?.token) {
    setOrderToken(data.token);
  }
  return data;
}

export async function getOrderBootstrap() {
  return orderRequest("/bootstrap", { method: "GET" });
}

export async function getOrderQuote(payload) {
  return orderRequest("/quote", {
    method: "POST",
    body: payload,
  });
}

export async function verifyBotAdmin(targetUrl) {
  return orderRequest("/verify-bot-admin", {
    method: "POST",
    body: { target: targetUrl, target_url: targetUrl },
  });
}

export async function createClientOrder(payload) {
  return orderRequest("/create", {
    method: "POST",
    body: payload,
  });
}

export async function submitOrderPayment(orderId, payload) {
  return orderRequest(`/${orderId}/submit-payment`, {
    method: "POST",
    body: payload,
  });
}

export async function getMyOrders() {
  return orderRequest("/my-orders", { method: "GET" });
}

export async function createDepositInvoice(amountUsdt) {
  return orderRequest("/deposits/create", {
    method: "POST",
    body: { amount_usdt: Number(amountUsdt) },
  });
}

export async function checkDepositInvoice(invoiceId) {
  return orderRequest(`/deposits/${invoiceId}/check`, {
    method: "POST",
  });
}

export async function getDepositHistory() {
  return orderRequest("/deposits/history", { method: "GET" });
}

export async function payOrderWithBalance(orderId) {
  return orderRequest(`/${orderId}/pay-with-balance`, {
    method: "POST",
  });
}
