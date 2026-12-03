import { useEffect, useMemo, useRef, useState } from "react";
import {
  AlertCircle,
  ArrowLeft,
  ArrowRight,
  Bell,
  Check,
  CheckCircle2,
  Copy,
  Loader2,
  ShieldCheck,
  Sparkles,
} from "lucide-react";
import { Icon3D } from "../components/Icon3D";
import { createClientOrder, getOrderQuote, verifyBotAdmin } from "../lib/orderApi";
import { copyToClipboard, haptic, setupBackButton } from "../lib/tg";
import { platformIconName, platformLabel } from "./PackageCatalog";

function parsePresets(pkg) {
  if (Array.isArray(pkg?.presets) && pkg.presets.length > 0) {
    return pkg.presets;
  }
  const raw = String(pkg?.presets_csv || "100,250,500,1000,2500,5000");
  return raw
    .split(",")
    .map((v) => parseInt(v.trim(), 10))
    .filter((n) => Number.isFinite(n) && n > 0);
}

function getIncludedXActions(pkg) {
  const slug = String(pkg?.slug || "").toLowerCase();
  if (slug.includes("full_combo")) return ["Follow", "Like", "Retweet", "Comment"];
  if (slug.includes("like_rt")) return ["Like", "Retweet"];
  if (slug.includes("follow")) return ["Follow"];
  return ["Engage"];
}

function computeLocalQuote(pkg, qty, qualityTier, retentionHours, extraOptions, rules) {
  const safeQty = Math.max(1, Number(qty) || 0);
  const price1k = Number(pkg?.price_per_1k || 0);
  const base = Number(((price1k / 1000) * safeQty).toFixed(4));
  const addons = [];
  const plat = String(pkg?.platform || "telegram").toLowerCase();

  const addPct = (label, pctVal) => {
    const pct = Number(pctVal || 0);
    if (pct > 0) {
      const amt = Number(((base * pct) / 100).toFixed(4));
      if (amt > 0) addons.push({ label: `${label} (+${pct}%)`, amount_usdt: amt });
    }
  };

  if (qualityTier === "organic") {
    addPct("Organic Only Shield", rules?.order_organic_surcharge_pct ?? rules?.organic_surcharge_pct ?? 25);
  }
  if (plat === "telegram") {
    if (retentionHours === 48) addPct("48h Hold Retention", rules?.tg_ret_48h_pct ?? 15);
    else if (retentionHours === 72) addPct("72h Hold Retention", rules?.tg_ret_72h_pct ?? 30);
    else if (retentionHours >= 168) addPct("7-Day Hold Retention", rules?.tg_ret_168h_pct ?? 60);
  }
  if (plat === "x" || plat === "twitter") {
    const age = Number(extraOptions?.min_account_age_days || 0);
    if (age >= 180) addPct("180+ Days Account Age", rules?.x_age_180d_pct ?? 35);
    else if (age >= 90) addPct("90+ Days Account Age", rules?.x_age_90d_pct ?? 20);
  }
  if (plat === "x" || plat === "twitter" || plat === "tiktok") {
    const mf = Number(extraOptions?.min_followers || 0);
    if (mf >= 200) addPct("200+ Followers Filter", rules?.min_followers_200_pct ?? 40);
    else if (mf >= 50) addPct("50+ Followers Filter", rules?.min_followers_50_pct ?? 20);
  }
  if (extraOptions?.priority_push) {
    const fee = Number(rules?.priority_push_fee_usdt ?? 2);
    if (fee > 0) addons.push({ label: "Priority Bot Push Alert", amount_usdt: fee });
  }

  const addonTotal = Number(addons.reduce((s, a) => s + a.amount_usdt, 0).toFixed(4));
  const finalPrice = Number((base + addonTotal).toFixed(4));
  return {
    base_price_usdt: base,
    addon_price_usdt: addonTotal,
    final_price_usdt: finalPrice,
    addons,
  };
}

export default function OrderConfigurator({
  pkg,
  pricingRules,
  mainBotUsername,
  onBack,
  onOrderCreated,
  onToast,
}) {
  const platform = String(pkg?.platform || "telegram").toLowerCase();
  const isTelegram = platform === "telegram";
  const isX = platform === "x" || platform === "twitter";
  const isTikTok = platform === "tiktok";

  const minQty = Number(pkg?.min_qty || 50);
  const maxQty = Number(pkg?.max_qty || 50000);
  const presets = useMemo(() => parsePresets(pkg), [pkg]);
  const defaultQty = useMemo(() => {
    const candidate = presets.find((p) => p >= minQty && p <= maxQty);
    return candidate || Math.max(minQty, 100);
  }, [presets, minQty, maxQty]);

  const [quantity, setQuantity] = useState(defaultQty);
  const [qtyInput, setQtyInput] = useState(String(defaultQty));
  const [qualityTier, setQualityTier] = useState("organic");
  const [retentionHours, setRetentionHours] = useState(isTelegram ? 24 : 0);
  const [minAccountAge, setMinAccountAge] = useState(0);
  const [minFollowers, setMinFollowers] = useState(0);
  const [priorityPush, setPriorityPush] = useState(false);

  const [taskTitle, setTaskTitle] = useState("");
  const [targetUrl, setTargetUrl] = useState("");
  const [instructions, setInstructions] = useState("");

  // Telegram Bot Admin Verification state
  const [verifyingAdmin, setVerifyingAdmin] = useState(false);
  const [adminCheck, setAdminCheck] = useState(null); // { is_admin, chat_id, title, username, message }
  const [copiedBot, setCopiedBot] = useState(false);

  // Server-synced quote state
  const [serverQuote, setServerQuote] = useState(null);
  const [quoteLoading, setQuoteLoading] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [errorMsg, setErrorMsg] = useState("");

  const quoteReqIdRef = useRef(0);

  useEffect(() => {
    return setupBackButton(true, onBack);
  }, [onBack]);

  const extraOptions = useMemo(() => {
    const opts = {
      priority_push: priorityPush,
    };
    if (isX) {
      opts.x_actions = getIncludedXActions(pkg).map((a) => a.toLowerCase());
      if (minAccountAge > 0) opts.min_account_age_days = minAccountAge;
    }
    if ((isX || isTikTok) && minFollowers > 0) {
      opts.min_followers = minFollowers;
    }
    if (isTelegram && adminCheck?.is_admin) {
      opts.bot_admin_verified = true;
    }
    return opts;
  }, [priorityPush, isX, isTikTok, isTelegram, pkg, minAccountAge, minFollowers, adminCheck]);

  const qtyValid = Number.isInteger(quantity) && quantity >= minQty && quantity <= maxQty;

  const localQuote = useMemo(
    () =>
      computeLocalQuote(
        pkg,
        qtyValid ? quantity : minQty,
        qualityTier,
        isTelegram ? retentionHours : 0,
        extraOptions,
        pricingRules
      ),
    [pkg, qtyValid, quantity, minQty, qualityTier, isTelegram, retentionHours, extraOptions, pricingRules]
  );

  // Debounced 250ms sync with POST /api/order/quote
  useEffect(() => {
    if (!qtyValid || !pkg?.id) return;
    const reqId = ++quoteReqIdRef.current;
    const timer = setTimeout(async () => {
      setQuoteLoading(true);
      try {
        const res = await getOrderQuote({
          package_id: pkg.id,
          quantity,
          quality_tier: qualityTier,
          retention_hours: isTelegram ? retentionHours : 0,
          extra_options: extraOptions,
        });
        if (quoteReqIdRef.current === reqId && res?.quote) {
          setServerQuote(res.quote);
        }
      } catch (_) {
        // Fall back silently to localQuote
      } finally {
        if (quoteReqIdRef.current === reqId) {
          setQuoteLoading(false);
        }
      }
    }, 250);
    return () => clearTimeout(timer);
  }, [pkg?.id, quantity, qtyValid, qualityTier, isTelegram, retentionHours, extraOptions]);

  const activeQuote = serverQuote || localQuote;

  const handleQtyChange = (raw) => {
    const digits = raw.replace(/[^\d]/g, "");
    setQtyInput(digits);
    const parsed = parseInt(digits, 10);
    setQuantity(Number.isFinite(parsed) ? parsed : 0);
  };

  const handleCopyMainBot = async () => {
    const handle = mainBotUsername ? `@${mainBotUsername.replace(/^@/, "")}` : "@TaskMineBot";
    const ok = await copyToClipboard(handle);
    if (ok) {
      haptic("success");
      setCopiedBot(true);
      onToast?.(`Copied ${handle}`, "success");
      setTimeout(() => setCopiedBot(false), 1800);
    }
  };

  const handleVerifyBotAdmin = async () => {
    const trimmed = targetUrl.trim();
    if (!trimmed) {
      haptic("warning");
      setAdminCheck({
        is_admin: false,
        message: "Enter your Telegram @username or public t.me link above first.",
      });
      return;
    }
    setVerifyingAdmin(true);
    setErrorMsg("");
    haptic("light");
    try {
      const res = await verifyBotAdmin(trimmed);
      setAdminCheck(res);
      if (res?.is_admin) {
        haptic("success");
        if (!taskTitle.trim() && res.title) {
          setTaskTitle(`Join ${res.title}`);
        }
      } else {
        haptic("error");
      }
    } catch (err) {
      haptic("error");
      setAdminCheck({
        is_admin: false,
        message: err?.message || "Verification failed. Please retry.",
      });
    } finally {
      setVerifyingAdmin(false);
    }
  };

  const canSubmit =
    qtyValid &&
    taskTitle.trim().length >= 3 &&
    targetUrl.trim().length >= 3 &&
    (!isTelegram || Boolean(adminCheck?.is_admin)) &&
    !submitting;

  const handleProceed = async () => {
    setErrorMsg("");
    if (!qtyValid) {
      setErrorMsg(`Quantity must be between ${minQty.toLocaleString()} and ${maxQty.toLocaleString()}.`);
      haptic("warning");
      return;
    }
    if (taskTitle.trim().length < 3) {
      setErrorMsg("Please enter a campaign title (at least 3 characters).");
      haptic("warning");
      return;
    }
    if (targetUrl.trim().length < 3) {
      setErrorMsg("Please enter the target URL or @username.");
      haptic("warning");
      return;
    }
    if (isTelegram && !adminCheck?.is_admin) {
      setErrorMsg("Please add our main bot as Administrator and tap 'Verify Bot Admin' first.");
      haptic("warning");
      return;
    }

    setSubmitting(true);
    haptic("medium");
    try {
      const res = await createClientOrder({
        package_id: pkg.id,
        task_title: taskTitle.trim(),
        target_url: targetUrl.trim(),
        target_chat_id: adminCheck?.chat_id || null,
        target_username: adminCheck?.username || null,
        instructions: instructions.trim() || null,
        quantity,
        quality_tier: qualityTier,
        retention_hours: isTelegram ? retentionHours : 0,
        extra_options: extraOptions,
      });
      haptic("success");
      onOrderCreated?.(res.order, res.invoice);
    } catch (err) {
      haptic("error");
      setErrorMsg(err?.message || "Could not create order. Please check your inputs.");
    } finally {
      setSubmitting(false);
    }
  };

  const organicPct = pricingRules?.order_organic_surcharge_pct ?? pricingRules?.organic_surcharge_pct ?? 25;
  const ret48 = pricingRules?.tg_ret_48h_pct ?? 15;
  const ret72 = pricingRules?.tg_ret_72h_pct ?? 30;
  const ret168 = pricingRules?.tg_ret_168h_pct ?? 60;
  const xAge90 = pricingRules?.x_age_90d_pct ?? 20;
  const xAge180 = pricingRules?.x_age_180d_pct ?? 35;
  const minF50 = pricingRules?.min_followers_50_pct ?? 20;
  const minF200 = pricingRules?.min_followers_200_pct ?? 40;
  const pushFee = Number(pricingRules?.priority_push_fee_usdt ?? 2);
  const botHandle = mainBotUsername ? `@${mainBotUsername.replace(/^@/, "")}` : "@TaskMineBot";

  return (
    <div className="space-y-4 pb-44">
      {/* Top Bar */}
      <div className="flex items-center gap-3">
        <button
          type="button"
          onClick={() => {
            haptic("light");
            onBack();
          }}
          className="w-10 h-10 rounded-xl tm-glass-card flex items-center justify-center text-[var(--tm-text-primary)] active:scale-95"
          aria-label="Back"
        >
          <ArrowLeft className="w-5 h-5" />
        </button>
        <div className="min-w-0 flex-1 flex items-center gap-2.5">
          <Icon3D name={platformIconName(platform)} className="w-9 h-9" />
          <div className="min-w-0">
            <h2 className="text-[15px] font-extrabold truncate text-[var(--tm-text-primary)]">
              {pkg.title}
            </h2>
            <p className="text-[11.5px] text-[var(--tm-text-secondary)]">
              {platformLabel(platform)} • ${Number(pkg.price_per_1k || 0).toFixed(2)} / 1K Base
            </p>
          </div>
        </div>
      </div>

      {/* 1. Bundle Quantity Selector */}
      <section className="tm-glass-card p-4 space-y-3">
        <div className="flex items-center justify-between">
          <h3 className="text-[13.5px] font-extrabold text-[var(--tm-text-primary)]">
            1. Select Bundle Quantity
          </h3>
          <span className="text-[11px] font-semibold text-[var(--tm-text-secondary)]">
            Min {minQty.toLocaleString()} – Max {maxQty.toLocaleString()}
          </span>
        </div>

        <div className="grid grid-cols-3 gap-2">
          {presets.map((val) => {
            const active = quantity === val;
            return (
              <button
                key={val}
                type="button"
                onClick={() => {
                  haptic("selection");
                  setQuantity(val);
                  setQtyInput(String(val));
                }}
                className={`py-2.5 px-2 rounded-xl text-[13px] font-extrabold border transition-all ${
                  active
                    ? "tm-segmented-active text-[#05110E] border-emerald-300/60"
                    : "bg-black/15 border-white/10 text-[var(--tm-text-primary)] hover:border-emerald-400/35"
                }`}
              >
                {val.toLocaleString()}
              </button>
            );
          })}
        </div>

        <div className="space-y-1">
          <label className="text-[11.5px] font-semibold text-[var(--tm-text-secondary)]">
            Or enter custom quantity
          </label>
          <input
            type="text"
            inputMode="numeric"
            value={qtyInput}
            onChange={(e) => handleQtyChange(e.target.value)}
            placeholder={`${minQty} – ${maxQty}`}
            className="w-full rounded-xl bg-black/20 border border-white/15 px-3.5 py-2.5 text-[14px] font-bold text-[var(--tm-text-primary)] placeholder:text-[var(--tm-text-secondary)]/60 focus:outline-none focus:border-emerald-400"
          />
          {!qtyValid && (
            <p className="text-[11.5px] font-semibold text-rose-400">
              Quantity must be between {minQty.toLocaleString()} and {maxQty.toLocaleString()}.
            </p>
          )}
        </div>
      </section>

      {/* 2. Audience Quality & Platform Feature Add-Ons */}
      <section className="tm-glass-card p-4 space-y-4">
        <h3 className="text-[13.5px] font-extrabold text-[var(--tm-text-primary)]">
          2. Quality Shield &amp; Features
        </h3>

        {/* Quality Switcher */}
        <div className="grid grid-cols-2 gap-2.5">
          <button
            type="button"
            onClick={() => {
              haptic("selection");
              setQualityTier("standard");
            }}
            className={`p-3 rounded-2xl text-left border transition-all ${
              qualityTier === "standard"
                ? "border-emerald-400 bg-emerald-500/15"
                : "border-white/10 bg-black/15"
            }`}
          >
            <div className="text-[12.5px] font-extrabold text-[var(--tm-text-primary)]">
              Standard (All Users)
            </div>
            <div className="text-[11px] font-bold text-emerald-400 mt-0.5">Base Rate</div>
            <p className="text-[10.5px] text-[var(--tm-text-secondary)] mt-1 leading-snug">
              Fastest delivery across all active earners.
            </p>
          </button>

          <button
            type="button"
            onClick={() => {
              haptic("selection");
              setQualityTier("organic");
            }}
            className={`p-3 rounded-2xl text-left border transition-all relative ${
              qualityTier === "organic"
                ? "border-emerald-400 bg-emerald-500/15 shadow-[0_0_20px_rgba(38,161,123,0.22)]"
                : "border-white/10 bg-black/15"
            }`}
          >
            <div className="flex items-center gap-1 text-[12.5px] font-extrabold text-[var(--tm-text-primary)]">
              Organic Only 🛡️
            </div>
            <div className="text-[11px] font-bold text-amber-400 mt-0.5">+{organicPct}%</div>
            <p className="text-[10.5px] text-[var(--tm-text-secondary)] mt-1 leading-snug">
              Blocks multi-account &amp; duplicate devices (1 real phone = 1 completion).
            </p>
          </button>
        </div>

        {/* Telegram Retention Selector */}
        {isTelegram && (
          <div className="space-y-2">
            <label className="text-[12px] font-bold text-[var(--tm-text-primary)]">
              Member Hold / Retention Duration
            </label>
            <div className="grid grid-cols-2 gap-2">
              {[
                { hrs: 24, label: "24 Hours", tag: "Included" },
                { hrs: 48, label: "48 Hours", tag: `+${ret48}%` },
                { hrs: 72, label: "72 Hours", tag: `+${ret72}%` },
                { hrs: 168, label: "7 Days (168h)", tag: `+${ret168}%` },
              ].map((opt) => {
                const active = retentionHours === opt.hrs;
                return (
                  <button
                    key={opt.hrs}
                    type="button"
                    onClick={() => {
                      haptic("selection");
                      setRetentionHours(opt.hrs);
                    }}
                    className={`p-2.5 rounded-xl border text-left transition-all ${
                      active
                        ? "border-emerald-400 bg-emerald-500/15"
                        : "border-white/10 bg-black/15"
                    }`}
                  >
                    <div className="text-[12.5px] font-bold text-[var(--tm-text-primary)]">
                      {opt.label}
                    </div>
                    <div
                      className={`text-[11px] font-bold ${
                        opt.hrs === 24 ? "text-emerald-400" : "text-amber-400"
                      }`}
                    >
                      {opt.tag}
                    </div>
                  </button>
                );
              })}
            </div>
          </div>
        )}

        {/* X (Twitter) Included Actions & Filters */}
        {isX && (
          <div className="space-y-3">
            <div className="space-y-1.5">
              <div className="text-[12px] font-bold text-[var(--tm-text-primary)]">
                Included Engagement Actions
              </div>
              <div className="flex flex-wrap gap-1.5">
                {getIncludedXActions(pkg).map((act) => (
                  <span
                    key={act}
                    className="inline-flex items-center gap-1 rounded-full bg-emerald-500/15 border border-emerald-400/30 px-2.5 py-1 text-[11px] font-bold text-emerald-300"
                  >
                    <Check className="w-3 h-3" />
                    {act}
                  </span>
                ))}
              </div>
            </div>

            <div className="space-y-1.5">
              <div className="text-[12px] font-bold text-[var(--tm-text-primary)]">
                X Account Age Filter
              </div>
              <div className="grid grid-cols-3 gap-1.5">
                {[
                  { days: 0, label: "Any Verified", tag: "Included" },
                  { days: 90, label: "90+ Days", tag: `+${xAge90}%` },
                  { days: 180, label: "180+ Days", tag: `+${xAge180}%` },
                ].map((opt) => (
                  <button
                    key={opt.days}
                    type="button"
                    onClick={() => {
                      haptic("selection");
                      setMinAccountAge(opt.days);
                    }}
                    className={`p-2 rounded-xl border text-center transition-all ${
                      minAccountAge === opt.days
                        ? "border-emerald-400 bg-emerald-500/15"
                        : "border-white/10 bg-black/15"
                    }`}
                  >
                    <div className="text-[11.5px] font-bold text-[var(--tm-text-primary)]">
                      {opt.label}
                    </div>
                    <div
                      className={`text-[10.5px] font-bold ${
                        opt.days === 0 ? "text-emerald-400" : "text-amber-400"
                      }`}
                    >
                      {opt.tag}
                    </div>
                  </button>
                ))}
              </div>
            </div>
          </div>
        )}

        {/* X & TikTok Minimum Followers Filter */}
        {(isX || isTikTok) && (
          <div className="space-y-1.5">
            <div className="text-[12px] font-bold text-[var(--tm-text-primary)]">
              Minimum Followers Filter
            </div>
            <div className="grid grid-cols-3 gap-1.5">
              {[
                { count: 0, label: isTikTok ? "Any TikTok" : "Any Followers", tag: "Included" },
                { count: 50, label: "50+ Followers", tag: `+${minF50}%` },
                { count: 200, label: "200+ Followers", tag: `+${minF200}%` },
              ].map((opt) => (
                <button
                  key={opt.count}
                  type="button"
                  onClick={() => {
                    haptic("selection");
                    setMinFollowers(opt.count);
                  }}
                  className={`p-2 rounded-xl border text-center transition-all ${
                    minFollowers === opt.count
                      ? "border-emerald-400 bg-emerald-500/15"
                      : "border-white/10 bg-black/15"
                  }`}
                >
                  <div className="text-[11.5px] font-bold text-[var(--tm-text-primary)]">
                    {opt.label}
                  </div>
                  <div
                    className={`text-[10.5px] font-bold ${
                      opt.count === 0 ? "text-emerald-400" : "text-amber-400"
                    }`}
                  >
                    {opt.tag}
                  </div>
                </button>
              ))}
            </div>
          </div>
        )}

        {/* Priority Private Bot Push Alert Toggle */}
        <button
          type="button"
          onClick={() => {
            haptic("selection");
            setPriorityPush((v) => !v);
          }}
          className={`w-full p-3 rounded-2xl border flex items-center justify-between gap-3 text-left transition-all ${
            priorityPush
              ? "border-amber-400/60 bg-amber-500/12"
              : "border-white/10 bg-black/15"
          }`}
        >
          <div className="flex items-start gap-2.5 min-w-0">
            <div className="w-8 h-8 rounded-xl bg-amber-400/15 border border-amber-400/30 flex items-center justify-center shrink-0 mt-0.5">
              <Bell className="w-4 h-4 text-amber-400" />
            </div>
            <div className="min-w-0">
              <div className="text-[12.5px] font-extrabold text-[var(--tm-text-primary)]">
                Priority Push Notification (+${pushFee.toFixed(2)} USDT)
              </div>
              <p className="text-[11px] text-[var(--tm-text-secondary)] leading-snug mt-0.5">
                Send a direct private bot alert to active workers as soon as your campaign goes live.
              </p>
            </div>
          </div>
          <div
            className={`w-11 h-6 rounded-full p-0.5 transition-colors shrink-0 ${
              priorityPush ? "bg-emerald-500" : "bg-slate-600/70"
            }`}
          >
            <div
              className={`w-5 h-5 rounded-full bg-white shadow transition-transform ${
                priorityPush ? "translate-x-5" : "translate-x-0"
              }`}
            />
          </div>
        </button>
      </section>

      {/* 3. Campaign Details & Mandatory Telegram Bot Admin Check */}
      <section className="tm-glass-card p-4 space-y-3">
        <h3 className="text-[13.5px] font-extrabold text-[var(--tm-text-primary)]">
          3. Campaign Details
        </h3>

        <div className="space-y-1">
          <label className="text-[11.5px] font-semibold text-[var(--tm-text-secondary)]">
            Campaign / Task Title *
          </label>
          <input
            type="text"
            maxLength={120}
            value={taskTitle}
            onChange={(e) => setTaskTitle(e.target.value)}
            placeholder={
              isTelegram
                ? "e.g. Join Crypto Alpha Signals Channel"
                : isX
                ? "e.g. Follow @YourProject on X"
                : "e.g. Follow @YourCreator on TikTok"
            }
            className="w-full rounded-xl bg-black/20 border border-white/15 px-3.5 py-2.5 text-[13.5px] text-[var(--tm-text-primary)] placeholder:text-[var(--tm-text-secondary)]/60 focus:outline-none focus:border-emerald-400"
          />
        </div>

        <div className="space-y-1">
          <label className="text-[11.5px] font-semibold text-[var(--tm-text-secondary)]">
            {isTelegram
              ? "Target Channel/Group Link or @username *"
              : isX
              ? "Target X Profile or Post URL *"
              : "Target TikTok Profile or Video URL *"}
          </label>
          <input
            type="text"
            maxLength={500}
            value={targetUrl}
            onChange={(e) => {
              setTargetUrl(e.target.value);
              if (adminCheck) setAdminCheck(null);
            }}
            placeholder={
              isTelegram
                ? "https://t.me/yourchannel or @yourchannel"
                : isX
                ? "https://x.com/username/status/..."
                : "https://www.tiktok.com/@username"
            }
            className="w-full rounded-xl bg-black/20 border border-white/15 px-3.5 py-2.5 text-[13.5px] text-[var(--tm-text-primary)] placeholder:text-[var(--tm-text-secondary)]/60 focus:outline-none focus:border-emerald-400"
          />
        </div>

        <div className="space-y-1">
          <label className="text-[11.5px] font-semibold text-[var(--tm-text-secondary)]">
            Worker Instructions (Optional)
          </label>
          <textarea
            rows={2}
            maxLength={500}
            value={instructions}
            onChange={(e) => setInstructions(e.target.value)}
            placeholder="Any extra note for our review team..."
            className="w-full rounded-xl bg-black/20 border border-white/15 px-3.5 py-2 text-[13px] text-[var(--tm-text-primary)] placeholder:text-[var(--tm-text-secondary)]/60 focus:outline-none focus:border-emerald-400 resize-none"
          />
        </div>

        {/* Mandatory Telegram Bot-Admin Verification Box */}
        {isTelegram && (
          <div className="rounded-2xl border border-emerald-400/30 bg-emerald-500/8 p-3.5 space-y-3">
            <div className="flex items-start gap-2.5">
              <Icon3D name="verified-shield" className="w-8 h-8 shrink-0" />
              <div className="text-[12px] leading-relaxed text-[var(--tm-text-secondary)]">
                <span className="font-extrabold text-[var(--tm-text-primary)]">Required:</span>{" "}
                Add <code className="font-bold text-emerald-400">{botHandle}</code> as{" "}
                <b className="text-[var(--tm-text-primary)]">Administrator</b> in your channel/group
                so our bot can verify joins automatically.
              </div>
            </div>

            <div className="grid grid-cols-2 gap-2">
              <button
                type="button"
                onClick={handleCopyMainBot}
                className="py-2 px-3 rounded-xl border border-white/15 bg-black/20 text-[12px] font-bold text-[var(--tm-text-primary)] inline-flex items-center justify-center gap-1.5 active:scale-95"
              >
                {copiedBot ? <Check className="w-3.5 h-3.5 text-emerald-400" /> : <Copy className="w-3.5 h-3.5" />}
                {copiedBot ? "Copied!" : `Copy ${botHandle}`}
              </button>

              <button
                type="button"
                disabled={verifyingAdmin}
                onClick={handleVerifyBotAdmin}
                className="tm-btn-3d-emerald py-2 px-3 text-[12px] inline-flex items-center justify-center gap-1.5 disabled:opacity-60"
              >
                {verifyingAdmin ? (
                  <>
                    <Loader2 className="w-3.5 h-3.5 animate-spin" />
                    Checking...
                  </>
                ) : (
                  <>
                    <ShieldCheck className="w-3.5 h-3.5" />
                    Verify Bot Admin ✓
                  </>
                )}
              </button>
            </div>

            {adminCheck && (
              <div
                className={`rounded-xl px-3 py-2 text-[11.5px] font-semibold flex items-start gap-2 ${
                  adminCheck.is_admin
                    ? "bg-emerald-500/20 border border-emerald-400/40 text-emerald-300"
                    : "bg-rose-500/15 border border-rose-400/35 text-rose-300"
                }`}
              >
                {adminCheck.is_admin ? (
                  <CheckCircle2 className="w-4 h-4 shrink-0 mt-0.5 text-emerald-400" />
                ) : (
                  <AlertCircle className="w-4 h-4 shrink-0 mt-0.5 text-rose-400" />
                )}
                <span>
                  {adminCheck.is_admin
                    ? `Verified Admin in ${adminCheck.title || targetUrl} ✓`
                    : adminCheck.message}
                </span>
              </div>
            )}
          </div>
        )}

        {errorMsg && (
          <div className="rounded-xl bg-rose-500/15 border border-rose-400/35 px-3 py-2 text-[12px] font-semibold text-rose-300 flex items-start gap-2">
            <AlertCircle className="w-4 h-4 shrink-0 mt-0.5 text-rose-400" />
            <span>{errorMsg}</span>
          </div>
        )}
      </section>

      {/* 4. Sticky Live Quote & Checkout Footer */}
      <div className="fixed bottom-0 left-0 right-0 z-40 px-3 pb-3 pt-2 bg-gradient-to-t from-[var(--bg-obsidian)] via-[var(--bg-obsidian)]/95 to-transparent">
        <div className="max-w-lg mx-auto tm-glass-card p-3.5 space-y-2.5 border-emerald-400/30">
          <div className="flex items-center justify-between text-[11.5px] text-[var(--tm-text-secondary)]">
            <span>
              Base: <b className="text-[var(--tm-text-primary)]">${Number(activeQuote.base_price_usdt || 0).toFixed(2)}</b>
              {" + "}
              Features: <b className="text-amber-400">+${Number(activeQuote.addon_price_usdt || 0).toFixed(2)}</b>
            </span>
            <span className="inline-flex items-center gap-1 text-[11px] font-bold text-emerald-400">
              {quoteLoading ? <Loader2 className="w-3 h-3 animate-spin" /> : <Sparkles className="w-3 h-3" />}
              Exact Quote
            </span>
          </div>

          <div className="flex items-center justify-between">
            <div>
              <div className="text-[10.5px] uppercase tracking-wider font-bold text-[var(--tm-text-secondary)]">
                Final Payable Total
              </div>
              <div className="text-[19px] font-black text-[var(--tm-text-primary)] leading-tight">
                ${Number(activeQuote.final_price_usdt || 0).toFixed(2)}{" "}
                <span className="text-[12px] font-bold text-emerald-400">USDT</span>
              </div>
            </div>

            <button
              type="button"
              disabled={!canSubmit}
              onClick={handleProceed}
              className="tm-btn-3d-gold px-4 py-3 text-[13px] inline-flex items-center gap-1.5 disabled:opacity-45 disabled:cursor-not-allowed"
            >
              {submitting ? (
                <>
                  <Loader2 className="w-4 h-4 animate-spin" />
                  Creating...
                </>
              ) : (
                <>
                  Proceed to Payment (${Number(activeQuote.final_price_usdt || 0).toFixed(2)})
                  <ArrowRight className="w-4 h-4" />
                </>
              )}
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}
