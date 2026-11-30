export function TaskMineLogo({ size = 32, className = "" }) {
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 48 48"
      fill="none"
      xmlns="http://www.w3.org/2000/svg"
      className={className}
    >
      <defs>
        <linearGradient id="tmCrystalTop" x1="24" y1="4" x2="24" y2="24" gradientUnits="userSpaceOnUse">
          <stop offset="0%" stopColor="#6EE7B7" />
          <stop offset="100%" stopColor="#26A17B" />
        </linearGradient>
        <linearGradient id="tmCrystalLeft" x1="8" y1="16" x2="24" y2="44" gradientUnits="userSpaceOnUse">
          <stop offset="0%" stopColor="#34D399" />
          <stop offset="100%" stopColor="#0F5C47" />
        </linearGradient>
        <linearGradient id="tmCrystalRight" x1="40" y1="16" x2="24" y2="44" gradientUnits="userSpaceOnUse">
          <stop offset="0%" stopColor="#26A17B" />
          <stop offset="100%" stopColor="#083B2E" />
        </linearGradient>
      </defs>
      {/* Outer faceted emerald crystal */}
      <polygon
        points="24,3 41,16 34,37 24,45 14,37 7,16"
        fill="url(#tmCrystalLeft)"
        stroke="#34D399"
        strokeOpacity="0.55"
        strokeWidth="1.4"
      />
      <polygon points="24,3 41,16 24,22 7,16" fill="url(#tmCrystalTop)" />
      <polygon points="24,22 41,16 34,37 24,45" fill="url(#tmCrystalRight)" />
      {/* Inner facet highlight */}
      <polygon
        points="24,10 33,17 24,36 15,17"
        fill="#A7F3D0"
        fillOpacity="0.18"
      />
      {/* Gold spark accent */}
      <circle cx="24" cy="18" r="2.6" fill="#F3BA2F" />
    </svg>
  );
}
