import { useCallback, useEffect, useState } from "react";
import {
  AlertTriangle,
  ArrowRight,
  CheckCircle2,
  Cpu,
  Globe,
  HardDrive,
  Loader2,
  RefreshCw,
  ShieldAlert,
  ShieldCheck,
  UserCheck,
  XCircle,
} from "lucide-react";
import { Icon3D } from "../components/Icon3D";
import {
  collectHardwareHash,
  getStoredDeviceId,
  saveDeviceId,
} from "../lib/deviceIdentity";
import { getInitData, haptic, initTelegramWebApp } from "../lib/tg";

const LAYERS = [
  { key: "device", label: "Device Vault Token", icon: HardDrive },
  { key: "hardware", label: "Hardware Signature", icon: Cpu },
  { key: "network", label: "Network & VPN Integrity", icon: Globe },
  { key: "referral", label: "Account & Referral Check", icon: UserCheck },
];

export default function VerifyApp() {
  // status: 'scanning' | 'verified' | 'duplicate' | 'error'
  const [status, setStatus] = useState("scanning");
  const [activeStep, setActiveStep] = useState(0);
  const [layerResults, setLayerResults] = useState({
    device: null,
    hardware: null,
    network: null,
    referral: null,
  });
  const [reasonText, setReasonText] = useState("");
  const [errorMsg, setErrorMsg] = useState("");

  const runSecurityCheck = useCallback(async () => {
    setStatus("scanning");
    setActiveStep(0);
    setErrorMsg("");
    setReasonText("");
    setLayerResults({
      device: null,
      hardware: null,
      network: null,
      referral: null,
    });

    initTelegramWebApp();

    const stepTimers = [
      setTimeout(() => setActiveStep(1), 220),
      setTimeout(() => setActiveStep(2), 480),
      setTimeout(() => setActiveStep(3), 760),
    ];

    try {
      const initData = getInitData();
      if (!initData) {
        throw new Error(
          "Please open this security check directly from the Task Mine Telegram bot."
        );
      }

      const [storedDid, hwHash] = await Promise.all([
        getStoredDeviceId(),
        collectHardwareHash(),
      ]);

      const headers = {
        "Content-Type": "application/json",
        Accept: "application/json",
      };
      if (storedDid) headers["X-Device-Id"] = storedDid;
      if (hwHash) headers["X-Hardware-Hash"] = hwHash;

      const startTs = Date.now();
      const res = await fetch("/api/app/verify-device", {
        method: "POST",
        credentials: "include",
        headers,
        body: JSON.stringify({
          initData,
          device_id: storedDid || undefined,
          hardware_hash: hwHash || undefined,
        }),
      });

      const data = await res.json().catch(() => ({}));
      if (!res.ok || !data?.ok) {
        throw new Error(
          data?.detail ||
            data?.message ||
            "Security verification failed. Please reopen from the bot."
        );
      }

      if (data.device_id) {
        await saveDeviceId(data.device_id);
      }

      // Ensure smooth visual progression (~950ms total, always <1.5s)
      const elapsed = Date.now() - startTs;
      if (elapsed < 900) {
        await new Promise((r) => setTimeout(r, 900 - elapsed));
      }

      const layers = data.layers || {
        device: Boolean(data.verified),
        hardware: Boolean(data.verified),
        network: Boolean(data.verified),
        referral: Boolean(data.verified),
      };
      setLayerResults(layers);
      setReasonText(
        data.reason ||
          (data.verified
            ? "Verified Organic Device"
            : "This device is already linked to another Task Mine account. Referral rewards and organic-only tasks are disabled.")
      );

      if (data.verified) {
        haptic("success");
        setStatus("verified");
      } else {
        haptic("warning");
        setStatus("duplicate");
      }
    } catch (err) {
      haptic("error");
      setErrorMsg(err?.message || "Could not reach security server. Please retry.");
      setStatus("error");
    } finally {
      stepTimers.forEach(clearTimeout);
    }
  }, []);

  useEffect(() => {
    runSecurityCheck();
  }, [runSecurityCheck]);

  const enterApp = () => {
    haptic("medium");
    window.location.replace("/app");
  };

  return (
    <div className="min-h-screen tm-ambient-bg text-[var(--tm-text-primary)] flex items-center justify-center p-4">
      <div className="w-full max-w-md tm-glass-card p-6 space-y-5 border-emerald-400/25">
        {/* Shield Hero */}
        <div className="flex flex-col items-center text-center space-y-3">
          <Icon3D
            name="verified-shield"
            float
            glow={status === "duplicate" ? "gold" : "emerald"}
            className="w-20 h-20"
          />

          {status === "scanning" && (
            <>
              <span className="inline-flex items-center gap-1.5 rounded-full bg-emerald-500/15 border border-emerald-400/30 px-3 py-1 text-[11px] font-extrabold text-emerald-400 uppercase tracking-wider">
                <Loader2 className="w-3.5 h-3.5 animate-spin" />
                4-Layer Security Check
              </span>
              <h1 className="text-[19px] font-black tracking-tight text-[var(--tm-text-primary)]">
                Verifying Device Integrity
              </h1>
              <p className="text-[12.5px] text-[var(--tm-text-secondary)]">
                Running multi-layer device, hardware, and network protection...
              </p>
            </>
          )}

          {status === "verified" && (
            <>
              <span className="inline-flex items-center gap-1.5 rounded-full bg-emerald-500/20 border border-emerald-400/45 px-3.5 py-1 text-[11.5px] font-extrabold text-emerald-400">
                <ShieldCheck className="w-4 h-4" />
                Organic Device Verified ✓
              </span>
              <h1 className="text-[20px] font-black tracking-tight text-[var(--tm-text-primary)]">
                All 4 Security Layers Passed
              </h1>
              <p className="text-[12.5px] text-[var(--tm-text-secondary)]">
                Your organic device is verified for full task access and referral rewards.
              </p>
            </>
          )}

          {status === "duplicate" && (
            <>
              <span className="inline-flex items-center gap-1.5 rounded-full bg-amber-500/15 border border-amber-400/45 px-3.5 py-1 text-[11.5px] font-extrabold text-amber-400">
                <ShieldAlert className="w-4 h-4" />
                Duplicate Device Detected
              </span>
              <h1 className="text-[19px] font-black tracking-tight text-[var(--tm-text-primary)]">
                Limited Account Mode
              </h1>
              <p className="text-[12.5px] leading-relaxed text-[var(--tm-text-secondary)]">
                {reasonText ||
                  "This device is already linked to another Task Mine account. Referral rewards and organic-only tasks are disabled."}
              </p>
            </>
          )}

          {status === "error" && (
            <>
              <span className="inline-flex items-center gap-1.5 rounded-full bg-rose-500/15 border border-rose-400/40 px-3.5 py-1 text-[11.5px] font-extrabold text-rose-400">
                <AlertTriangle className="w-4 h-4" />
                Verification Interrupted
              </span>
              <h1 className="text-[19px] font-black tracking-tight text-[var(--tm-text-primary)]">
                Could Not Complete Check
              </h1>
              <p className="text-[12.5px] leading-relaxed text-rose-300">{errorMsg}</p>
            </>
          )}
        </div>

        {/* 4-Layer Checklist */}
        {status !== "error" && (
          <div className="space-y-2">
            {LAYERS.map((layer, idx) => {
              const Icon = layer.icon;
              const resultVal = layerResults[layer.key];
              const isChecking = status === "scanning" && activeStep === idx;
              const isDoneScanning = status === "scanning" && activeStep > idx;

              let rowBorder = "border-white/10 bg-black/15";
              if (resultVal === true) rowBorder = "border-emerald-400/30 bg-emerald-500/10";
              else if (resultVal === false) rowBorder = "border-rose-400/35 bg-rose-500/10";
              else if (isChecking) rowBorder = "border-emerald-400/35 bg-emerald-500/8";

              return (
                <div
                  key={layer.key}
                  className={`rounded-2xl border px-3.5 py-2.5 flex items-center justify-between gap-3 transition-all duration-300 ${rowBorder}`}
                >
                  <div className="flex items-center gap-2.5 min-w-0">
                    <div className="w-8 h-8 rounded-xl bg-white/5 border border-white/10 flex items-center justify-center shrink-0">
                      <Icon className="w-4 h-4 text-emerald-400" />
                    </div>
                    <span className="text-[13px] font-bold text-[var(--tm-text-primary)] truncate">
                      {layer.label}
                    </span>
                  </div>

                  <div className="shrink-0">
                    {resultVal === true ? (
                      <CheckCircle2 className="w-5 h-5 text-emerald-400" />
                    ) : resultVal === false ? (
                      <XCircle className="w-5 h-5 text-rose-400" />
                    ) : isDoneScanning ? (
                      <CheckCircle2 className="w-4 h-4 text-emerald-400/70" />
                    ) : isChecking ? (
                      <Loader2 className="w-4 h-4 text-emerald-400 animate-spin" />
                    ) : (
                      <div className="w-2.5 h-2.5 rounded-full bg-slate-500/50" />
                    )}
                  </div>
                </div>
              );
            })}
          </div>
        )}

        {/* Action CTA */}
        <div className="pt-1">
          {status === "verified" && (
            <button
              type="button"
              onClick={enterApp}
              className="tm-btn-3d-emerald w-full py-3.5 text-[14.5px] inline-flex items-center justify-center gap-2"
            >
              Continue to Task Mine ⛏️
              <ArrowRight className="w-4 h-4" />
            </button>
          )}

          {status === "duplicate" && (
            <button
              type="button"
              onClick={enterApp}
              className="tm-btn-3d-gold w-full py-3.5 text-[14px] inline-flex items-center justify-center gap-2"
            >
              Open Limited Dashboard
              <ArrowRight className="w-4 h-4" />
            </button>
          )}

          {status === "error" && (
            <button
              type="button"
              onClick={runSecurityCheck}
              className="tm-btn-3d-emerald w-full py-3.5 text-[14px] inline-flex items-center justify-center gap-2"
            >
              <RefreshCw className="w-4 h-4" />
              Retry Security Check
            </button>
          )}
        </div>
      </div>
    </div>
  );
}
