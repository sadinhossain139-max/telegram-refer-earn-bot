import { useState } from "react";
import { motion } from "framer-motion";
import {
  CheckCircle2,
  ExternalLink,
  Loader2,
  Lock,
  Radio,
  ShieldCheck,
} from "lucide-react";
import { haptic, openTelegramLink } from "../lib/tg";
import { TaskMineLogo } from "./TaskMineLogo";

export function ForceJoinGate({ missing = [], onVerify }) {
  const [verifying, setVerifying] = useState(false);
  const [visitedIds, setVisitedIds] = useState(() => new Set());
  const [errorMsg, setErrorMsg] = useState("");

  const handleJoinClick = (channel) => {
    haptic("light");
    setVisitedIds((prev) => new Set(prev).add(channel.id));
    openTelegramLink(channel.invite_link);
  };

  const handleVerifyAll = async () => {
    if (verifying) return;
    setVerifying(true);
    setErrorMsg("");
    haptic("medium");
    try {
      const res = await onVerify();
      if (res?.passed) {
        haptic("success");
      } else {
        haptic("error");
        const count = res?.missing?.length ?? missing.length;
        setErrorMsg(
          `Please join the remaining ${count} channel${count === 1 ? "" : "s"} first.`
        );
      }
    } catch (err) {
      haptic("error");
      setErrorMsg(err?.message || "Verification failed. Please try again.");
    } finally {
      setVerifying(false);
    }
  };

  return (
    <div className="min-h-screen flex flex-col justify-center px-4 py-8 max-w-md mx-auto">
      <motion.div
        initial={{ opacity: 0, y: 16 }}
        animate={{ opacity: 1, y: 0 }}
        className="tm-card-glow p-5"
      >
        <div className="flex items-center gap-3 mb-4">
          <div className="w-11 h-11 rounded-2xl bg-emeraldBrand/15 border border-emerald-400/30 flex items-center justify-center shrink-0">
            <TaskMineLogo size={26} />
          </div>
          <div>
            <div className="inline-flex items-center gap-1.5 text-[11px] font-semibold uppercase tracking-wider text-mint">
              <Lock className="w-3 h-3" />
              <span>Unlock Task Mine</span>
            </div>
            <h1 className="text-lg font-extrabold text-white leading-tight">
              Join Partner Channels
            </h1>
          </div>
        </div>

        <p className="text-xs text-slate-400 leading-relaxed mb-4">
          Join all required official channels below to unlock USDT earning tasks,
          referral rewards, and instant BEP-20 withdrawals.
        </p>

        <div className="space-y-2.5 mb-5">
          {missing.map((ch, idx) => {
            const visited = visitedIds.has(ch.id);
            return (
              <motion.div
                key={ch.id}
                initial={{ opacity: 0, x: -10 }}
                animate={{ opacity: 1, x: 0 }}
                transition={{ delay: idx * 0.05 }}
                className="flex items-center justify-between gap-3 p-3 rounded-2xl bg-[#0B1215]/80 border border-emerald-400/15"
              >
                <div className="flex items-center gap-2.5 min-w-0">
                  <div className="w-9 h-9 rounded-xl bg-emeraldBrand/15 border border-emerald-400/20 flex items-center justify-center shrink-0">
                    <Radio className="w-4 h-4 text-mint" />
                  </div>
                  <div className="min-w-0">
                    <p className="text-sm font-bold text-slate-100 truncate">
                      {ch.title}
                    </p>
                    <p className="text-[11px] text-slate-400">
                      {visited ? "Opened — tap Verify below" : "Required channel"}
                    </p>
                  </div>
                </div>

                <button
                  type="button"
                  onClick={() => handleJoinClick(ch)}
                  className={`shrink-0 px-3.5 py-2 rounded-xl text-xs font-bold flex items-center gap-1.5 transition-all active:scale-95 ${
                    visited
                      ? "bg-emerald-500/15 border border-emerald-400/35 text-mint"
                      : "bg-emeraldBrand/20 border border-emeraldBrand/40 text-emerald-200 hover:bg-emeraldBrand/30"
                  }`}
                >
                  {visited ? (
                    <>
                      <CheckCircle2 className="w-3.5 h-3.5" />
                      <span>Joined</span>
                    </>
                  ) : (
                    <>
                      <span>Join</span>
                      <ExternalLink className="w-3.5 h-3.5" />
                    </>
                  )}
                </button>
              </motion.div>
            );
          })}
        </div>

        {errorMsg && (
          <motion.div
            initial={{ opacity: 0, y: -4 }}
            animate={{ opacity: 1, y: 0 }}
            className="mb-4 px-3 py-2 rounded-xl bg-red-500/10 border border-red-500/25 text-xs text-red-300 text-center"
          >
            {errorMsg}
          </motion.div>
        )}

        <button
          type="button"
          disabled={verifying}
          onClick={handleVerifyAll}
          className="w-full py-3.5 px-4 tm-btn-emerald flex items-center justify-center gap-2 text-sm disabled:opacity-65"
        >
          {verifying ? (
            <>
              <Loader2 className="w-4 h-4 animate-spin" />
              <span>Verifying Membership...</span>
            </>
          ) : (
            <>
              <ShieldCheck className="w-4 h-4" />
              <span>Verify All Channels</span>
            </>
          )}
        </button>
      </motion.div>
    </div>
  );
}
