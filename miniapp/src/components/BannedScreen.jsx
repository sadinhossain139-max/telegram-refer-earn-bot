import { motion } from "framer-motion";
import { ShieldAlert, ExternalLink } from "lucide-react";
import { openTelegramLink } from "../lib/tg";

export function BannedScreen({ warnings = 3, maxWarnings = 3, supportUrl = null }) {
  return (
    <div className="min-h-screen flex items-center justify-center px-5 py-8">
      <motion.div
        initial={{ opacity: 0, scale: 0.94 }}
        animate={{ opacity: 1, scale: 1 }}
        className="w-full max-w-sm bg-[#111C21]/95 backdrop-blur-md border border-red-500/30 rounded-3xl p-6 text-center shadow-2xl"
      >
        <div className="mx-auto mb-4 w-16 h-16 rounded-2xl bg-red-500/15 border border-red-500/30 flex items-center justify-center">
          <ShieldAlert className="w-8 h-8 text-red-400" />
        </div>

        <h1 className="text-xl font-extrabold text-white">Account Suspended</h1>
        <p className="mt-2 text-sm text-slate-400 leading-relaxed">
          Your Task Mine account has been restricted due to repeated early-leave
          violations or policy enforcement.
        </p>

        <div className="mt-5 p-3.5 rounded-2xl bg-red-500/10 border border-red-500/20 flex items-center justify-between text-xs">
          <span className="text-slate-300 font-medium">Warnings Recorded</span>
          <span className="font-mono font-bold text-red-400">
            {warnings} / {maxWarnings}
          </span>
        </div>

        {supportUrl && (
          <button
            type="button"
            onClick={() => openTelegramLink(supportUrl)}
            className="mt-5 w-full py-3 px-4 rounded-xl bg-white/5 hover:bg-white/10 border border-white/10 text-sm font-semibold text-slate-200 flex items-center justify-center gap-2 transition-colors"
          >
            <span>Contact Support</span>
            <ExternalLink className="w-4 h-4 text-slate-400" />
          </button>
        )}
      </motion.div>
    </div>
  );
}
