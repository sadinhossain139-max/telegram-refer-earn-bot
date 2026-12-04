import { useCallback, useEffect, useMemo, useState } from "react";
import { AlertTriangle, BookOpen, Moon, Package, Plus, ReceiptText, RefreshCw, Sun } from "lucide-react";
import { Icon3D } from "../components/Icon3D";
import { useTheme } from "../context/ThemeContext";
import {
  authenticateOrderClient,
  getMyOrders,
  getOrderBootstrap,
} from "../lib/orderApi";
import { haptic, initTelegramWebApp } from "../lib/tg";
import DepositWalletModal from "./DepositWalletModal";
import MyOrdersView from "./MyOrdersView";
import OrderConfigurator from "./OrderConfigurator";
import OrderPaymentView from "./OrderPaymentView";
import PackageCatalog from "./PackageCatalog";
import RatesGuideView from "./RatesGuideView";

export default function OrderApp() {
  const { resolvedTheme, toggleQuickTheme } = useTheme();

  const [booting, setBooting] = useState(true);
  const [bootError, setBootError] = useState("");
  const [bootstrap, setBootstrap] = useState(null);
  const [orders, setOrders] = useState([]);
  const [ordersLoading, setOrdersLoading] = useState(false);

  // Navigation: tab = 'packages' | 'orders' | 'rates'
  const [activeTab, setActiveTab] = useState("packages");
  const [selectedPkg, setSelectedPkg] = useState(null);
  const [activePayment, setActivePayment] = useState(null); // { order, invoice }
  const [toast, setToast] = useState(null);
  const [walletModalOpen, setWalletModalOpen] = useState(false);
  const [walletPrefillAmount, setWalletPrefillAmount] = useState("");

  const showToast = useCallback((message, tone = "success") => {
    setToast({ message, tone, id: Date.now() });
    setTimeout(() => {
      setToast((cur) => (cur && cur.message === message ? null : cur));
    }, 2600);
  }, []);

  const handleBalanceUpdated = useCallback((newBalance) => {
    setBootstrap((prev) => {
      if (!prev?.client) return prev;
      return {
        ...prev,
        client: {
          ...prev.client,
          deposit_balance: Number(newBalance || 0),
        },
      };
    });
  }, []);

  const handleOpenTopUp = useCallback((prefill = "") => {
    haptic("light");
    setWalletPrefillAmount(prefill ? String(prefill) : "");
    setWalletModalOpen(true);
  }, []);

  const refreshOrders = useCallback(async () => {
    setOrdersLoading(true);
    try {
      const res = await getMyOrders();
      if (Array.isArray(res?.orders)) {
        setOrders(res.orders);
      }
    } catch (_) {
      // Ignore transient refresh errors
    } finally {
      setOrdersLoading(false);
    }
  }, []);

  const boot = useCallback(async () => {
    setBooting(true);
    setBootError("");
    initTelegramWebApp();
    try {
      await authenticateOrderClient();
      const [bootRes, ordersRes] = await Promise.all([
        getOrderBootstrap(),
        getMyOrders().catch(() => ({ orders: [] })),
      ]);
      setBootstrap(bootRes);
      setOrders(Array.isArray(ordersRes?.orders) ? ordersRes.orders : []);
    } catch (err) {
      setBootError(
        err?.message ||
          "Could not connect to Task Mine Order Marketplace. Please reopen from @TaskMineOrderBot."
      );
    } finally {
      setBooting(false);
    }
  }, []);

  useEffect(() => {
    boot();
  }, [boot]);

  const badgeCount = useMemo(() => {
    if (orders.length > 0) {
      return orders.filter((o) => o.status === "awaiting_payment" || o.status === "live").length;
    }
    const s = bootstrap?.orders_summary;
    return Number(s?.awaiting_payment || 0) + Number(s?.live || 0);
  }, [orders, bootstrap]);

  const depositBalance = Number(bootstrap?.client?.deposit_balance || 0);

  const handleOrderCreated = (order, invoice) => {
    setSelectedPkg(null);
    setActivePayment({ order, invoice });
    refreshOrders();
  };

  const handlePayExistingOrder = (order) => {
    setActivePayment({
      order,
      invoice: {
        order_id: order.id,
        order_code: order.order_code,
        final_price_usdt: order.final_price_usdt,
        bep20_address: bootstrap?.payment_info?.bep20_address || "",
        binance_uid: bootstrap?.payment_info?.binance_uid || "",
        payment_note: bootstrap?.payment_info?.note || "",
      },
    });
  };

  const showDock = !selectedPkg && !activePayment && !booting && !bootError;

  return (
    <div className="min-h-screen tm-ambient-bg text-[var(--tm-text-primary)]">
      {/* Subtle Floating Toast */}
      {toast && (
        <div className="fixed top-16 left-1/2 -translate-x-1/2 z-50 px-4 py-2 rounded-full tm-glass-card border-emerald-400/40 text-[12.5px] font-bold text-emerald-300 shadow-lg">
          {toast.message}
        </div>
      )}

      {/* Top Header Bar */}
      <header className="sticky top-0 z-30 backdrop-blur-xl bg-[var(--bg-obsidian)]/80 border-b border-emerald-400/15">
        <div className="max-w-lg mx-auto px-3.5 py-2.5 flex items-center justify-between gap-2">
          <div className="flex items-center gap-2.5 min-w-0">
            <Icon3D name="crystal-hero" glow="emerald" className="w-8 h-8 shrink-0" />
            <div className="min-w-0">
              <div className="text-[14.5px] font-black tracking-tight leading-tight text-[var(--tm-text-primary)] truncate">
                Task Mine Ads
              </div>
              <div className="text-[9.5px] font-extrabold tracking-[0.14em] uppercase text-emerald-400">
                CLIENT ORDER PORTAL
              </div>
            </div>
          </div>

          <div className="flex items-center gap-2 shrink-0">
            {/* Interactive Deposit Balance Pill */}
            <button
              type="button"
              onClick={() => handleOpenTopUp("")}
              className="inline-flex items-center gap-1.5 rounded-full tm-glass-card px-2.5 py-1 border border-amber-400/40 bg-amber-400/10 hover:bg-amber-400/15 active:scale-95 transition-all"
              title="Top up Deposit Balance via xRocket"
            >
              <Icon3D name="crypto-wallet" glow="none" className="w-4 h-4" />
              <span className="text-[12px] font-extrabold text-[var(--tm-text-primary)]">
                ${depositBalance.toFixed(2)}
              </span>
              <span className="w-4 h-4 rounded-full bg-amber-400/25 border border-amber-400/50 flex items-center justify-center text-amber-300">
                <Plus className="w-2.5 h-2.5 stroke-[3]" />
              </span>
            </button>

            {/* Theme Toggle */}
            <button
              type="button"
              onClick={() => {
                haptic("light");
                toggleQuickTheme();
              }}
              className="w-9 h-9 rounded-full tm-glass-card flex items-center justify-center text-[var(--tm-text-primary)] active:scale-95"
              aria-label="Toggle theme"
            >
              {resolvedTheme === "dark" ? (
                <Sun className="w-4 h-4 text-amber-400" />
              ) : (
                <Moon className="w-4 h-4 text-emerald-600" />
              )}
            </button>
          </div>
        </div>
      </header>

      {/* Main Content */}
      <main className={`max-w-lg mx-auto px-3.5 pt-4 ${showDock ? "pb-28" : "pb-8"}`}>
        {booting ? (
          <div className="space-y-4">
            <div className="tm-glass-card h-32 tm-skeleton" />
            <div className="tm-glass-card h-12 tm-skeleton" />
            <div className="tm-glass-card h-36 tm-skeleton" />
            <div className="tm-glass-card h-36 tm-skeleton" />
          </div>
        ) : bootError ? (
          <div className="tm-glass-card p-6 text-center space-y-4 mt-6">
            <div className="w-14 h-14 rounded-2xl bg-rose-500/15 border border-rose-400/30 flex items-center justify-center mx-auto">
              <AlertTriangle className="w-7 h-7 text-rose-400" />
            </div>
            <div className="space-y-1.5">
              <h2 className="text-[16px] font-extrabold text-[var(--tm-text-primary)]">
                Unable to Open Order Portal
              </h2>
              <p className="text-[12.5px] leading-relaxed text-[var(--tm-text-secondary)]">
                {bootError}
              </p>
            </div>
            <button
              type="button"
              onClick={boot}
              className="tm-btn-3d-emerald px-5 py-2.5 text-[13px] inline-flex items-center gap-1.5"
            >
              <RefreshCw className="w-4 h-4" />
              Try Again
            </button>
          </div>
        ) : activePayment ? (
          <OrderPaymentView
            order={activePayment.order}
            invoice={activePayment.invoice}
            paymentInfo={bootstrap?.payment_info}
            depositBalance={depositBalance}
            depositConfig={bootstrap?.deposit_config}
            onBalanceUpdated={handleBalanceUpdated}
            onOpenTopUp={handleOpenTopUp}
            onBack={() => setActivePayment(null)}
            onPaymentSubmitted={() => refreshOrders()}
            onGoToMyOrders={() => {
              setActivePayment(null);
              setActiveTab("orders");
              refreshOrders();
            }}
            onToast={showToast}
          />
        ) : selectedPkg ? (
          <OrderConfigurator
            pkg={selectedPkg}
            pricingRules={bootstrap?.pricing_rules || {}}
            mainBotUsername={bootstrap?.main_bot_username || ""}
            onBack={() => setSelectedPkg(null)}
            onOrderCreated={handleOrderCreated}
            onToast={showToast}
          />
        ) : activeTab === "packages" ? (
          <PackageCatalog
            packages={bootstrap?.packages || []}
            portalEnabled={bootstrap?.portal_enabled !== false}
            onSelectPackage={(pkg) => setSelectedPkg(pkg)}
          />
        ) : activeTab === "orders" ? (
          <MyOrdersView
            orders={orders}
            loading={ordersLoading}
            onRefresh={refreshOrders}
            onPayOrder={handlePayExistingOrder}
            onBrowsePackages={() => setActiveTab("packages")}
          />
        ) : (
          <RatesGuideView
            packages={bootstrap?.packages || []}
            pricingRules={bootstrap?.pricing_rules || {}}
            mainBotUsername={bootstrap?.main_bot_username || ""}
            onToast={showToast}
          />
        )}
      </main>

      {/* Deposit Wallet Top-Up Modal */}
      <DepositWalletModal
        open={walletModalOpen}
        onClose={() => setWalletModalOpen(false)}
        depositBalance={depositBalance}
        depositConfig={bootstrap?.deposit_config}
        initialAmount={walletPrefillAmount}
        onBalanceUpdated={handleBalanceUpdated}
        onToast={showToast}
      />

      {/* Bottom Floating Glass Dock (3 Tabs) */}
      {showDock && (
        <nav className="fixed bottom-3 left-0 right-0 z-30 px-3.5 pointer-events-none">
          <div className="max-w-lg mx-auto tm-segmented-bar p-1.5 grid grid-cols-3 gap-1 pointer-events-auto">
            {[
              { id: "packages", label: "Packages", icon: Package },
              { id: "orders", label: "My Orders", icon: ReceiptText, badge: badgeCount },
              { id: "rates", label: "Rates & Guide", icon: BookOpen },
            ].map((tab) => {
              const Icon = tab.icon;
              const active = activeTab === tab.id;
              return (
                <button
                  key={tab.id}
                  type="button"
                  onClick={() => {
                    haptic("selection");
                    setActiveTab(tab.id);
                    if (tab.id === "orders") refreshOrders();
                  }}
                  className={`relative py-2 px-2 rounded-xl flex flex-col items-center justify-center gap-0.5 transition-all ${
                    active
                      ? "tm-segmented-active text-[#05110E]"
                      : "text-[var(--tm-text-secondary)] hover:text-[var(--tm-text-primary)]"
                  }`}
                >
                  <div className="relative">
                    <Icon className="w-4 h-4" />
                    {tab.badge > 0 && (
                      <span className="absolute -top-1.5 -right-2.5 min-w-[16px] h-4 px-1 rounded-full bg-amber-400 text-[#161004] text-[9.5px] font-black flex items-center justify-center shadow-[0_0_10px_rgba(243,186,47,0.75)]">
                        {tab.badge}
                      </span>
                    )}
                  </div>
                  <span className="text-[11px] font-extrabold leading-tight">{tab.label}</span>
                </button>
              );
            })}
          </div>
        </nav>
      )}
    </div>
  );
}
