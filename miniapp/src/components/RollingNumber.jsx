import { useEffect, useRef, useState } from "react";

export function RollingNumber({
  value = 0,
  decimals = 4,
  prefix = "$",
  suffix = "",
  duration = 650,
  animate = true,
  className = "",
}) {
  const target = Number.isFinite(Number(value)) ? Number(value) : 0;
  const [display, setDisplay] = useState(target);
  const currentRef = useRef(target);

  useEffect(() => {
    if (!animate) {
      currentRef.current = target;
      setDisplay(target);
      return;
    }

    const start = currentRef.current;
    const diff = target - start;
    if (Math.abs(diff) < 1e-8) {
      setDisplay(target);
      return;
    }

    let rafId = null;
    const startTime = performance.now();

    const tick = (now) => {
      const elapsed = now - startTime;
      const t = Math.min(1, elapsed / duration);
      // Cubic ease-out
      const eased = 1 - Math.pow(1 - t, 3);
      const next = start + diff * eased;
      currentRef.current = next;
      setDisplay(next);
      if (t < 1) {
        rafId = requestAnimationFrame(tick);
      } else {
        currentRef.current = target;
        setDisplay(target);
      }
    };

    rafId = requestAnimationFrame(tick);
    return () => {
      if (rafId !== null) cancelAnimationFrame(rafId);
    };
  }, [target, duration, animate]);

  return (
    <span className={`font-mono tabular-nums ${className}`}>
      {prefix}
      {display.toFixed(decimals)}
      {suffix}
    </span>
  );
}
