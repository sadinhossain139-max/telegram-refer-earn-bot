import { useEffect, useMemo, useState } from "react";
import confetti from "canvas-confetti";
import { AnimatePresence, motion } from "framer-motion";
import {
  AlertCircle,
  ArrowUpRight,
  Check,
  CheckCircle2,
  Clock,
  Copy,
  Edit3,
  Loader2,
  Lock,
  Save,
  ShieldCheck,
  Sparkles,
  Wallet,
  X,
  XCircle,
} from "lucide-react";
import { api } from "../lib/api";
import {
  copyToClipboard,
  haptic,
  openExternalLink,
  setupBackButton,
} from "../lib/tg";
import { formatShortDate, formatUsdt } from "../lib/time";
import { RollingNumber } from "../components/RollingNumber";

const BEP20_RE = /^0x[a-fA-F0-9]{40}$/;

function shortWallet(addr) {
  if (!addr || addr.length <= 12) return addr || "";
  return `${addr.slice(0, 6)}...${addr.slice(-4)}`;
}

export function PayoutPage({
  user,
  settings,
  withdrawals = [],
  onWalletUpdated,
  onWithdrawalCreated,
  onToast,
  animationsEnabled = true,
}) {
  const savedWallet = user?.wallet_bep20 || "";
  const [walletInput, setWalletInput] = useState(savedWallet);
  const [editingWallet, setEditingWallet] = useState(!savedWallet);
  const [savingWallet, setSavingWallet] = useState(false);
  const [copiedWallet, setCopiedWallet] = useState(false);

  const [amountInput, setAmountInput] = useState("");
  const [confirmOpen, setConfirmOpen] = useState(false);
  const [submittingWd, setSubmittingWd] = useState(false);

  useEffect(() => {
    if (savedWallet) {
      setWalletInput(savedWallet);
    }
  }, [savedWallet]);

  // Telegram BackButton closes confirmation drawer or wallet edit form
  useEffect(() => {
    if (confirmOpen) {
      return setupBackButton(true, () => setConfirmOpen(false));
    }
    if (editingWallet && savedWallet) {
      return setupBackButton(true, () => {
        setWalletInput(savedWallet);
        setEditingWallet(false);
      });
    }
    return undefined;
  }, [confirmOpen, editingWallet, savedWallet]);

  const balance = Number(user?.balance || 0);
  const minWithdraw = Number(settings?.min_withdraw || 1.0);

  const pendingTotal = useMemo(
    () =>
      withdrawals
        .filter((w) => w.status === "pending")
        .reduce((acc, w) => acc + Number(w.amount || 0), 0),
    [withdrawals]
  );

  const trimmedWallet = walletInput.trim();
  const isWalletValid = BEP20_RE.test(trimmedWallet);
  const showWalletValidation = trimmedWallet.length > 0;

  const numericAmount = Number(amountInput);
  const isAmountValid =
    Number.isFinite(numericAmount) &&
    numericAmount >= minWithdraw &&
    numericAmount <= balance;

  const handleCopyWallet = async () => {
    if (!savedWallet) return;
    const ok = await copyToClipboard(savedWallet);
    if (ok) {
      haptic("success");
      setCopiedWallet(true);
      onToast?.({
        type: "success",
        title: "Wallet Copied",
        message: "BEP-20 address copied to clipboard.",
      });
      setTimeout(() => setCopiedWallet(false), 1800);
    }
  };

  const handleSaveWallet = async (e) => {
    e.preventDefault();
    if (!isWalletValid) {
      haptic("error");
      onToast?.({
        type: "error",
        title: "Invalid BEP-20 Address",
        message: "Address must start with 0x followed by 40 hex characters.",
      });
      return;
    }

    setSavingWallet(true);
    haptic("medium");
    try {
      const res = await api.saveWallet(trimmedWallet);
      if (res?.ok) {
        haptic("success");
        onWalletUpdated?.(res.wallet_bep20);
        setEditingWallet(false);
        onToast?.({
          type: "success",
          title: "BEP-20 Wallet Connected",
          message: `${shortWallet(res.wallet_bep20)} saved for payouts.`,
        });
      }
    } catch (err) {
      haptic("error");
      onToast?.({
        type: "error",
        title: "Could Not Save Wallet",
        message: err?.message || "Please check the address and retry.",
      });
    } finally {
      setSavingWallet(false);
    }
  };

  const handleQuickFill = (pct) => {
    haptic("selection");
    const val = pct === 1 ? balance : Math.floor(balance * pct * 10000) / 10000;
    setAmountInput(val > 0 ? val.toFixed(4) : "");
  };

  const handleOpenConfirm = (e) => {
    e.preventDefault();
    if (!savedWallet) {
      haptic("warning");
      setEditingWallet(true);
      onToast?.({
        type: "warning",
        title: "Set Wallet First",
        message: "Connect your USDT (BEP-20) address before requesting a payout.",
      });
      return;
    }
    if (!Number.isFinite(numericAmount) || numericAmount < minWithdraw) {
      haptic("error");
      onToast?.({
        type: "error",
        title: "Below Minimum",
        message: `Minimum withdrawal is $${formatUsdt(minWithdraw, 2)} USDT.`,
      });
      return;
    }
    if (numericAmount > balance) {
      haptic("error");
      onToast?.({
        type: "error",
        title: "Insufficient Balance",
        message: `Available balance is $${formatUsdt(balance, 4)} USDT.`,
      });
      return;
    }

    haptic("light");
    setConfirmOpen(true);
  };

  const handleConfirmWithdraw = async () => {
    if (submittingWd) return;
    setSubmittingWd(true);
    haptic("medium");

    try {
      const res = await api.createWithdrawal(amountInput);
      if (res?.ok) {
        haptic("success");
        if (animationsEnabled) {
          try {
            confetti({
              particleCount: 55,
              spread: 65,
              origin: { y: 0.7 },
              colors: ["#34D399", "#26A17B", "#F3BA2F"],
              disableForReducedMotion: true,
            });
          } catch (_) {
            // Ignore canvas errors
          }
        }
        setConfirmOpen(false);
        setAmountInput("");
        onWithdrawalCreated?.(res);
        onToast?.({
          type: "success",
          title: `Payout Ticket #${res.withdrawal.id} Submitted!`,
          message: `$${formatUsdt(res.withdrawal.amount, 4)} USDT is pending admin approval.`,
        });
      }
    } catch (err) {
      haptic("error");
      onToast?.({
        type: "error",
        title: "Withdrawal Failed",
        message: err?.message || "Could not submit payout request.",
      });
    } finally {
      setSubmittingWd(false);
    }
  };

  return (
    <div className="space-y-4">
      {/* 1. USDT (BEP-20) Summary Header */}
      <motion.section
        initial={animationsEnabled ? { opacity: 0, y: 8 } : false}
        animate={{ opacity: 1, y: 0 }}
        className="tm-card-glow p-5 relative overflow-hidden"
      >
        <div className="pointer-events-none absolute -top-10 -right-10 w-32 h-32 rounded-full bg-gold/10 blur-2xl" />

        <div className="flex items-center justify-between gap-2 mb-1">
          <span className="text-xs font-semibold uppercase tracking-wider text-emerald-200/75">
            Available Balance
          </span>
          <span className="inline-flex items-center gap-1 px-2.5 py-0.5 rounded-full bg-gold/15 border border-gold/30 text-[10px] font-bold text-gold">
            <Sparkles className="w-3 h-3" />
            <span>BEP-20 • 0 Fee</span>
          </span>
        </div>

        <div className="flex items-baseline gap-2">
          <RollingNumber
            value={balance}
            decimals={4}
            prefix="$"
            animate={animationsEnabled}
            className="text-3xl font-extrabold text-white"
          />
          <span className="text-sm font-bold text-mint">USDT</span>
        </div>

        <div className="mt-4 grid grid-cols-2 gap-2.5">
          <div className="p-2.5 rounded-xl bg-[#0B1215]/75 border border-white/10">
            <div className="flex items-center gap-1.5 text-[10px] font-semibold text-slate-400">
              <Lock className="w-3 h-3 text-gold" />
              <span>Locked / Pending</span>
            </div>
            <p className="mt-1 font-mono text-xs font-bold text-gold">
              ${formatUsdt(pendingTotal, 4)} USDT
            </p>
          </div>

          <div className="p-2.5 rounded-xl bg-[#0B1215]/75 border border-white/10">
            <div className="flex items-center gap-1.5 text-[10px] font-semibold text-slate-400">
              <Wallet className="w-3 h-3 text-mint" />
              <span>Min Withdrawal</span>
            </div>
            <p className="mt-1 font-mono text-xs font-bold text-emerald-200">
              ${formatUsdt(minWithdraw, 2)} USDT
            </p>
          </div>
        </div>
      </motion.section>

      {/* 2. BEP-20 Wallet Address Card */}
      <section className="tm-card p-4">
        <div className="flex items-center justify-between mb-3">
          <div className="flex items-center gap-2">
            <ShieldCheck className="w-4 h-4 text-mint" />
            <h2 className="text-sm font-bold text-white">
              BEP-20 Wallet Address
            </h2>
          </div>
          {savedWallet && !editingWallet && (
            <button
              type="button"
              onClick={() => {
                haptic("light");
                setEditingWallet(true);
              }}
              className="inline-flex items-center gap-1 text-xs font-semibold text-mint hover:text-emerald-300"
            >
              <Edit3 className="w-3.5 h-3.5" />
              <span>Edit</span>
            </button>
          )}
        </div>

        {!editingWallet && savedWallet ? (
          <div className="p-3 rounded-xl bg-[#0B1215]/85 border border-emerald-400/20 flex items-center justify-between gap-2">
            <div className="min-w-0">
              <p className="text-[10px] font-semibold text-slate-400 uppercase tracking-wider">
                Connected BSC Address
              </p>
              <code className="text-sm font-mono font-bold text-emerald-200">
                {shortWallet(savedWallet)}
              </code>
            </div>

            <button
              type="button"
              onClick={handleCopyWallet}
              className="px-3 py-1.5 rounded-xl bg-emeraldBrand/15 border border-emerald-400/25 text-xs font-bold text-mint flex items-center gap-1.5 active:scale-95 transition-transform shrink-0"
            >
              {copiedWallet ? (
                <>
                  <Check className="w-3.5 h-3.5" />
                  <span>Copied</span>
                </>
              ) : (
                <>
                  <Copy className="w-3.5 h-3.5" />
                  <span>Copy</span>
                </>
              )}
            </button>
          </div>
        ) : (
          <form onSubmit={handleSaveWallet} className="space-y-2.5">
            <div className="relative">
              <input
                type="text"
                value={walletInput}
                onChange={(e) => setWalletInput(e.target.value)}
                placeholder="0x71C7656EC7ab88b098defB751B7401B5f6d8976F"
                className={`w-full pl-3.5 pr-10 py-3 rounded-xl bg-[#0B1215] border focus:outline-none text-xs font-mono text-white placeholder:text-slate-500 transition-colors ${
                  !showWalletValidation
                    ? "border-emerald-400/25 focus:border-mint"
                    : isWalletValid
                    ? "border-mint/70"
                    : "border-red-500/70"
                }`}
              />
              {showWalletValidation && (
                <div className="absolute right-3 top-1/2 -translate-y-1/2">
                  {isWalletValid ? (
                    <CheckCircle2 className="w-4 h-4 text-mint" />
                  ) : (
                    <AlertCircle className="w-4 h-4 text-red-400" />
                  )}
                </div>
              )}
            </div>

            {showWalletValidation && !isWalletValid && (
              <p className="text-[11px] text-red-400 flex items-center gap-1">
                <span>
                  Must start with <code>0x</code> followed by 40 hex characters (0-9, a-f).
                </span>
              </p>
            )}

            <div className="flex gap-2">
              {savedWallet && (
                <button
                  type="button"
                  onClick={() => {
                    haptic("light");
                    setWalletInput(savedWallet);
                    setEditingWallet(false);
                  }}
                  className="px-4 py-2.5 rounded-xl bg-white/5 border border-white/10 text-xs font-bold text-slate-300"
                >
                  Cancel
                </button>
              )}
              <button
                type="submit"
                disabled={savingWallet || !isWalletValid}
                className="flex-1 tm-btn-emerald py-2.5 px-4 text-xs flex items-center justify-center gap-1.5 disabled:opacity-50"
              >
                {savingWallet ? (
                  <Loader2 className="w-3.5 h-3.5 animate-spin" />
                ) : (
                  <Save className="w-3.5 h-3.5" />
                )}
                <span>
                  {savedWallet ? "Update Address" : "Connect / Set BEP-20 Address"}
                </span>
              </button>
            </div>
          </form>
        )}
      </section>

      {/* 3. Withdraw Request Form */}
      <section className="tm-card p-4">
        <div className="flex items-center justify-between gap-2 mb-3">
          <h2 className="text-sm font-bold text-white">Request Payout</h2>
          <span className="text-[10px] font-semibold text-gold bg-gold/10 border border-gold/25 px-2 py-0.5 rounded-md">
            BNB Smart Chain • BEP-20 • 0 Fee
          </span>
        </div>

        <form onSubmit={handleOpenConfirm} className="space-y-3">
          <div className="relative">
            <input
              type="number"
              inputMode="decimal"
              step="0.0001"
              min={minWithdraw}
              value={amountInput}
              onChange={(e) => setAmountInput(e.target.value)}
              placeholder={`Enter amount (min $${formatUsdt(minWithdraw, 2)})`}
              className="w-full pl-3.5 pr-16 py-3 rounded-xl bg-[#0B1215] border border-emerald-400/25 focus:border-mint focus:outline-none text-sm font-mono font-bold text-white placeholder:text-slate-500"
            />
            <span className="absolute right-3.5 top-1/2 -translate-y-1/2 text-xs font-bold text-mint">
              USDT
            </span>
          </div>

          {/* Quick-Fill Chips */}
          <div className="grid grid-cols-4 gap-2">
            {[
              { label: "25%", pct: 0.25 },
              { label: "50%", pct: 0.5 },
              { label: "75%", pct: 0.75 },
              { label: "MAX", pct: 1 },
            ].map((chip) => (
              <button
                key={chip.label}
                type="button"
                onClick={() => handleQuickFill(chip.pct)}
                className={`py-1.5 rounded-lg text-xs font-bold border transition-all active:scale-95 ${
                  chip.label === "MAX"
                    ? "bg-gold/15 border-gold/35 text-gold"
                    : "bg-[#0B1215]/85 border-emerald-400/20 text-slate-200 hover:border-mint/40"
                }`}
              >
                {chip.label}
              </button>
            ))}
          </div>

          <button
            type="submit"
            disabled={!isAmountValid || !savedWallet}
            className="w-full tm-btn-emerald py-3.5 px-4 text-sm flex items-center justify-center gap-2 disabled:opacity-50"
          >
            <Wallet className="w-4 h-4" />
            <span>Request Payout</span>
          </button>
        </form>
      </section>

      {/* 4. Withdrawal History List */}
      <section className="tm-card p-4">
        <div className="flex items-center justify-between mb-3">
          <h2 className="text-sm font-bold text-white">Withdrawal History</h2>
          <span className="text-[11px] font-mono text-slate-400">
            {withdrawals.length} total
          </span>
        </div>

        {withdrawals.length === 0 ? (
          <div className="p-5 rounded-xl bg-[#0B1215]/70 border border-white/5 text-center">
            <Wallet className="w-6 h-6 text-slate-500 mx-auto mb-1.5" />
            <p className="text-xs text-slate-400">
              Your BEP-20 payout tickets will appear here in real time.
            </p>
          </div>
        ) : (
          <div className="space-y-2.5">
            {withdrawals.map((w) => {
              const isApproved = w.status === "approved";
              const isRejected = w.status === "rejected";
              return (
                <div
                  key={w.id}
                  className="p-3.5 rounded-2xl bg-[#0B1215]/85 border border-white/10 space-y-2.5"
                >
                  <div className="flex items-start justify-between gap-2">
                    <div className="min-w-0">
                      <p className="font-mono text-sm font-extrabold text-white">
                        ${formatUsdt(w.amount, 4)}{" "}
                        <span className="text-[11px] text-mint">USDT</span>
                      </p>
                      <p className="text-[11px] text-slate-400 mt-0.5 font-mono">
                        {shortWallet(w.wallet_bep20)} ·{" "}
                        <span className="font-sans">
                          {formatShortDate(w.created_at)}
                        </span>
                      </p>
                    </div>

                    {isApproved ? (
                      <span className="inline-flex items-center gap-1 px-2.5 py-1 rounded-full bg-emeraldBrand/20 border border-mint/35 text-[10px] font-bold text-mint shrink-0">
                        <CheckCircle2 className="w-3 h-3" />
                        <span>Approved / Paid</span>
                      </span>
                    ) : isRejected ? (
                      <span className="inline-flex items-center gap-1 px-2.5 py-1 rounded-full bg-red-500/15 border border-red-500/35 text-[10px] font-bold text-red-300 shrink-0">
                        <XCircle className="w-3 h-3" />
                        <span>Rejected / Refunded</span>
                      </span>
                    ) : (
                      <span className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full bg-gold/15 border border-gold/35 text-[10px] font-bold text-gold shrink-0">
                        <span className="w-1.5 h-1.5 rounded-full bg-gold animate-pulse" />
                        <span>Pending</span>
                      </span>
                    )}
                  </div>

                  {w.tx_hash && (
                    <button
                      type="button"
                      onClick={() => {
                        haptic("light");
                        openExternalLink(`https://bscscan.com/tx/${w.tx_hash}`);
                      }}
                      className="w-full py-2 px-3 rounded-xl bg-emeraldBrand/15 border border-emerald-400/25 hover:border-mint/50 text-xs font-bold text-mint flex items-center justify-center gap-1.5 active:scale-[0.98] transition-all"
                    >
                      <span>View on BscScan</span>
                      <ArrowUpRight className="w-3.5 h-3.5" />
                    </button>
                  )}
                </div>
              );
            })}
          </div>
        )}
      </section>

      {/* Bottom-Sheet Confirmation Drawer */}
      <AnimatePresence>
        {confirmOpen && (
          <motion.div
            initial={{ opacity: 0 }}
            animate={{ opacity: 1 }}
            exit={{ opacity: 0 }}
            onClick={() => !submittingWd && setConfirmOpen(false)}
            className="fixed inset-0 z-50 bg-black/70 backdrop-blur-sm flex items-end justify-center p-3 pb-safe"
          >
            <motion.div
              initial={{ y: "100%" }}
              animate={{ y: 0 }}
              exit={{ y: "100%" }}
              transition={{ type: "spring", stiffness: 360, damping: 34 }}
              onClick={(e) => e.stopPropagation()}
              className="w-full max-w-md bg-[#111C21] border border-emerald-400/25 rounded-3xl p-5 shadow-2xl"
            >
              <div className="flex items-center justify-between mb-4">
                <h3 className="text-base font-extrabold text-white">
                  Confirm Payout Request
                </h3>
                <button
                  type="button"
                  disabled={submittingWd}
                  onClick={() => setConfirmOpen(false)}
                  className="p-1.5 rounded-xl bg-white/5 text-slate-400 hover:text-white"
                >
                  <X className="w-4 h-4" />
                </button>
              </div>

              <div className="space-y-2.5 p-3.5 rounded-2xl bg-[#0B1215]/90 border border-emerald-400/15 text-xs">
                <div className="flex items-center justify-between">
                  <span className="text-slate-400">Payout Amount</span>
                  <span className="font-mono text-sm font-extrabold text-mint">
                    ${formatUsdt(numericAmount, 4)} USDT
                  </span>
                </div>
                <div className="flex items-center justify-between">
                  <span className="text-slate-400">Network</span>
                  <span className="font-bold text-gold">
                    BNB Smart Chain (BEP-20)
                  </span>
                </div>
                <div className="flex items-center justify-between">
                  <span className="text-slate-400">Platform Fee</span>
                  <span className="font-mono font-bold text-emerald-300">
                    $0.0000 (0 Fee)
                  </span>
                </div>
                <div className="pt-2 border-t border-white/10">
                  <p className="text-slate-400 mb-1">Destination Wallet</p>
                  <code className="block font-mono text-[11px] text-emerald-200 break-all bg-[#111C21] p-2 rounded-lg border border-white/5">
                    {savedWallet}
                  </code>
                </div>
              </div>

              <p className="mt-3 text-[11px] text-slate-400 text-center">
                Double-check your BEP-20 address. Blockchain transfers cannot be
                reversed once sent.
              </p>

              <div className="mt-4 grid grid-cols-2 gap-2.5">
                <button
                  type="button"
                  disabled={submittingWd}
                  onClick={() => setConfirmOpen(false)}
                  className="py-3 px-4 rounded-xl bg-white/5 border border-white/10 text-xs font-bold text-slate-300"
                >
                  Cancel
                </button>
                <button
                  type="button"
                  disabled={submittingWd}
                  onClick={handleConfirmWithdraw}
                  className="tm-btn-emerald py-3 px-4 text-xs flex items-center justify-center gap-1.5 disabled:opacity-60"
                >
                  {submittingWd ? (
                    <>
                      <Loader2 className="w-4 h-4 animate-spin" />
                      <span>Sending...</span>
                    </>
                  ) : (
                    <>
                      <CheckCircle2 className="w-4 h-4" />
                      <span>Confirm Payout</span>
                    </>
                  )}
                </button>
              </div>
            </motion.div>
          </motion.div>
        )}
      </AnimatePresence>
    </div>
  );
}
