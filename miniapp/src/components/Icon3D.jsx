import { useState } from "react";
import { Sparkles } from "lucide-react";

import crystalHero from "../assets/3d/crystal-hero.png";
import usdtCoin from "../assets/3d/usdt-coin.png";
import giftBox from "../assets/3d/gift-box.png";
import telegram3d from "../assets/3d/telegram-3d.png";
import trophy3d from "../assets/3d/trophy-3d.png";
import streakBolt from "../assets/3d/streak-bolt.png";
import megaphone from "../assets/3d/megaphone.png";
import tasksClipboard from "../assets/3d/tasks-clipboard.png";
import watchAds from "../assets/3d/watch-ads.png";
import watchEarn3d from "../assets/3d/watch-earn-3d.png";
import referEarn from "../assets/3d/refer-earn.png";
import verifiedShield from "../assets/3d/verified-shield.png";
import cryptoWallet from "../assets/3d/crypto-wallet.png";
import tiktok3d from "../assets/3d/tiktok-3d.png";
import x3d from "../assets/3d/x-3d.png";
import tmToken from "../assets/3d/tm-token.png";
import streakFlame from "../assets/3d/streak-flame.png";
import bellNotify from "../assets/3d/bell-notify.png";

const ICON_MAP = {
  "crystal-hero": crystalHero,
  "usdt-coin": usdtCoin,
  "gift-box": giftBox,
  "telegram-3d": telegram3d,
  "trophy-3d": trophy3d,
  "streak-bolt": streakBolt,
  "megaphone": megaphone,
  "tasks-clipboard": tasksClipboard,
  "watch-ads": watchAds,
  "watch-earn-3d": watchEarn3d,
  "refer-earn": referEarn,
  "verified-shield": verifiedShield,
  "crypto-wallet": cryptoWallet,
  "tiktok-3d": tiktok3d,
  "x-3d": x3d,
  "tm-token": tmToken,
  "streak-flame": streakFlame,
  "bell-notify": bellNotify,
};

const ICON_ALIASES = {
  "watch-earn": "watch-ads",
  "watch-ads-3d": "watch-ads",
  tasks: "tasks-clipboard",
  refer: "refer-earn",
  wallet: "crypto-wallet",
  shield: "verified-shield",
  bolt: "streak-bolt",
  streak: "streak-flame",
  tm: "tm-token",
  bell: "bell-notify",
  x: "x-3d",
  twitter: "x-3d",
  tiktok: "tiktok-3d",
  telegram: "telegram-3d",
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
  const src = ICON_MAP[resolvedName];

  const shadowClass =
    glow === "gold"
      ? "drop-shadow-[0_14px_24px_rgba(243,186,47,0.38)]"
      : glow === "none"
      ? ""
      : "drop-shadow-[0_14px_24px_rgba(38,161,123,0.38)]";

  if (failed || !src) {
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
      src={src}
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
