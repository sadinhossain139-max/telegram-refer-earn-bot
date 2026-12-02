import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useState,
} from "react";
import { getTelegramWebApp } from "../lib/tg";

const STORAGE_KEY = "tm_theme_mode";
const VALID_MODES = new Set(["system", "dark", "light"]);

function getSystemTheme() {
  if (typeof window === "undefined") return "dark";
  const tgScheme = window.Telegram?.WebApp?.colorScheme;
  if (tgScheme === "light" || tgScheme === "dark") {
    return tgScheme;
  }
  if (
    window.matchMedia &&
    window.matchMedia("(prefers-color-scheme: light)").matches
  ) {
    return "light";
  }
  return "dark";
}

function readStoredMode() {
  if (typeof window === "undefined") return "system";
  try {
    const saved = window.localStorage.getItem(STORAGE_KEY);
    if (saved && VALID_MODES.has(saved)) return saved;
  } catch (_) {
    // Ignore storage errors in restricted webviews
  }
  return "system";
}

function applyThemeToDomAndTelegram(resolved) {
  if (typeof document !== "undefined") {
    const root = document.documentElement;
    root.dataset.theme = resolved;
    root.classList.toggle("dark", resolved === "dark");
    root.classList.toggle("light", resolved === "light");
    const meta = document.querySelector('meta[name="theme-color"]');
    if (meta) {
      meta.setAttribute("content", resolved === "light" ? "#F3F7F6" : "#0B1215");
    }
  }

  const tg = getTelegramWebApp();
  if (!tg) return;
  try {
    if (resolved === "light") {
      if (typeof tg.setHeaderColor === "function") tg.setHeaderColor("#F3F7F6");
      if (typeof tg.setBackgroundColor === "function") tg.setBackgroundColor("#F3F7F6");
      if (typeof tg.setBottomBarColor === "function") tg.setBottomBarColor("#FFFFFF");
    } else {
      if (typeof tg.setHeaderColor === "function") tg.setHeaderColor("#0B1215");
      if (typeof tg.setBackgroundColor === "function") tg.setBackgroundColor("#0B1215");
      if (typeof tg.setBottomBarColor === "function") tg.setBottomBarColor("#0B1215");
    }
  } catch (_) {
    // Older Telegram clients may not support all color setters
  }
}

const ThemeContext = createContext({
  mode: "system",
  resolvedTheme: "dark",
  setThemeMode: () => {},
  toggleQuickTheme: () => {},
});

export function ThemeProvider({ children }) {
  const [mode, setModeState] = useState(readStoredMode);
  const [systemTheme, setSystemTheme] = useState(getSystemTheme);

  const resolvedTheme = mode === "system" ? systemTheme : mode;

  useEffect(() => {
    applyThemeToDomAndTelegram(resolvedTheme);
  }, [resolvedTheme]);

  useEffect(() => {
    const handleSystemChange = () => {
      setSystemTheme(getSystemTheme());
    };

    const tg = getTelegramWebApp();
    try {
      tg?.onEvent?.("themeChanged", handleSystemChange);
    } catch (_) {
      // Ignore
    }

    let mql = null;
    if (typeof window !== "undefined" && window.matchMedia) {
      mql = window.matchMedia("(prefers-color-scheme: dark)");
      if (typeof mql.addEventListener === "function") {
        mql.addEventListener("change", handleSystemChange);
      } else if (typeof mql.addListener === "function") {
        mql.addListener(handleSystemChange);
      }
    }

    return () => {
      try {
        tg?.offEvent?.("themeChanged", handleSystemChange);
      } catch (_) {
        // Ignore
      }
      if (mql) {
        if (typeof mql.removeEventListener === "function") {
          mql.removeEventListener("change", handleSystemChange);
        } else if (typeof mql.removeListener === "function") {
          mql.removeListener(handleSystemChange);
        }
      }
    };
  }, []);

  const setThemeMode = useCallback((nextMode) => {
    const valid = VALID_MODES.has(nextMode) ? nextMode : "system";
    setModeState(valid);
    try {
      window.localStorage.setItem(STORAGE_KEY, valid);
    } catch (_) {
      // Ignore
    }
  }, []);

  const toggleQuickTheme = useCallback(() => {
    const next = resolvedTheme === "dark" ? "light" : "dark";
    setThemeMode(next);
  }, [resolvedTheme, setThemeMode]);

  const value = useMemo(
    () => ({ mode, resolvedTheme, setThemeMode, toggleQuickTheme }),
    [mode, resolvedTheme, setThemeMode, toggleQuickTheme]
  );

  return (
    <ThemeContext.Provider value={value}>{children}</ThemeContext.Provider>
  );
}

export function useTheme() {
  return useContext(ThemeContext);
}
