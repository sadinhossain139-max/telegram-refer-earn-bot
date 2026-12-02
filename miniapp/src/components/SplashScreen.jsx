import { motion } from "framer-motion";
import { Icon3D } from "./Icon3D";

export function SplashScreen({ statusText = "Verifying Telegram session..." }) {
  return (
    <div className="tm-ambient-bg min-h-screen flex flex-col items-center justify-center px-6 text-center select-none">
      <div className="relative flex items-center justify-center mb-7">
        {/* Ambient pulsing emerald + gold halo */}
        <motion.div
          animate={{ scale: [0.92, 1.18, 0.92], opacity: [0.3, 0.65, 0.3] }}
          transition={{ duration: 2.4, repeat: Infinity, ease: "easeInOut" }}
          className="pointer-events-none absolute w-40 h-40 rounded-full bg-gradient-to-tr from-emeraldBrand/35 via-mint/25 to-gold/25 blur-2xl"
        />
        {/* Outer rotating emerald orbital ring */}
        <motion.div
          animate={{ rotate: 360 }}
          transition={{ duration: 4.5, repeat: Infinity, ease: "linear" }}
          className="pointer-events-none absolute w-32 h-32 rounded-full border-2 border-emerald-400/15 border-t-mint border-r-gold/80 shadow-[0_0_24px_rgba(52,211,153,0.28)]"
        />
        {/* Inner counter-rotating gold orbital ring */}
        <motion.div
          animate={{ rotate: -360 }}
          transition={{ duration: 6.2, repeat: Infinity, ease: "linear" }}
          className="pointer-events-none absolute w-24 h-24 rounded-full border border-gold/20 border-b-gold/80 border-l-emeraldBrand/60"
        />
        {/* Floating 3D Crystal-Pickaxe Hero (no dark square box) */}
        <Icon3D
          name="crystal-hero"
          alt="Task Mine"
          float
          glow="emerald"
          className="relative z-10 w-24 h-24"
        />
      </div>

      <motion.h1
        initial={{ opacity: 0, y: 8 }}
        animate={{ opacity: 1, y: 0 }}
        className="text-2xl font-extrabold tracking-tight text-white"
      >
        Task Mine
      </motion.h1>

      <motion.p
        initial={{ opacity: 0 }}
        animate={{ opacity: 1 }}
        transition={{ delay: 0.12 }}
        className="mt-2 text-xs font-medium text-slate-400"
      >
        {statusText}
      </motion.p>

      <div className="mt-5 w-44 h-1.5 rounded-full bg-white/10 overflow-hidden p-[1px]">
        <motion.div
          animate={{ x: ["-100%", "140%"] }}
          transition={{ duration: 1.35, repeat: Infinity, ease: "easeInOut" }}
          className="w-1/2 h-full rounded-full bg-gradient-to-r from-emeraldBrand via-mint to-gold shadow-[0_0_12px_rgba(52,211,153,0.65)]"
        />
      </div>
    </div>
  );
}
