import { motion } from "framer-motion";
import { TaskMineLogo } from "./TaskMineLogo";

export function SplashScreen({ statusText = "Connecting to Task Mine..." }) {
  return (
    <div className="min-h-screen flex flex-col items-center justify-center px-6 text-center select-none">
      <div className="relative flex items-center justify-center mb-6">
        {/* Ambient pulsing emerald halo */}
        <motion.div
          animate={{ scale: [0.92, 1.18, 0.92], opacity: [0.28, 0.6, 0.28] }}
          transition={{ duration: 2.2, repeat: Infinity, ease: "easeInOut" }}
          className="absolute w-32 h-32 rounded-full bg-emeraldBrand/30 blur-2xl"
        />
        {/* Rotating crystal ring */}
        <motion.div
          animate={{ rotate: 360 }}
          transition={{ duration: 3.4, repeat: Infinity, ease: "linear" }}
          className="absolute w-24 h-24 rounded-full border border-emerald-400/20 border-t-mint/90 border-r-gold/60"
        />
        <motion.div
          animate={{ y: [0, -5, 0] }}
          transition={{ duration: 2, repeat: Infinity, ease: "easeInOut" }}
          className="relative z-10 w-18 h-18 rounded-2xl bg-[#111C21]/90 border border-emerald-400/25 p-3.5 shadow-emerald-glow"
        >
          <TaskMineLogo size={46} />
        </motion.div>
      </div>

      <motion.h1
        initial={{ opacity: 0, y: 8 }}
        animate={{ opacity: 1, y: 0 }}
        className="text-2xl font-extrabold tracking-tight bg-gradient-to-r from-white via-emerald-200 to-mint bg-clip-text text-transparent"
      >
        Task Mine
      </motion.h1>

      <motion.p
        initial={{ opacity: 0 }}
        animate={{ opacity: 1 }}
        transition={{ delay: 0.15 }}
        className="mt-2 text-xs font-medium text-slate-400"
      >
        {statusText}
      </motion.p>

      <div className="mt-5 w-40 h-1 rounded-full bg-white/5 overflow-hidden">
        <motion.div
          animate={{ x: ["-100%", "120%"] }}
          transition={{ duration: 1.3, repeat: Infinity, ease: "easeInOut" }}
          className="w-1/2 h-full rounded-full bg-gradient-to-r from-emeraldBrand via-mint to-gold"
        />
      </div>
    </div>
  );
}
