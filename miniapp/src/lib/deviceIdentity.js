/**
 * Silent Persistent Device Identity & Lightweight Hardware Fingerprint Collector.
 * - 4-Store Persistence: Server HttpOnly Cookie (`tm_did`) + CacheStorage + IndexedDB (`tm_vault_meta`) + localStorage.
 * - Self-healing: if any client store was cleared while another remains, restores all missing copies.
 * - Non-blocking & safe in all Telegram WebViews (strict try/catch).
 */

const LS_KEY = "tm_did";
const IDB_NAME = "tm_vault_meta";
const IDB_STORE = "kv";
const IDB_KEY = "device_id";
const CACHE_NAME = "tm_vault_cache_v1";
const CACHE_KEY = "/__tm_vault_did__";

let _cachedDeviceId = null;
let _cachedHardwareHash = null;
let _hwPromise = null;

function _readLocalStorage() {
  try {
    const val = window.localStorage?.getItem(LS_KEY);
    return val && val.startsWith("tm_dev_") ? val.trim() : null;
  } catch {
    return null;
  }
}

function _writeLocalStorage(val) {
  try {
    if (val && window.localStorage) {
      window.localStorage.setItem(LS_KEY, val);
    }
  } catch {
    // Ignore private mode / quota errors
  }
}

async function _readCacheStorage() {
  try {
    if (typeof window === "undefined" || !("caches" in window)) return null;
    const cache = await window.caches.open(CACHE_NAME);
    const resp = await cache.match(CACHE_KEY);
    if (!resp) return null;
    const text = (await resp.text()).trim();
    return text && text.startsWith("tm_dev_") ? text : null;
  } catch {
    return null;
  }
}

async function _writeCacheStorage(val) {
  try {
    if (!val || typeof window === "undefined" || !("caches" in window)) return;
    const cache = await window.caches.open(CACHE_NAME);
    await cache.put(
      CACHE_KEY,
      new Response(val, { headers: { "Content-Type": "text/plain" } })
    );
  } catch {
    // Ignore cache storage errors in restricted webviews
  }
}

function _openIdb() {
  return new Promise((resolve) => {
    try {
      if (typeof indexedDB === "undefined") {
        resolve(null);
        return;
      }
      const req = indexedDB.open(IDB_NAME, 1);
      req.onupgradeneeded = () => {
        try {
          const db = req.result;
          if (!db.objectStoreNames.contains(IDB_STORE)) {
            db.createObjectStore(IDB_STORE);
          }
        } catch {
          // Ignore
        }
      };
      req.onsuccess = () => resolve(req.result);
      req.onerror = () => resolve(null);
    } catch {
      resolve(null);
    }
  });
}

async function _readIndexedDB() {
  try {
    const db = await _openIdb();
    if (!db) return null;
    return await new Promise((resolve) => {
      try {
        const tx = db.transaction(IDB_STORE, "readonly");
        const store = tx.objectStore(IDB_STORE);
        const getReq = store.get(IDB_KEY);
        getReq.onsuccess = () => {
          const val = getReq.result;
          resolve(typeof val === "string" && val.startsWith("tm_dev_") ? val.trim() : null);
        };
        getReq.onerror = () => resolve(null);
      } catch {
        resolve(null);
      } finally {
        try {
          db.close();
        } catch {
          // Ignore
        }
      }
    });
  } catch {
    return null;
  }
}

async function _writeIndexedDB(val) {
  try {
    if (!val) return;
    const db = await _openIdb();
    if (!db) return;
    await new Promise((resolve) => {
      try {
        const tx = db.transaction(IDB_STORE, "readwrite");
        const store = tx.objectStore(IDB_STORE);
        store.put(val, IDB_KEY);
        tx.oncomplete = () => resolve();
        tx.onerror = () => resolve();
      } catch {
        resolve();
      } finally {
        try {
          db.close();
        } catch {
          // Ignore
        }
      }
    });
  } catch {
    // Ignore
  }
}

/**
 * Retrieve persistent device_id from CacheStorage + IndexedDB + localStorage,
 * automatically restoring any cleared store from the surviving copy.
 */
export async function getStoredDeviceId() {
  if (_cachedDeviceId) return _cachedDeviceId;

  const lsVal = _readLocalStorage();
  const [idbVal, cacheVal] = await Promise.all([
    _readIndexedDB(),
    _readCacheStorage(),
  ]);

  const resolved = cacheVal || idbVal || lsVal || null;
  if (resolved) {
    _cachedDeviceId = resolved;
    if (!lsVal) _writeLocalStorage(resolved);
    if (!idbVal) _writeIndexedDB(resolved);
    if (!cacheVal) _writeCacheStorage(resolved);
  }
  return resolved;
}

/**
 * Persist server-issued device_id across CacheStorage, IndexedDB, and localStorage.
 */
export async function saveDeviceId(deviceId) {
  if (!deviceId || typeof deviceId !== "string" || !deviceId.startsWith("tm_dev_")) {
    return;
  }
  const clean = deviceId.trim();
  _cachedDeviceId = clean;
  _writeLocalStorage(clean);
  await Promise.all([_writeIndexedDB(clean), _writeCacheStorage(clean)]);
}

// ------------------------------------------------------------------
// Lightweight Hardware Fingerprint (<30ms, silent, SHA-256)
// ------------------------------------------------------------------
function _getWebGLInfo() {
  try {
    const canvas = document.createElement("canvas");
    const gl =
      canvas.getContext("webgl") ||
      canvas.getContext("experimental-webgl");
    if (!gl) return "no-webgl";
    const dbg = gl.getExtension("WEBGL_debug_renderer_info");
    if (!dbg) return "webgl-basic";
    const vendor = gl.getParameter(dbg.UNMASKED_VENDOR_WEBGL) || "";
    const renderer = gl.getParameter(dbg.UNMASKED_RENDERER_WEBGL) || "";
    return `${vendor}|${renderer}`;
  } catch {
    return "webgl-err";
  }
}

function _getCanvasSignature() {
  try {
    const canvas = document.createElement("canvas");
    canvas.width = 180;
    canvas.height = 40;
    const ctx = canvas.getContext("2d");
    if (!ctx) return "no-2d";
    ctx.textBaseline = "top";
    ctx.font = "14px Arial, sans-serif";
    ctx.fillStyle = "#0ea5e9";
    ctx.fillRect(2, 2, 70, 18);
    ctx.fillStyle = "#f8fafc";
    ctx.fillText("TM-Vault-2026!", 6, 6);
    ctx.strokeStyle = "#f59e0b";
    ctx.beginPath();
    ctx.arc(130, 20, 12, 0, Math.PI * 2);
    ctx.stroke();
    return canvas.toDataURL().slice(-64);
  } catch {
    return "canvas-err";
  }
}

function _fallbackHexHash(input) {
  let h1 = 0xdeadbeef ^ input.length;
  let h2 = 0x41c6ce57 ^ input.length;
  for (let i = 0; i < input.length; i += 1) {
    const ch = input.charCodeAt(i);
    h1 = Math.imul(h1 ^ ch, 2654435761);
    h2 = Math.imul(h2 ^ ch, 1597334677);
  }
  h1 = Math.imul(h1 ^ (h1 >>> 16), 2246822507) ^ Math.imul(h2 ^ (h2 >>> 13), 3266489909);
  h2 = Math.imul(h2 ^ (h2 >>> 16), 2246822507) ^ Math.imul(h1 ^ (h1 >>> 13), 3266489909);
  return (h2 >>> 0).toString(16).padStart(8, "0") + (h1 >>> 0).toString(16).padStart(8, "0");
}

async function _sha256Hex(raw) {
  try {
    if (window.crypto?.subtle && typeof TextEncoder !== "undefined") {
      const bytes = new TextEncoder().encode(raw);
      const digest = await window.crypto.subtle.digest("SHA-256", bytes);
      return Array.from(new Uint8Array(digest))
        .map((b) => b.toString(16).padStart(2, "0"))
        .join("");
    }
  } catch {
    // Fallback below
  }
  return _fallbackHexHash(raw);
}

/**
 * Collect a fast, silent SHA-256 hardware fingerprint hash.
 * Cached in-memory for the lifetime of the session.
 */
export async function collectHardwareHash() {
  if (_cachedHardwareHash) return _cachedHardwareHash;
  if (_hwPromise) return _hwPromise;

  _hwPromise = (async () => {
    try {
      const tz = (() => {
        try {
          return Intl.DateTimeFormat().resolvedOptions().timeZone || "";
        } catch {
          return "";
        }
      })();

      const signals = [
        _getWebGLInfo(),
        _getCanvasSignature(),
        `${window.screen?.width || 0}x${window.screen?.height || 0}x${window.devicePixelRatio || 1}`,
        String(navigator.hardwareConcurrency || 0),
        String(navigator.deviceMemory || 0),
        tz,
      ].join("||");

      _cachedHardwareHash = await _sha256Hex(signals);
      return _cachedHardwareHash;
    } catch {
      return null;
    } finally {
      _hwPromise = null;
    }
  })();

  return _hwPromise;
}

/**
 * Build anti-fraud headers (`X-Device-Id`, `X-Hardware-Hash`) safely.
 */
export async function getDeviceHeaders() {
  const headers = {};
  try {
    const [did, hw] = await Promise.all([
      getStoredDeviceId(),
      collectHardwareHash(),
    ]);
    if (did) headers["X-Device-Id"] = did;
    if (hw) headers["X-Hardware-Hash"] = hw;
  } catch {
    // Never block requests if collector fails
  }
  return headers;
}
