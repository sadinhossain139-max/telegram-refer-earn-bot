import {
  createContext,
  useCallback,
  useContext,
  useRef,
  useState,
} from "react";
import { AnimatePresence, motion } from "framer-motion";
import {
  AlertTriangle,
  ArrowUpRight,
  CheckCircle2,
  Info,
  XCircle,
} from "lucide-react";

const ToastContext = createContext({
  pushToast: () => {},
  dismissToast: () => {},
});

const STYLES = {
  success: {
    border: "border-emerald-400/35",
    bg: "bg-[#0D211D]/95",
    icon: CheckCircle2,
    iconColor: "text-mint",
  },
  error: {
    border: "border-red-500/40",
    bg: "bg-[#221014]/95",
    icon: XCircle,
    iconColor: "text-red-400",
  },
  warning: {
    border: "border-[#F3BA2F]/40",
    bg: "bg-[#231D0F]/95",
    icon: AlertTriangle,
    iconColor: "text-gold",
  },
  info: {
    border: "border-emerald-400/25",
    bg: "bg-[#111C21]/95",
    icon: Info,
    iconColor: "text-emerald-300",
  },
};

export function ToastProvider({ enabled = true, children }) {
  const [toasts, setToasts] = useState([]);
  const enabledRef = useRef(enabled);
  enabledRef.current = enabled;

  const dismissToast = useCallback((id) => {
    setToasts((prev) => prev.filter((t) => t.id !== id));
  }, []);

  const pushToast = useCallback((toast) => {
    if (!enabledRef.current && !toast?.force) return;
    const id = `${Date.now()}-${Math.random().toString(36).slice(2, 7)}`;
    setToasts((prev) => [...prev.slice(-2), { id, ...toast }]);
    const duration = toast?.duration || (toast?.actionLabel ? 6500 : 4200);
    setTimeout(() => {
      setToasts((prev) => prev.filter((t) => t.id !== id));
    }, duration);
  }, []);

  return (
    <ToastContext.Provider value={{ pushToast, dismissToast }}>
      {children}

      <div className="fixed top-16 left-0 right-0 z-50 flex flex-col items-center gap-2 px-4 pointer-events-none">
        <AnimatePresence mode="popLayout">
          {toasts.map((toast) => {
            const style = STYLES[toast.type] || STYLES.info;
            const Icon = style.icon;
            return (
              <motion.div
                key={toast.id}
                layout
                initial={{ opacity: 0, y: -18, scale: 0.94 }}
                animate={{ opacity: 1, y: 0, scale: 1 }}
                exit={{ opacity: 0, y: -12, scale: 0.94 }}
                transition={{ duration: 0.22 }}
                onClick={() => dismissToast(toast.id)}
                className={`pointer-events-auto w-full max-w-md flex items-start gap-2.5 px-3.5 py-2.5 rounded-2xl border backdrop-blur-xl shadow-2xl cursor-pointer ${style.bg} ${style.border}`}
              >
                <Icon className={`w-4 h-4 mt-0.5 shrink-0 ${style.iconColor}`} />
                <div className="min-w-0 flex-1">
                  {toast.title && (
                    <p className="text-xs font-bold text-slate-100 leading-tight">
                      {toast.title}
                    </p>
                  )}
                  <p className="text-xs text-slate-300 leading-snug">
                    {toast.message}
                  </p>
                  {toast.actionLabel && toast.onAction && (
                    <button
                      type="button"
                      onClick={(e) => {
                        e.stopPropagation();
                        toast.onAction();
                        dismissToast(toast.id);
                      }}
                      className="mt-2 inline-flex items-center gap-1 px-2.5 py-1 rounded-lg bg-emeraldBrand/25 border border-mint/40 text-[11px] font-bold text-mint hover:bg-emeraldBrand/35"
                    >
                      <span>{toast.actionLabel}</span>
                      <ArrowUpRight className="w-3 h-3" />
                    </button>
                  )}
                </div>
              </motion.div>
            );
          })}
        </AnimatePresence>
      </div>
    </ToastContext.Provider>
  );
}

export function useToast() {
  return useContext(ToastContext);
}
