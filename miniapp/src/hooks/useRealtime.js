import { useEffect, useRef, useState } from "react";

const PROACTIVE_REFRESH_MS = 25 * 60 * 1000; // Refresh 30-min JWT at 25 min

/**
 * Real-time WebSocket hook connecting to wss://{host}/ws/app?token={jwt}
 * with exponential backoff auto-reconnect and automatic JWT token refresh.
 */
export function useRealtime({
  token,
  enabled = true,
  onEvent,
  onRefreshToken,
  onBanned,
}) {
  const [wsStatus, setWsStatus] = useState("disconnected");

  const onEventRef = useRef(onEvent);
  const onRefreshRef = useRef(onRefreshToken);
  const onBannedRef = useRef(onBanned);
  onEventRef.current = onEvent;
  onRefreshRef.current = onRefreshToken;
  onBannedRef.current = onBanned;

  // Proactive JWT refresh before 30-minute expiry
  useEffect(() => {
    if (!token || !enabled) return;
    const timer = setTimeout(() => {
      onRefreshRef.current?.();
    }, PROACTIVE_REFRESH_MS);
    return () => clearTimeout(timer);
  }, [token, enabled]);

  useEffect(() => {
    if (!token || !enabled) {
      setWsStatus("disconnected");
      return;
    }

    let ws = null;
    let closedManually = false;
    let reconnectTimer = null;
    let attempt = 0;

    const buildUrl = () => {
      const proto = window.location.protocol === "https:" ? "wss:" : "ws:";
      return `${proto}//${window.location.host}/ws/app?token=${encodeURIComponent(token)}`;
    };

    const scheduleReconnect = () => {
      if (closedManually) return;
      attempt += 1;
      const delay = Math.min(15000, Math.round(1000 * Math.pow(1.7, attempt - 1)));
      clearTimeout(reconnectTimer);
      reconnectTimer = setTimeout(connect, delay);
    };

    const connect = () => {
      if (closedManually || !token) return;
      setWsStatus("connecting");

      try {
        ws = new WebSocket(buildUrl());
      } catch (_) {
        scheduleReconnect();
        return;
      }

      ws.onopen = () => {
        attempt = 0;
        setWsStatus("connected");
      };

      ws.onmessage = (evt) => {
        try {
          const msg = JSON.parse(evt.data);
          if (msg?.type === "ping") {
            if (ws && ws.readyState === WebSocket.OPEN) {
              ws.send(JSON.stringify({ type: "pong" }));
            }
            return;
          }
          if (msg?.type === "pong") return;
          onEventRef.current?.(msg);
        } catch (_) {
          // Ignore malformed JSON frames
        }
      };

      ws.onclose = async (evt) => {
        setWsStatus("disconnected");
        if (closedManually) return;

        if (evt.code === 4003) {
          onBannedRef.current?.();
          return;
        }

        // Token expired / rejected -> attempt silent JWT refresh
        if (evt.code === 4001) {
          const refreshed = await onRefreshRef.current?.();
          if (!refreshed) {
            scheduleReconnect();
          }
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

    connect();

    return () => {
      closedManually = true;
      clearTimeout(reconnectTimer);
      try {
        ws?.close();
      } catch (_) {
        // Ignore
      }
    };
  }, [token, enabled]);

  return { wsStatus };
}
