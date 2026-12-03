import { useMemo, useState } from "react";
import { ArrowRight, ShieldCheck, Sparkles } from "lucide-react";
import { Icon3D } from "../components/Icon3D";
import { haptic } from "../lib/tg";

const PLATFORM_TABS = [
  { id: "all", label: "All" },
  { id: "telegram", label: "Telegram" },
  { id: "x", label: "X / Twitter" },
  { id: "tiktok", label: "TikTok" },
];

export function platformIconName(platform) {
  const p = String(platform || "telegram").toLowerCase();
  if (p === "x" || p === "twitter") return "x-3d";
  if (p === "tiktok") return "tiktok-3d";
  return "telegram-3d";
}

export function platformLabel(platform) {
  const p = String(platform || "telegram").toLowerCase();
  if (p === "x" || p === "twitter") return "X (Twitter)";
  if (p === "tiktok") return "TikTok";
  return "Telegram";
}

export function unitNoun(pkg) {
  const action = String(pkg?.action_type || "").toLowerCase();
  const plat = String(pkg?.platform || "").toLowerCase();
  if (plat === "telegram") return "member";
  if (action.includes("follow")) return "follower";
  return "action";
}

export default function PackageCatalog({ packages = [], onSelectPackage, portalEnabled = true }) {
  const [filter, setFilter] = useState("all");

  const filtered = useMemo(() => {
    if (filter === "all") return packages;
    return packages.filter((p) => {
      const plat = String(p.platform || "").toLowerCase();
      if (filter === "x") return plat === "x" || plat === "twitter";
      return plat === filter;
    });
  }, [packages, filter]);

  return (
    <div className="space-y-4">
      {/* Hero Banner */}
      <div className="tm-hero-gradient p-5">
        <div className="relative z-10 flex items-center justify-between gap-3">
          <div className="min-w-0 flex-1 space-y-1.5">
            <div className="inline-flex items-center gap-1.5 rounded-full bg-emerald-400/15 border border-emerald-400/30 px-2.5 py-0.5 text-[11px] font-bold text-emerald-300 light-badge-emerald">
              <Sparkles className="w-3 h-3" />
              Verified Real Earner Network
            </div>
            <h1 className="text-[19px] leading-snug font-extrabold tracking-tight text-[var(--tm-text-primary)]">
              Launch Verified Social Campaigns
            </h1>
            <p className="text-[12.5px] leading-relaxed text-[var(--tm-text-secondary)]">
              Real Telegram, X &amp; TikTok users with anti-duplicate device protection.
            </p>
          </div>
          <Icon3D name="megaphone" float glow="emerald" className="w-16 h-16 shrink-0" />
        </div>
      </div>

      {!portalEnabled && (
        <div className="tm-glass-card p-3.5 border-amber-400/35 bg-amber-500/10 text-[12.5px] text-amber-300 font-medium">
          Order submissions are temporarily paused by Admin for maintenance. You can still browse rates and track active orders.
        </div>
      )}

      {/* Platform Segmented Filter Bar */}
      <div className="tm-segmented-bar p-1 grid grid-cols-4 gap-1">
        {PLATFORM_TABS.map((tab) => {
          const active = filter === tab.id;
          return (
            <button
              key={tab.id}
              type="button"
              onClick={() => {
                haptic("selection");
                setFilter(tab.id);
              }}
              className={`py-2 px-1.5 rounded-xl text-[12px] font-bold transition-all ${
                active
                  ? "tm-segmented-active text-[#05110E]"
                  : "text-[var(--tm-text-secondary)] hover:text-[var(--tm-text-primary)]"
              }`}
            >
              {tab.label}
            </button>
          );
        })}
      </div>

      {/* Package Cards */}
      {filtered.length === 0 ? (
        <div className="tm-glass-card p-8 text-center space-y-2">
          <Icon3D name="tasks-clipboard" className="w-12 h-12 mx-auto" />
          <p className="text-sm font-bold text-[var(--tm-text-primary)]">No packages available</p>
          <p className="text-xs text-[var(--tm-text-secondary)]">
            Try switching platform tabs or check back shortly.
          </p>
        </div>
      ) : (
        <div className="space-y-3">
          {filtered.map((pkg) => {
            const price1k = Number(pkg.price_per_1k || 0);
            const perUnit = Number(pkg.unit_price || price1k / 1000);
            const minQty = Number(pkg.min_qty || 50);
            const maxQty = Number(pkg.max_qty || 50000);
            return (
              <div
                key={pkg.id}
                className="tm-glass-card p-4 space-y-3 transition-transform active:scale-[0.99]"
              >
                <div className="flex items-start gap-3">
                  <div className="w-12 h-12 rounded-2xl bg-emerald-500/10 border border-emerald-400/20 flex items-center justify-center shrink-0">
                    <Icon3D
                      name={platformIconName(pkg.platform)}
                      glow="emerald"
                      className="w-9 h-9"
                    />
                  </div>
                  <div className="min-w-0 flex-1">
                    <div className="flex items-start justify-between gap-2">
                      <h3 className="text-[14.5px] font-extrabold leading-tight text-[var(--tm-text-primary)]">
                        {pkg.title}
                      </h3>
                      <span className="shrink-0 rounded-full bg-amber-400/15 border border-amber-400/35 px-2.5 py-0.5 text-[11.5px] font-extrabold text-amber-400">
                        ${price1k.toFixed(2)} / 1K
                      </span>
                    </div>
                    <div className="mt-1 flex flex-wrap items-center gap-x-2.5 gap-y-1 text-[11.5px] text-[var(--tm-text-secondary)]">
                      <span className="font-semibold text-emerald-400">
                        ${perUnit.toFixed(4)} / {unitNoun(pkg)}
                      </span>
                      <span>•</span>
                      <span>
                        {minQty.toLocaleString()} – {maxQty.toLocaleString()} qty
                      </span>
                    </div>
                  </div>
                </div>

                {pkg.description && (
                  <p className="text-[12px] leading-relaxed text-[var(--tm-text-secondary)]">
                    {pkg.description}
                  </p>
                )}

                <div className="flex items-center justify-between gap-2 pt-0.5">
                  <span className="inline-flex items-center gap-1 text-[11px] font-semibold text-emerald-400/90">
                    <ShieldCheck className="w-3.5 h-3.5" />
                    Organic Shield Ready
                  </span>
                  <button
                    type="button"
                    disabled={!portalEnabled}
                    onClick={() => {
                      haptic("medium");
                      onSelectPackage(pkg);
                    }}
                    className="tm-btn-3d-emerald px-4 py-2 text-[12.5px] inline-flex items-center gap-1.5 disabled:opacity-50"
                  >
                    Select &amp; Configure
                    <ArrowRight className="w-3.5 h-3.5" />
                  </button>
                </div>
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
}
