import { useCallback, useEffect, useState } from "react";
import confetti from "canvas-confetti";
import {
  AlertCircle,
  ArrowDownLeft,
  ArrowUpRight,
  CheckCircle2,
  ExternalLink,
  Loader2,
  RefreshCw,
  Sparkles,
  X,
  Zap,
} from "lucide-react";
import { Icon3D } from "../components/Icon3D";
import {
  checkDepositInvoice,
  createDepositInvoice,
  getDepositHistory,
} from "../lib/orderApi";
import { haptic, openTelegramLink } from "../lib/tg";

const TX_META = {
  deposit_xrocket: { label: "xRocket Top-Up", tone: "text-emerald-400", sign: "+" },
  deposit_bonus: { label: "Deposit Bonus", tone: "text-amber-400", sign: "+" },
  order_payment: { label: "Order Payment", tone: "text-rose-400", sign: "" },
  order_refund: { label: "Order Refund", tone: "text-emerald-400", sign: "+" },
  admin_credit: { label: "Admin Credit", tone: "text-emerald-400", sign: "+" },
  admin_debit: { label: "Admin Debit", tone: "text-rose-400", sign: "" },
};

function formatDateTime(iso) {
  if (!iso) return "";
  try {
    const d = new Date(iso);
    return d.toLocaleString(undefined, {
      month: "short",
      day: "numeric",
      hour: "2-digit",
      minute: "2-digit",
    });
  } catch {
    return "";
  }
}

export default function DepositWalletModal({
  open,
  onClose,
  depositBalance,
  depositConfig,
  initialAmount = "",
  onBalanceUpdated,
  onToast,
}) {
  const enabled = depositConfig?.enabled !== false;
  const minUsdt = Number(depositConfig?.min_usdt ?? 2);
  const maxUsdt = Number(depositConfig?.max_usdt ?? 500);
  const bonusPct = Number(depositConfig?.bonus_pct ?? 0);
  const presets = Array.isArray(depositConfig?.presets) && depositConfig.presets.length > 0
    ? depositConfig.presets
    : [5, 10, 25, 50, 100];

  const [amountInput, setAmountInput] = useState("");
  const [creating, setCreating] = useState(false);
  const [activeInvoice, setActiveInvoice] = useState(null);
  const [checking, setChecking] = useState(false);
  const [statusMsg, setStatusMsg] = useState("");
  const [errorMsg, setErrorMsg] = useState("");

  const [historyLoading, setHistoryLoading] = useState(false);
  const [transactions, setTransactions] = useState([]);
  const [liveBalance, setLiveBalance] = useState(Number(depositBalance || 0));

  useEffect(() => {
    setLiveBalance(Number(depositBalance || 0));
  }, [depositBalance]);

  const loadHistory = useCallback(async () => {
    setHistoryLoading(true);
    try {
      const res = await getDepositHistory();
      if (typeof res?.deposit_balance === "number") {
        setLiveBalance(res.deposit_balance);
        onBalanceUpdated?.(res.deposit_balance);
      }
      if (Array.isArray(res?.transactions)) {
        setTransactions(res.transactions);
      }
      // Restore most recent active unpaid invoice if none currently displayed
      if (!activeInvoice && Array.isArray(res?.invoices)) {
        const pending = res.invoices.find((inv) => inv.status === "active" && inv.pay_url);
        if (pending) {
          setActiveInvoice(pending);
        }
      }
    } catch (_) {
      // Ignore transient errors
    } finally {
      setHistoryLoading(false);
    }
  }, [activeInvoice, onBalanceUpdated]);

  useEffect(() => {
    if (!open) return;
    setErrorMsg("");
    setStatusMsg("");
    if (initialAmount && Number(initialAmount) > 0) {
      const clamped = Math.max(minUsdt, Number(initialAmount));
      setAmountInput(clamped.toFixed(2));
    } else if (!amountInput) {
      setAmountInput(String(presets[1] ?? presets[0] ?? 10));
    }
    loadHistory();
  }, [open, initialAmount]); // eslint-disable-line react-hooks/exhaustive-deps

  if (!open) return null;

  const parsedAmount = Number(amountInput);
  const bonusPreview =
    bonusPct > 0 && Number.isFinite(parsedAmount) && parsedAmount > 0
      ? (parsedAmount * bonusPct) / 100
      : 0;

  const handleCreateInvoice = async () => {
    setErrorMsg("");
    setStatusMsg("");
    if (!Number.isFinite(parsedAmount) || parsedAmount < minUsdt) {
      setErrorMsg(`Minimum top-up is $${minUsdt.toFixed(2)} USDT.`);
      haptic("warning");
      return;
    }
    if (parsedAmount > maxUsdt) {
      setErrorMsg(`Maximum top-up is $${maxUsdt.toFixed(2)} USDT.`);
      haptic("warning");
      return;
    }

    setCreating(true);
    haptic("medium");
    try {
      const res = await createDepositInvoice(parsedAmount);
      if (res?.invoice) {
        setActiveInvoice(res.invoice);
        haptic("success");
        onToast?.("xRocket invoice ready!", "success");
      }
    } catch (err) {
      haptic("error");
      setErrorMsg(err?.message || "Could not create xRocket invoice.");
    } finally {
      setCreating(false);
    }
  };

  const handleOpenPayLink = () => {
    if (!activeInvoice?.pay_url) return;
    haptic("medium");
    openTelegramLink(activeInvoice.pay_url);
  };

  const handleCheckStatus = async () => {
    if (!activeInvoice?.id) return;
    setErrorMsg("");
    setStatusMsg("");
    setChecking(true);
    haptic("light");
    try {
      const res = await checkDepositInvoice(activeInvoice.id);
      if (res?.status === "paid" || res?.credited) {
        haptic("success");
        try {
          confetti({
            particleCount: 70,
            spread: 65,
            origin: { y: 0.6 },
          });
        } catch (_) {
          // Ignore confetti errors
        }
        const newBal = Number(res.new_balance ?? liveBalance);
        setLiveBalance(newBal);
        onBalanceUpdated?.(newBal);
        setActiveInvoice(null);
        setStatusMsg(
          `Credited +$${Number(res.amount_usdt || 0).toFixed(2)} USDT${
            res.bonus_usdt > 0 ? ` (+$${Number(res.bonus_usdt).toFixed(2)} bonus)` : ""
          }!`
        );
        onToast?.("Deposit credited instantly!", "success");
        loadHistory();
      } else if (res?.status === "expired") {
        haptic("warning");
        setActiveInvoice(null);
        setErrorMsg(res.message || "Invoice expired. Please create a new top-up.");
      } else {
        haptic("light");
        setStatusMsg(
          res?.message || "Not confirmed yet. Complete payment in @xRocket and check again."
        );
      }
    } catch (err) {
      haptic("error");
      setErrorMsg(err?.message || "Could not check invoice status.");
    } finally {
      setChecking(false);
    }
  };

  return (
    <div
      className="fixed inset-0 z-50 flex items-end sm:items-center justify-center bg-black/65 backdrop-blur-sm p-2 sm:p-4"
      onClick={onClose}
    >
      <div
        className="w-full max-w-lg max-h-[90vh] overflow-y-auto tm-glass-card border border-amber-400/30 rounded-3xl p-4 sm:p-5 space-y-4 shadow-2xl"
        onClick={(e) => e.stopPropagation()}
      >
        {/* Header */}
        <div className="flex items-center justify-between gap-2">
          <div className="flex items-center gap-2.5">
            <Icon3D name="crypto-wallet" glow="gold" className="w-9 h-9 shrink-0" />
            <div>
              <h2 className="text-[16px] font-black text-[var(--tm-text-primary)] leading-tight">
                Deposit Balance Wallet
              </h2>
              <p className="text-[11px] font-semibold text-[var(--tm-text-secondary)]">
                Instant xRocket Top-Up • 1-Tap Order Checkout
              </p>
            </div>
          </div>
          <button
            type="button"
            onClick={() => {
              haptic("light");
              onClose();
            }}
            className="w-8 h-8 rounded-full bg-white/10 hover:bg-white/15 flex items-center justify-center text-[var(--tm-text-primary)] active:scale-95"
            aria-label="Close wallet"
          >
            <X className="w-4 h-4" />
          </button>
        </div>

        {/* Hero Balance Card */}
        <div className="tm-hero-gradient p-4 rounded-2xl">
          <div className="relative z-10 flex items-center justify-between gap-3">
            <div className="space-y-1">
              <div className="text-[11px] font-bold uppercase tracking-wider text-[var(--tm-text-secondary)]">
                Available Balance
              </div>
              <div className="flex items-baseline gap-1.5">
                <span className="text-[28px] font-black tracking-tight text-[var(--tm-text-primary)]">
                  ${liveBalance.toFixed(2)}
                </span>
                <span className="text-[13px] font-extrabold text-emerald-400">USDT</span>
              </div>
              {bonusPct > 0 && (
                <div className="inline-flex items-center gap-1 rounded-full bg-amber-400/20 border border-amber-400/40 px-2.5 py-0.5 text-[10.5px] font-extrabold text-amber-300">
                  <Sparkles className="w-3 h-3" />
                  +{bonusPct}% Bonus on xRocket Top-Ups
                </div>
              )}
            </div>
            <Icon3D name="usdt-coin" float glow="gold" className="w-14 h-14 shrink-0" />
          </div>
        </div>

        {/* Success / Info Banner */}
        {statusMsg && (
          <div className="rounded-xl bg-emerald-500/15 border border-emerald-400/35 px-3 py-2.5 text-[12px] font-bold text-emerald-300 flex items-start gap-2">
            <CheckCircle2 className="w-4 h-4 shrink-0 mt-0.5 text-emerald-400" />
            <span>{statusMsg}</span>
          </div>
        )}

        {/* Error Banner */}
        {errorMsg && (
          <div className="rounded-xl bg-rose-500/15 border border-rose-400/35 px-3 py-2.5 text-[12px] font-semibold text-rose-300 flex items-start gap-2">
            <AlertCircle className="w-4 h-4 shrink-0 mt-0.5 text-rose-400" />
            <span>{errorMsg}</span>
          </div>
        )}

        {/* Active Invoice Flow OR Top-Up Form */}
        {activeInvoice ? (
          <div className="rounded-2xl bg-black/20 border border-emerald-400/35 p-4 space-y-3">
            <div className="flex items-center justify-between gap-2">
              <span className="inline-flex items-center gap-1.5 rounded-full bg-emerald-500/20 border border-emerald-400/40 px-2.5 py-0.5 text-[11px] font-extrabold text-emerald-300">
                <Zap className="w-3 h-3" />
                xRocket Invoice Active
              </span>
              <button
                type="button"
                onClick={() => {
                  haptic("light");
                  setActiveInvoice(null);
                  setStatusMsg("");
                }}
                className="text-[11px] font-bold text-[var(--tm-text-secondary)] hover:text-[var(--tm-text-primary)] underline"
              >
                New Amount
              </button>
            </div>

            <div className="flex items-baseline justify-between">
              <div>
                <div className="text-[11px] text-[var(--tm-text-secondary)]">Amount to Pay</div>
                <div className="text-[22px] font-black text-[var(--tm-text-primary)]">
                  ${Number(activeInvoice.amount_usdt || 0).toFixed(2)}{" "}
                  <span className="text-[12px] text-emerald-400 font-extrabold">
                    {activeInvoice.asset || "USDT"}
                  </span>
                </div>
              </div>
              {Number(activeInvoice.bonus_usdt || 0) > 0 && (
                <div className="text-right">
                  <div className="text-[10.5px] text-amber-300 font-bold">Bonus Included</div>
                  <div className="text-[13px] font-black text-amber-400">
                    +${Number(activeInvoice.bonus_usdt).toFixed(2)} USDT
                  </div>
                </div>
              )}
            </div>

            <button
              type="button"
              onClick={handleOpenPayLink}
              className="tm-btn-3d-emerald w-full py-3 text-[13.5px] inline-flex items-center justify-center gap-2"
            >
              <ExternalLink className="w-4 h-4" />
              Open @xRocket to Pay ↗
            </button>

            <button
              type="button"
              disabled={checking}
              onClick={handleCheckStatus}
              className="w-full py-2.5 rounded-xl bg-white/10 hover:bg-white/15 border border-white/15 text-[12.5px] font-extrabold text-[var(--tm-text-primary)] inline-flex items-center justify-center gap-2 active:scale-[0.98] disabled:opacity-50"
            >
              {checking ? (
                <>
                  <Loader2 className="w-4 h-4 animate-spin" />
                  Checking Payment...
                </>
              ) : (
                <>
                  <CheckCircle2 className="w-4 h-4 text-emerald-400" />
                  I Paid — Check Status ✓
                </>
              )}
            </button>

            <p className="text-[11px] text-center text-[var(--tm-text-secondary)]">
              Balance credits automatically within seconds of payment via @xRocket webhook.
            </p>
          </div>
        ) : !enabled ? (
          <div className="rounded-2xl bg-amber-500/10 border border-amber-400/30 p-3.5 text-[12px] text-amber-300 font-semibold text-center">
            Instant xRocket deposits are temporarily paused by Admin. You can still pay orders with
            BEP-20 or Binance Pay UID.
          </div>
        ) : (
          <div className="space-y-3">
            <div className="flex items-center justify-between">
              <span className="text-[12.5px] font-extrabold text-[var(--tm-text-primary)]">
                Quick Top-Up Amount (USDT)
              </span>
              <span className="text-[11px] text-[var(--tm-text-secondary)]">
                Min ${minUsdt.toFixed(0)} • Max ${maxUsdt.toFixed(0)}
              </span>
            </div>

            {/* Preset Chips */}
            <div className="grid grid-cols-5 gap-1.5">
              {presets.slice(0, 5).map((val) => {
                const active = Number(amountInput) === Number(val);
                return (
                  <button
                    key={val}
                    type="button"
                    onClick={() => {
                      haptic("selection");
                      setAmountInput(String(val));
                      setErrorMsg("");
                    }}
                    className={`py-2 rounded-xl text-[12px] font-extrabold border transition-all active:scale-95 ${
                      active
                        ? "bg-amber-400/20 border-amber-400 text-amber-300 shadow-sm"
                        : "bg-black/15 border-white/15 text-[var(--tm-text-secondary)] hover:border-white/30"
                    }`}
                  >
                    ${val}
                  </button>
                );
              })}
            </div>

            {/* Custom Input */}
            <div className="relative">
              <span className="absolute left-3.5 top-1/2 -translate-y-1/2 text-[14px] font-black text-amber-400">
                $
              </span>
              <input
                type="number"
                inputMode="decimal"
                step="0.5"
                min={minUsdt}
                max={maxUsdt}
                value={amountInput}
                onChange={(e) => {
                  setAmountInput(e.target.value);
                  setErrorMsg("");
                }}
                placeholder="Enter custom USDT amount"
                className="w-full rounded-xl bg-black/20 border border-white/15 pl-8 pr-16 py-2.5 text-[14px] font-extrabold text-[var(--tm-text-primary)] placeholder:text-[var(--tm-text-secondary)]/60 focus:outline-none focus:border-amber-400"
              />
              <span className="absolute right-3.5 top-1/2 -translate-y-1/2 text-[11px] font-extrabold text-emerald-400">
                USDT
              </span>
            </div>

            {bonusPreview > 0 && (
              <div className="text-[11.5px] font-bold text-amber-300 flex items-center justify-between px-1">
                <span>You receive (incl. +{bonusPct}% bonus):</span>
                <span>${(parsedAmount + bonusPreview).toFixed(2)} USDT</span>
              </div>
            )}

            <button
              type="button"
              disabled={creating}
              onClick={handleCreateInvoice}
              className="tm-btn-3d-gold w-full py-3.5 text-[14px] inline-flex items-center justify-center gap-2 disabled:opacity-50"
            >
              {creating ? (
                <>
                  <Loader2 className="w-4 h-4 animate-spin" />
                  Creating xRocket Invoice...
                </>
              ) : (
                <>
                  <Zap className="w-4 h-4" />
                  Top Up via xRocket ⚡
                </>
              )}
            </button>
          </div>
        )}

        {/* Recent Wallet Activity */}
        <div className="space-y-2 pt-1 border-t border-white/10">
          <div className="flex items-center justify-between">
            <h3 className="text-[12.5px] font-extrabold text-[var(--tm-text-primary)]">
              Recent Wallet Activity
            </h3>
            <button
              type="button"
              onClick={() => {
                haptic("light");
                loadHistory();
              }}
              className="text-[11px] font-bold text-emerald-400 inline-flex items-center gap-1"
            >
              <RefreshCw className={`w-3 h-3 ${historyLoading ? "animate-spin" : ""}`} />
              Refresh
            </button>
          </div>

          {transactions.length === 0 ? (
            <div className="rounded-xl bg-black/15 border border-white/10 p-3 text-center text-[11.5px] text-[var(--tm-text-secondary)]">
              No wallet transactions yet. Top up via @xRocket for instant 1-tap order checkout!
            </div>
          ) : (
            <div className="space-y-1.5 max-h-48 overflow-y-auto pr-0.5">
              {transactions.map((tx) => {
                const meta = TX_META[tx.tx_type] || {
                  label: tx.tx_type,
                  tone: "text-[var(--tm-text-primary)]",
                  sign: "",
                };
                const amt = Number(tx.amount_usdt || 0);
                const isCredit = amt >= 0;
                return (
                  <div
                    key={tx.id}
                    className="rounded-xl bg-black/15 border border-white/10 px-3 py-2 flex items-center justify-between gap-2"
                  >
                    <div className="flex items-center gap-2 min-w-0">
                      <div
                        className={`w-7 h-7 rounded-lg flex items-center justify-center shrink-0 ${
                          isCredit ? "bg-emerald-500/15 text-emerald-400" : "bg-rose-500/15 text-rose-400"
                        }`}
                      >
                        {isCredit ? (
                          <ArrowDownLeft className="w-3.5 h-3.5" />
                        ) : (
                          <ArrowUpRight className="w-3.5 h-3.5" />
                        )}
                      </div>
                      <div className="min-w-0">
                        <div className="text-[12px] font-bold text-[var(--tm-text-primary)] truncate">
                          {meta.label}
                        </div>
                        <div className="text-[10.5px] text-[var(--tm-text-secondary)] truncate">
                          {tx.note || formatDateTime(tx.created_at)}
                        </div>
                      </div>
                    </div>
                    <div className="text-right shrink-0">
                      <div className={`text-[12.5px] font-black ${meta.tone}`}>
                        {isCredit ? "+" : "-"}${Math.abs(amt).toFixed(2)}
                      </div>
                      <div className="text-[10px] text-[var(--tm-text-secondary)]">
                        Bal ${Number(tx.balance_after || 0).toFixed(2)}
                      </div>
                    </div>
                  </div>
                );
              })}
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
