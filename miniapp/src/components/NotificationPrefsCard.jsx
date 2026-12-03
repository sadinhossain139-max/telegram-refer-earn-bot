import { useState } from "react";
import { motion } from "framer-motion";
import { Coins, Flame, Zap } from "lucide-react";

import { api } from "../lib/api";
import { haptic } from "../lib/tg";
import { Icon3D } from "./Icon3D";

export function NotificationPrefsCard({
  notificationPrefs = { commission: true, tasks: true, streak: true },
  onChange,
  onToast,
  reminderTime = "19:30",
}) {
  const [savingKey, setSavingKey] = useState(null);

  const rows = [
    {
      key: "commission",
      label: "Commission Alerts",
      desc: "Instant notification when friends earn you commission",
      icon: Coins,
      accent: "text-gold",
    },
    {
      key: "tasks",
      label: "New Task Alerts",
      desc: "Get notified when high-reward tasks go live",
      icon: Zap,
      accent: "text-mint",
    },
    {
      key: "streak",
      label: `Daily Streak Reminder (${reminderTime})`,
      desc: "Evening reminder before your streak resets",
      icon: Flame,
      accent: "text-emerald-300",
    },
  ];

  const handleToggle = async (key) => {
    if (savingKey === key) return;
    const prevPrefs = {
      commission: Boolean(notificationPrefs?.commission ?? true),
      tasks: Boolean(notificationPrefs?.tasks ?? true),
      streak: Boolean(notificationPrefs?.streak ?? true),
    };
    const nextVal = !prevPrefs[key];
    const nextPrefs = { ...prevPrefs, [key]: nextVal };

    haptic("light");
    onChange?.(nextPrefs);
    setSavingKey(key);

    try {
      const res = await api.updateNotificationPrefs({ [key]: nextVal });
      if (res?.notification_prefs) {
        onChange?.(res.notification_prefs);
      }
    } catch (err) {
      // Revert optimistic update on failure
      onChange?.(prevPrefs);
      haptic("error");
      onToast?.({
        type: "error",
        title: "Could Not Save Preference",
        message: err?.message || "Please try again in a moment.",
      });
    } finally {
      setSavingKey(null);
    }
  };

  return (
    <section className="tm-glass-card p-4 space-y-3">
      <div className="flex items-center gap-3">
        <Icon3D
          name="bell-notify"
          alt="Bot Notifications"
          glow="emerald"
          className="w-10 h-10 shrink-0"
        />
        <div className="min-w-0">
          <h3 className="text-sm font-extrabold text-white tracking-tight">
            Bot Notifications
          </h3>
          <p className="text-[11px] text-slate-400">
            Control private alerts sent to your Telegram chat
          </p>
        </div>
      </div>

      <div className="space-y-2">
        {rows.map((row) => {
          const Icon = row.icon;
          const enabled = Boolean(notificationPrefs?.[row.key] ?? true);
          return (
            <div
              key={row.key}
              className="flex items-center justify-between gap-3 p-3 rounded-xl bg-[#0B1215]/80 border border-white/5"
            >
              <div className="flex items-center gap-2.5 min-w-0">
                <Icon className={`w-4 h-4 ${row.accent} shrink-0`} />
                <div className="min-w-0">
                  <p className="text-xs font-bold text-slate-100">
                    {row.label}
                  </p>
                  <p className="text-[10px] text-slate-400 leading-snug">
                    {row.desc}
                  </p>
                </div>
              </div>

              <button
                type="button"
                role="switch"
                aria-checked={enabled}
                disabled={savingKey === row.key}
                onClick={() => handleToggle(row.key)}
                className={`relative w-12 h-6 rounded-full transition-colors shrink-0 p-0.5 ${
                  enabled ? "bg-emeraldBrand" : "bg-slate-700"
                }`}
              >
                <motion.span
                  layout
                  transition={{ type: "spring", stiffness: 500, damping: 32 }}
                  className={`block w-5 h-5 rounded-full bg-white shadow ${
                    enabled ? "ml-auto" : "mr-auto"
                  }`}
                />
              </button>
            </div>
          );
        })}
      </div>
    </section>
  );
}
