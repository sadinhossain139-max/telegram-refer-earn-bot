import { useState } from "react";
import { Sparkles } from "lucide-react";

const ICON_ALIASES = {
  "watch-earn": "watch-ads",
  "watch-ads-3d": "watch-ads",
  "tasks": "tasks-clipboard",
  "refer": "refer-earn",
  "wallet": "crypto-wallet",
  "shield": "verified-shield",
  "bolt": "streak-bolt",
  "streak": "streak-bolt",
  "x": "x-3d",
  "twitter": "x-3d",
  "tiktok": "tiktok-3d",
  "telegram": "telegram-3d",
};

export function Icon3D({
  name,
  alt = "",
  float = false,
  className = "w-14 h-14",
  glow = "emerald", // "emerald" | "gold" | "none"
}) {
  const [failed, setFailed] = useState(false);

  const normalized = String(name || "")
    .trim()
    .replace(/\.png$/i, "");
  const resolvedName = ICON_ALIASES[normalized] || normalized;

  const shadowClass =
    glow === "gold"
      ? "drop-shadow-[0_14px_24px_rgba(243,186,47,0.38)]"
      : glow === "none"
      ? ""
      : "drop-shadow-[0_14px_24px_rgba(38,161,123,0.38)]";

  if (failed || !resolvedName) {
    return (
      <div
        aria-hidden={!alt}
        className={`inline-flex items-center justify-center rounded-2xl bg-gradient-to-br from-[#26A17B]/30 via-[#111C21]/90 to-[#F3BA2F]/20 border border-emerald-400/30 shadow-[inset_0_1px_0_rgba(255,255,255,0.2),0_10px_24px_rgba(0,0,0,0.45)] shrink-0 select-none ${
          float ? "tm-float" : ""
        } ${className}`}
      >
        <Sparkles className="w-1/2 h-1/2 text-mint" />
      </div>
    );
  }

  return (
    <img
      src={`/3d/${resolvedName}.png`}
      alt={alt}
      loading="eager"
      decoding="async"
      draggable={false}
      onError={() => setFailed(true)}
      className={`object-contain select-none pointer-events-none shrink-0 ${shadowClass} ${
        float ? "tm-float" : ""
      } ${className}`}
    />
  );
}
