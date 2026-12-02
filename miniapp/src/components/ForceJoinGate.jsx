import { useState } from "react";
import { motion } from "framer-motion";
import {
  CheckCircle2,
  ExternalLink,
  Loader2,
  ShieldCheck,
} from "lucide-react";
import { haptic, openTelegramLink } from "../lib/tg";
import { TelegramLogo } from "./BrandIcons";
import { Icon3D } from "./Icon3D";

export function ForceJoinGate({ channels = [], missing = [], onVerify }) {
  const [verifying, setVerifying] = useState(false);
  const [visitedKeys, setVisitedKeys] = useState(() => new Set());
  const [errorMsg, setErrorMsg] = useState("");

  // Support both full `channels` array (with per-channel `joined`) and legacy `missing` array
  const displayChannels =
    Array.isArray(channels) && channels.length > 0
      ? channels
      : (missing || []).map((ch) => ({
          ...ch,
          url: ch.url || ch.invite_link || "",
          joined: false,
        }));

  const handleJoinClick = (channel) => {
    haptic("light");
    const key = channel.id ?? channel.chat_id ?? channel.title;
    setVisitedKeys((prev) => new Set(prev).add(key));
    const url = channel.url || channel.invite_link;
    if (url) {
      openTelegramLink(url);
    }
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
        setErrorMsg("Please join all required channels first, then tap Verify.");
      }
    } catch (err) {
      haptic("error");
      setErrorMsg(err?.message || "Verification failed. Please try again.");
    } finally {
      setVerifying(false);
    }
  };

  return (
    <div className="tm-ambient-bg min-h-screen flex flex-col justify-center px-4 py-8">
      <div className="max-w-md w-full mx-auto">
        <motion.div
          initial={{ opacity: 0, y: 16 }}
          animate={{ opacity: 1, y: 0 }}
          className="tm-glass-card p-5 space-y-5"
        >
          {/* Top 3D Telegram Visual */}
          <div className="flex flex-col items-center text-center pt-1">
            <div className="relative flex items-center justify-center mb-3">
              <div className="pointer-events-none absolute inset-0 rounded-full bg-gradient-to-tr from-sky-400/25 via-mint/25 to-emeraldBrand/20 blur-xl scale-125" />
              <Icon3D
                name="telegram-3d"
                alt="Official Telegram Channels"
                float
                className="relative z-10 w-20 h-20"
              />
            </div>

            <h1 className="text-xl font-extrabold text-white tracking-tight">
              Join Official Channels
            </h1>
            <p className="mt-1.5 text-xs text-slate-400 leading-relaxed max-w-xs">
              Please join our official Telegram channel(s) to unlock Task Mine
              and receive updates &amp; payout proofs.
            </p>
          </div>

          {/* Channel List */}
          <div className="space-y-2.5">
            {displayChannels.map((ch, idx) => {
              const key = ch.id ?? ch.chat_id ?? idx;
              const isJoined = Boolean(ch.joined);
              const visited = visitedKeys.has(key);
              const subLabel =
                ch.username ||
                (isJoined
                  ? "Membership verified"
                  : visited
                  ? "Opened — tap Verify below"
                  : "Required official channel");

              return (
                <motion.div
                  key={key}
                  initial={{ opacity: 0, x: -10 }}
                  animate={{ opacity: 1, x: 0 }}
                  transition={{ delay: idx * 0.05 }}
                  className={`flex items-center justify-between gap-3 p-3 rounded-2xl bg-[#0B1215]/80 border transition-colors ${
                    isJoined
                      ? "border-mint/45"
                      : "border-emerald-400/20"
                  }`}
                >
                  <div className="flex items-center gap-2.5 min-w-0">
                    <div className="w-9 h-9 rounded-xl bg-[#111C21] border border-sky-400/25 flex items-center justify-center shrink-0">
                      <TelegramLogo className="w-7 h-7" />
                    </div>
                    <div className="min-w-0">
                      <p className="text-sm font-bold text-white truncate">
                        {ch.title}
                      </p>
                      <p className="text-[11px] text-slate-400 truncate">
                        {subLabel}
                      </p>
                    </div>
                  </div>

                  {isJoined ? (
                    <span className="shrink-0 inline-flex items-center gap-1 px-3 py-1.5 rounded-full bg-emeraldBrand/20 border border-mint/45 text-xs font-extrabold text-mint">
                      <CheckCircle2 className="w-3.5 h-3.5" />
                      <span>Joined ✓</span>
                    </span>
                  ) : (
                    <button
                      type="button"
                      onClick={() => handleJoinClick(ch)}
                      className="shrink-0 tm-btn-3d-emerald px-3.5 py-1.5 text-xs flex items-center gap-1"
                    >
                      <span>Join</span>
                      <ExternalLink className="w-3 h-3" />
                    </button>
                  )}
                </motion.div>
              );
            })}
          </div>

          {errorMsg && (
            <motion.div
              initial={{ opacity: 0, y: -4 }}
              animate={{ opacity: 1, y: 0 }}
              className="px-3.5 py-2.5 rounded-xl bg-red-500/12 border border-red-500/30 text-xs font-medium text-red-400 text-center"
            >
              {errorMsg}
            </motion.div>
          )}

          {/* Verify Membership Sticky CTA */}
          <button
            type="button"
            disabled={verifying}
            onClick={handleVerifyAll}
            className="w-full py-3.5 px-4 tm-btn-3d-emerald flex items-center justify-center gap-2 text-sm disabled:opacity-65"
          >
            {verifying ? (
              <>
                <Loader2 className="w-4 h-4 animate-spin" />
                <span>Verifying Membership...</span>
              </>
            ) : (
              <>
                <ShieldCheck className="w-4 h-4" />
                <span>Verify Membership</span>
              </>
            )}
          </button>
        </motion.div>
      </div>
    </div>
  );
}
