import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "../lib/api";

const INT_COUNTER_KEY = "tm_int_task_counter";

function normalizeBlockId(blockId) {
  if (blockId === null || blockId === undefined) return "";
  return String(blockId).trim();
}

function classifyAdsgramError(err) {
  const desc = String(err?.description || err?.message || err || "").toLowerCase();
  if (
    desc.includes("banner") ||
    desc.includes("not found") ||
    desc.includes("no ad") ||
    desc.includes("nofill") ||
    desc.includes("no fill") ||
    desc.includes("unavailable") ||
    err?.error === true
  ) {
    // Distinguish explicit user close/skip from no-fill
    if (
      desc.includes("close") ||
      desc.includes("skip") ||
      desc.includes("cancel") ||
      desc.includes("interrupt")
    ) {
      return "skipped";
    }
    return "no_fill";
  }
  if (
    desc.includes("close") ||
    desc.includes("skip") ||
    desc.includes("cancel") ||
    desc.includes("interrupt")
  ) {
    return "skipped";
  }
  return "error";
}

/**
 * Initializes an AdsGram AdController ONCE per blockId (never re-initializes on every click,
 * never passes debug: true).
 */
export function useAdsgramController(blockId) {
  const normalizedId = normalizeBlockId(blockId);
  const controllerRef = useRef(null);
  const initializedBlockRef = useRef("");
  const [isReady, setIsReady] = useState(false);

  const ensureController = useCallback(() => {
    if (!normalizedId) {
      controllerRef.current = null;
      initializedBlockRef.current = "";
      return null;
    }
    if (controllerRef.current && initializedBlockRef.current === normalizedId) {
      return controllerRef.current;
    }
    if (typeof window === "undefined" || !window.Adsgram?.init) {
      return null;
    }
    try {
      const ctrl = window.Adsgram.init({ blockId: normalizedId });
      controllerRef.current = ctrl;
      initializedBlockRef.current = normalizedId;
      return ctrl;
    } catch (_) {
      controllerRef.current = null;
      initializedBlockRef.current = "";
      return null;
    }
  }, [normalizedId]);

  useEffect(() => {
    if (!normalizedId) {
      controllerRef.current = null;
      initializedBlockRef.current = "";
      setIsReady(false);
      return;
    }
    const ctrl = ensureController();
    setIsReady(Boolean(ctrl));
  }, [normalizedId, ensureController]);

  const showAd = useCallback(async () => {
    const ctrl = ensureController();
    if (!ctrl || typeof ctrl.show !== "function") {
      return {
        ok: false,
        reason: "sdk_unavailable",
        error: new Error("AdsGram SDK is unavailable"),
      };
    }
    try {
      const result = await ctrl.show();
      return { ok: true, result };
    } catch (err) {
      return {
        ok: false,
        reason: classifyAdsgramError(err),
        error: err,
      };
    }
  }, [ensureController]);

  return { isReady, showAd };
}

/**
 * Frequency-capped interstitial ad helper triggered after completed tasks.
 */
export function useInterstitialAd(adsStatus, onStatusRefresh) {
  const blockId = adsStatus?.interstitial?.block_id || "";
  const { showAd } = useAdsgramController(blockId);
  const inFlightRef = useRef(false);
  const statusRef = useRef(adsStatus);
  statusRef.current = adsStatus;

  const maybeShowInterstitialAfterTask = useCallback(async () => {
    if (inFlightRef.current) return false;
    const status = statusRef.current;
    const intCfg = status?.interstitial;
    if (
      !status?.enabled ||
      !intCfg?.enabled ||
      !normalizeBlockId(intCfg?.block_id) ||
      !intCfg?.can_show ||
      Number(intCfg?.cooldown_remaining_sec || 0) > 0
    ) {
      return false;
    }

    const everyN = Math.max(1, Number(intCfg.every_n_tasks || 3));
    let nextCount = 1;
    try {
      const prev = Number(sessionStorage.getItem(INT_COUNTER_KEY) || "0");
      nextCount = (Number.isFinite(prev) ? prev : 0) + 1;
      sessionStorage.setItem(INT_COUNTER_KEY, String(nextCount));
    } catch (_) {
      // Ignore storage errors in restricted webviews
    }

    if (nextCount < everyN) {
      return false;
    }

    inFlightRef.current = true;
    try {
      const res = await showAd();
      if (!res?.ok) {
        return false;
      }
      try {
        sessionStorage.setItem(INT_COUNTER_KEY, "0");
      } catch (_) {
        // Ignore
      }
      api.logInterstitialImpression().catch(() => {});
      try {
        onStatusRefresh?.();
      } catch (_) {
        // Ignore
      }
      return true;
    } catch (_) {
      return false;
    } finally {
      inFlightRef.current = false;
    }
  }, [showAd, onStatusRefresh]);

  return { maybeShowInterstitialAfterTask };
}
