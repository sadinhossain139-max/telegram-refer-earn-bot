import { useMemo, useState } from "react";
import { ArrowRight, Clock, RefreshCw, ShieldCheck } from "lucide-react";
import { Icon3D } from "../components/Icon3D";
import { haptic } from "../lib/tg";
import { platformIconName } from "./PackageCatalog";

const FILTERS = [
  { id: "all", label: "All" },
  { id: "awaiting_payment", label: "Unpaid" },
  { id: "pending_review", label: "In Review" },
  { id: "live", label: "Live" },
  { id: "completed", label: "Completed" },
];

const STATUS_STYLE = {
  awaiting_payment: {
    label: "Awaiting Payment",
    cls: "bg-amber-500/15 border-amber-400/40 text-amber-400",
  },
  pending_review: {
    label: "Pending Review",
    cls: "bg-sky-500/15 border-sky-400/40 text-sky-400",
  },
  live: {
    label: "Live",
    cls: "bg-emerald-500/15 border-emerald-400/40 text-emerald-400",
  },
  completed: {
    label: "Completed",
    cls: "bg-emerald-500/20 border-emerald-400/50 text-emerald-300",
  },
  rejected: {
    label: "Rejected",
    cls: "bg-rose-500/15 border-rose-400/40 text-rose-400",
  },
  cancelled: {
    label: "Cancelled",
    cls: "bg-slate-500/15 border-slate-400/35 text-slate-400",
  },
};

export default function MyOrdersView({
  orders = [],
  loading = false,
  onRefresh,
  onPayOrder,
  onBrowsePackages,
}) {
  const [filter, setFilter] = useState("all");

  const filtered = useMemo(() => {
    if (filter === "all") return orders;
    return orders.filter((o) => String(o.status || "").toLowerCase() === filter);
  }, [orders, filter]);

  return (
    <div className="space-y-4">
      <div className="flex items-center justify-between">
        <div>
          <h2 className="text-[17px] font-extrabold text-[var(--tm-text-primary)]">My Orders</h2>
          <p className="text-[11.5px] text-[var(--tm-text-secondary)]">
            Track delivery progress &amp; payment status live
          </p>
        </div>
        <button
          type="button"
          onClick={() => {
            haptic("light");
            onRefresh?.();
          }}
          className="px-3 py-2 rounded-xl tm-glass-card text-[12px] font-bold text-[var(--tm-text-primary)] inline-flex items-center gap-1.5 active:scale-95"
        >
          <RefreshCw className={`w-3.5 h-3.5 ${loading ? "animate-spin" : ""}`} />
          Refresh
        </button>
      </div>

      {/* Filter Pills */}
      <div className="flex items-center gap-1.5 overflow-x-auto pb-1 no-scrollbar">
        {FILTERS.map((f) => {
          const active = filter === f.id;
          return (
            <button
              key={f.id}
              type="button"
              onClick={() => {
                haptic("selection");
                setFilter(f.id);
              }}
              className={`shrink-0 px-3.5 py-1.5 rounded-full text-[12px] font-bold border transition-all ${
                active
                  ? "tm-segmented-active text-[#05110E] border-emerald-300/60"
                  : "tm-glass-card text-[var(--tm-text-secondary)] border-white/10"
              }`}
            >
              {f.label}
            </button>
          );
        })}
      </div>

      {/* Orders List */}
      {loading && orders.length === 0 ? (
        <div className="space-y-3">
          {[1, 2, 3].map((i) => (
            <div key={i} className="tm-glass-card p-4 h-32 tm-skeleton" />
          ))}
        </div>
      ) : filtered.length === 0 ? (
        <div className="tm-glass-card p-8 text-center space-y-3">
          <Icon3D name="tasks-clipboard" className="w-14 h-14 mx-auto" />
          <div className="space-y-1">
            <h3 className="text-[14.5px] font-extrabold text-[var(--tm-text-primary)]">
              No orders here yet
            </h3>
            <p className="text-[12px] text-[var(--tm-text-secondary)]">
              {filter === "all"
                ? "Launch your first verified Telegram, X, or TikTok campaign in minutes."
                : "No orders match this status filter."}
            </p>
          </div>
          {filter === "all" && (
            <button
              type="button"
              onClick={() => {
                haptic("medium");
                onBrowsePackages?.();
              }}
              className="tm-btn-3d-emerald px-5 py-2.5 text-[13px]"
            >
              Browse Packages
            </button>
          )}
        </div>
      ) : (
        <div className="space-y-3">
          {filtered.map((o) => {
            const st = String(o.status || "awaiting_payment").toLowerCase();
            const meta = STATUS_STYLE[st] || STATUS_STYLE.awaiting_payment;
            const qty = Number(o.max_slots || o.quantity || 0);
            const done = Number(o.completed_count || 0);
            const pct = qty > 0 ? Math.min(100, Math.round((done / qty) * 100)) : 0;
            const paid = Number(o.final_price_usdt || 0);
            const isOrganic = String(o.quality_tier || "organic").toLowerCase() === "organic";
            const retHours = Number(o.retention_hours || 0);

            return (
              <div key={o.id} className="tm-glass-card p-4 space-y-3">
                {/* Top Row */}
                <div className="flex items-start gap-3">
                  <div className="w-11 h-11 rounded-2xl bg-emerald-500/10 border border-emerald-400/20 flex items-center justify-center shrink-0">
                    <Icon3D name={platformIconName(o.platform)} className="w-8 h-8" />
                  </div>
                  <div className="min-w-0 flex-1">
                    <div className="flex items-center justify-between gap-2">
                      <span className="text-[11.5px] font-black text-emerald-400">
                        #{o.order_code}
                      </span>
                      <span
                        className={`rounded-full border px-2.5 py-0.5 text-[10.5px] font-extrabold ${meta.cls}`}
                      >
                        {meta.label}
                      </span>
                    </div>
                    <h3 className="text-[14px] font-extrabold text-[var(--tm-text-primary)] truncate mt-0.5">
                      {o.task_title}
                    </h3>
                    <p className="text-[11px] text-[var(--tm-text-secondary)] truncate">
                      {o.target_url}
                    </p>
                  </div>
                </div>

                {/* Live Progress Bar for Live or Completed */}
                {(st === "live" || st === "completed") && (
                  <div className="space-y-1.5">
                    <div className="flex items-center justify-between text-[11.5px] font-bold">
                      <span className="text-[var(--tm-text-secondary)]">Delivery Progress</span>
                      <span className="text-emerald-400">
                        {done.toLocaleString()} / {qty.toLocaleString()} ({pct}%)
                      </span>
                    </div>
                    <div className="h-2.5 rounded-full bg-black/25 border border-white/10 overflow-hidden">
                      <div
                        className="h-full rounded-full bg-gradient-to-r from-[#26A17B] to-[#34D399] transition-all duration-500"
                        style={{ width: `${pct}%` }}
                      />
                    </div>
                  </div>
                )}

                {/* Meta Badges & Amount */}
                <div className="flex flex-wrap items-center justify-between gap-2 pt-0.5">
                  <div className="flex flex-wrap items-center gap-1.5">
                    <span className="inline-flex items-center gap-1 rounded-full bg-white/5 border border-white/10 px-2 py-0.5 text-[10.5px] font-bold text-[var(--tm-text-secondary)]">
                      <ShieldCheck className="w-3 h-3 text-emerald-400" />
                      {isOrganic ? "Organic Only" : "Standard"}
                    </span>
                    {retHours > 0 && (
                      <span className="inline-flex items-center gap-1 rounded-full bg-white/5 border border-white/10 px-2 py-0.5 text-[10.5px] font-bold text-[var(--tm-text-secondary)]">
                        <Clock className="w-3 h-3 text-amber-400" />
                        {retHours}h Hold
                      </span>
                    )}
                    <span className="inline-flex items-center rounded-full bg-white/5 border border-white/10 px-2 py-0.5 text-[10.5px] font-bold text-[var(--tm-text-secondary)]">
                      {qty.toLocaleString()} qty
                    </span>
                  </div>

                  <div className="text-[14px] font-black text-[var(--tm-text-primary)]">
                    ${paid.toFixed(2)}{" "}
                    <span className="text-[11px] font-bold text-emerald-400">USDT</span>
                  </div>
                </div>

                {st === "rejected" && o.admin_note && (
                  <div className="rounded-xl bg-rose-500/12 border border-rose-400/30 px-3 py-2 text-[11.5px] text-rose-300">
                    <b>Admin Note:</b> {o.admin_note}
                  </div>
                )}

                {st === "awaiting_payment" && (
                  <button
                    type="button"
                    onClick={() => {
                      haptic("medium");
                      onPayOrder?.(o);
                    }}
                    className="tm-btn-3d-gold w-full py-2.5 text-[13px] inline-flex items-center justify-center gap-1.5"
                  >
                    Pay Now (${paid.toFixed(2)})
                    <ArrowRight className="w-4 h-4" />
                  </button>
                )}
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
}
