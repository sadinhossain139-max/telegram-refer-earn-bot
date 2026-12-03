import { useState } from "react";
import { Check, Copy, ShieldCheck } from "lucide-react";
import { Icon3D } from "../components/Icon3D";
import { copyToClipboard, haptic } from "../lib/tg";
import { platformIconName } from "./PackageCatalog";

export default function RatesGuideView({
  packages = [],
  pricingRules = {},
  mainBotUsername = "",
  onToast,
}) {
  const [copied, setCopied] = useState(false);
  const botHandle = mainBotUsername ? `@${mainBotUsername.replace(/^@/, "")}` : "@TaskMineBot";

  const handleCopyBot = async () => {
    const ok = await copyToClipboard(botHandle);
    if (ok) {
      haptic("success");
      setCopied(true);
      onToast?.(`Copied ${botHandle}`, "success");
      setTimeout(() => setCopied(false), 1800);
    }
  };

  const organicPct = pricingRules.order_organic_surcharge_pct ?? pricingRules.organic_surcharge_pct ?? 25;
  const ret48 = pricingRules.tg_ret_48h_pct ?? 15;
  const ret72 = pricingRules.tg_ret_72h_pct ?? 30;
  const ret168 = pricingRules.tg_ret_168h_pct ?? 60;
  const xAge90 = pricingRules.x_age_90d_pct ?? 20;
  const xAge180 = pricingRules.x_age_180d_pct ?? 35;
  const minF50 = pricingRules.min_followers_50_pct ?? 20;
  const minF200 = pricingRules.min_followers_200_pct ?? 40;
  const pushFee = Number(pricingRules.priority_push_fee_usdt ?? 2);

  return (
    <div className="space-y-4">
      {/* Header Banner */}
      <div className="tm-hero-gradient p-5">
        <div className="relative z-10 flex items-center justify-between gap-3">
          <div className="space-y-1">
            <h2 className="text-[18px] font-extrabold text-[var(--tm-text-primary)]">
              Transparent 1K Rates &amp; Guide
            </h2>
            <p className="text-[12px] text-[var(--tm-text-secondary)]">
              No hidden fees. Every campaign is verified by our live Anti-Fraud &amp; Retention Engine.
            </p>
          </div>
          <Icon3D name="verified-shield" float glow="emerald" className="w-14 h-14 shrink-0" />
        </div>
      </div>

      {/* 1K Rate Sheet */}
      <section className="tm-glass-card p-4 space-y-3">
        <h3 className="text-[14px] font-extrabold text-[var(--tm-text-primary)]">
          Base 1,000 Completion Rates
        </h3>
        <div className="divide-y divide-white/10">
          {packages.map((p) => (
            <div key={p.id} className="py-2.5 flex items-center justify-between gap-3">
              <div className="flex items-center gap-2.5 min-w-0">
                <Icon3D name={platformIconName(p.platform)} className="w-7 h-7" />
                <div className="min-w-0">
                  <div className="text-[13px] font-bold text-[var(--tm-text-primary)] truncate">
                    {p.title}
                  </div>
                  <div className="text-[11px] text-[var(--tm-text-secondary)]">
                    Min {Number(p.min_qty || 50).toLocaleString()} – Max{" "}
                    {Number(p.max_qty || 50000).toLocaleString()}
                  </div>
                </div>
              </div>
              <div className="text-right shrink-0">
                <div className="text-[13px] font-black text-amber-400">
                  ${Number(p.price_per_1k || 0).toFixed(2)} / 1K
                </div>
                <div className="text-[10.5px] text-emerald-400 font-semibold">
                  ${(Number(p.price_per_1k || 0) / 1000).toFixed(4)} ea
                </div>
              </div>
            </div>
          ))}
        </div>
      </section>

      {/* Quality & Feature Boosters */}
      <section className="tm-glass-card p-4 space-y-2.5">
        <h3 className="text-[14px] font-extrabold text-[var(--tm-text-primary)] flex items-center gap-1.5">
          <ShieldCheck className="w-4 h-4 text-emerald-400" />
          Quality Shield &amp; Feature Add-Ons
        </h3>
        <div className="grid grid-cols-2 gap-2 text-[11.5px]">
          <div className="rounded-xl bg-black/15 border border-white/10 p-2.5">
            <div className="text-[var(--tm-text-secondary)]">Organic Only Shield</div>
            <div className="font-extrabold text-amber-400">+{organicPct}%</div>
          </div>
          <div className="rounded-xl bg-black/15 border border-white/10 p-2.5">
            <div className="text-[var(--tm-text-secondary)]">Priority Bot Push</div>
            <div className="font-extrabold text-amber-400">+${pushFee.toFixed(2)} USDT</div>
          </div>
          <div className="rounded-xl bg-black/15 border border-white/10 p-2.5">
            <div className="text-[var(--tm-text-secondary)]">TG Hold 48h / 72h / 7d</div>
            <div className="font-extrabold text-emerald-400">
              +{ret48}% / +{ret72}% / +{ret168}%
            </div>
          </div>
          <div className="rounded-xl bg-black/15 border border-white/10 p-2.5">
            <div className="text-[var(--tm-text-secondary)]">X Age 90d / 180d</div>
            <div className="font-extrabold text-emerald-400">
              +{xAge90}% / +{xAge180}%
            </div>
          </div>
          <div className="col-span-2 rounded-xl bg-black/15 border border-white/10 p-2.5 flex items-center justify-between">
            <span className="text-[var(--tm-text-secondary)]">Min Followers (50+ / 200+)</span>
            <span className="font-extrabold text-emerald-400">
              +{minF50}% / +{minF200}%
            </span>
          </div>
        </div>
      </section>

      {/* How Bot-Admin Verification Works */}
      <section className="tm-glass-card p-4 space-y-3">
        <div className="flex items-center justify-between gap-2">
          <h3 className="text-[14px] font-extrabold text-[var(--tm-text-primary)]">
            Telegram Bot-Admin Setup
          </h3>
          <button
            type="button"
            onClick={handleCopyBot}
            className="px-2.5 py-1 rounded-lg bg-emerald-500/15 border border-emerald-400/30 text-[11px] font-bold text-emerald-300 inline-flex items-center gap-1"
          >
            {copied ? <Check className="w-3 h-3" /> : <Copy className="w-3 h-3" />}
            {copied ? "Copied!" : botHandle}
          </button>
        </div>

        <ol className="space-y-2 text-[12px] text-[var(--tm-text-secondary)] leading-relaxed list-decimal list-inside">
          <li>
            Open your Telegram Channel or Group settings → <b>Administrators</b> → <b>Add Admin</b>.
          </li>
          <li>
            Search and add <code className="text-emerald-400 font-bold">{botHandle}</code> so our
            verification engine can check joins &amp; enforce hold duration.
          </li>
          <li>
            Tap <b>Verify Bot Admin ✓</b> inside the Order Configurator, submit USDT payment, and
            watch real verified members roll in!
          </li>
        </ol>
      </section>
    </div>
  );
}
