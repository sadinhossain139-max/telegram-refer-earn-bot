import { AnimatePresence, motion } from "framer-motion";
import { AlertTriangle, CheckCircle2, Info, XCircle } from "lucide-react";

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

export function ToastContainer({ toasts, onDismiss }) {
  return (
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
              onClick={() => onDismiss?.(toast.id)}
              className={`pointer-events-auto w-full max-w-md flex items-start gap-2.5 px-3.5 py-2.5 rounded-2xl border backdrop-blur-xl shadow-xl cursor-pointer ${style.bg} ${style.border}`}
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
              </div>
            </motion.div>
          );
        })}
      </AnimatePresence>
    </div>
  );
}
