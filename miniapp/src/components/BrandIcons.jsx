import { useId } from "react";

/**
 * Official TikTok badge with cyan (#25F4EE) & pink (#FE2C55) layered musical note.
 */
export function TikTokLogo({ className = "w-5 h-5" }) {
  return (
    <svg
      viewBox="0 0 48 48"
      fill="none"
      xmlns="http://www.w3.org/2000/svg"
      className={className}
      aria-hidden="true"
    >
      <rect width="48" height="48" rx="12" fill="#010101" />
      <path
        d="M27.6 10.5h4.1c.4 3.2 2.4 5.7 5.5 6.4v4.1c-2.2-.1-4.2-.8-5.9-2v9.6c0 5.4-4.4 9.7-9.8 9.7-5.4 0-9.7-4.3-9.7-9.7 0-5.4 4.3-9.7 9.7-9.7.6 0 1.2.1 1.7.2v4.3c-.5-.2-1.1-.3-1.7-.3-3 0-5.4 2.4-5.4 5.5 0 3 2.4 5.5 5.4 5.5 3.1 0 5.6-2.4 5.6-5.5V10.5z"
        fill="#25F4EE"
        transform="translate(-1.3 -1.1)"
      />
      <path
        d="M27.6 10.5h4.1c.4 3.2 2.4 5.7 5.5 6.4v4.1c-2.2-.1-4.2-.8-5.9-2v9.6c0 5.4-4.4 9.7-9.8 9.7-5.4 0-9.7-4.3-9.7-9.7 0-5.4 4.3-9.7 9.7-9.7.6 0 1.2.1 1.7.2v4.3c-.5-.2-1.1-.3-1.7-.3-3 0-5.4 2.4-5.4 5.5 0 3 2.4 5.5 5.4 5.5 3.1 0 5.6-2.4 5.6-5.5V10.5z"
        fill="#FE2C55"
        transform="translate(1.3 1.1)"
      />
      <path
        d="M27.6 10.5h4.1c.4 3.2 2.4 5.7 5.5 6.4v4.1c-2.2-.1-4.2-.8-5.9-2v9.6c0 5.4-4.4 9.7-9.8 9.7-5.4 0-9.7-4.3-9.7-9.7 0-5.4 4.3-9.7 9.7-9.7.6 0 1.2.1 1.7.2v4.3c-.5-.2-1.1-.3-1.7-.3-3 0-5.4 2.4-5.4 5.5 0 3 2.4 5.5 5.4 5.5 3.1 0 5.6-2.4 5.6-5.5V10.5z"
        fill="#FFFFFF"
      />
    </svg>
  );
}

/**
 * Official Telegram circular badge with sky-blue gradient (#2AABEE -> #229ED9)
 * and centered white paper-plane emblem.
 */
export function TelegramLogo({ className = "w-6 h-6" }) {
  const gradId = useId();
  return (
    <svg
      viewBox="0 0 240 240"
      fill="none"
      xmlns="http://www.w3.org/2000/svg"
      className={className}
      aria-hidden="true"
    >
      <defs>
        <linearGradient
          id={gradId}
          x1="120"
          y1="0"
          x2="120"
          y2="240"
          gradientUnits="userSpaceOnUse"
        >
          <stop offset="0%" stopColor="#2AABEE" />
          <stop offset="100%" stopColor="#229ED9" />
        </linearGradient>
      </defs>
      <circle cx="120" cy="120" r="120" fill={`url(#${gradId})`} />
      <path
        d="M54.3 118.8c35-15.2 58.3-25.3 70-30.2 33.3-13.9 40.3-16.3 44.8-16.4 1 0 3.2.2 4.6 1.4 1.2 1 1.5 2.3 1.7 3.3.2 1 .4 3.1.2 4.8-1.8 19-9.6 65.1-13.6 86.4-1.7 9-5 12-8.2 12.3-7 .6-12.3-4.6-19-9-10.6-6.9-16.5-11.2-26.8-18-11.9-7.8-4.2-12.1 2.6-19.1 1.8-1.8 32.5-29.8 33.1-32.3.1-.3.1-1.5-.6-2.1-.7-.6-1.7-.4-2.5-.2-1.1.2-17.9 11.4-50.6 33.5-4.8 3.3-9.1 4.9-13 4.8-4.3-.1-12.5-2.4-18.7-4.4-7.5-2.4-13.5-3.7-13-7.9.3-2.2 3.3-4.4 9-6.6Z"
        fill="#FFFFFF"
      />
    </svg>
  );
}

/**
 * Official Binance diamond mark in #F3BA2F gold.
 */
export function BinanceLogo({ className = "w-6 h-6" }) {
  return (
    <svg
      viewBox="0 0 126.61 126.61"
      fill="none"
      xmlns="http://www.w3.org/2000/svg"
      className={className}
      aria-hidden="true"
    >
      <g fill="#F3BA2F">
        <polygon points="38.73 53.2 63.31 28.62 87.9 53.21 102.2 38.91 63.31 0 24.43 38.89 38.73 53.2" />
        <rect
          x="4.19"
          y="53.19"
          width="20.22"
          height="20.22"
          transform="translate(-40.58 28.61) rotate(-45)"
        />
        <polygon points="38.73 73.41 63.31 97.99 87.9 73.4 102.21 87.69 102.2 87.7 63.31 126.61 24.43 87.73 24.41 87.7 38.73 73.41" />
        <rect
          x="102.2"
          y="53.2"
          width="20.22"
          height="20.22"
          transform="translate(-11.88 97.92) rotate(-45)"
        />
        <polygon points="77.83 63.3 77.83 63.3 63.31 48.78 52.57 59.51 51.34 60.75 48.79 63.29 48.77 63.31 48.79 63.33 63.31 77.84 77.83 63.32 77.84 63.31 77.83 63.3" />
      </g>
    </svg>
  );
}

/**
 * Official Tether / USDT BEP-20 emerald badge (#26A17B).
 */
export function Bep20Logo({ className = "w-6 h-6" }) {
  return (
    <svg
      viewBox="0 0 240 240"
      fill="none"
      xmlns="http://www.w3.org/2000/svg"
      className={className}
      aria-hidden="true"
    >
      <circle cx="120" cy="120" r="120" fill="#26A17B" />
      <path
        d="M134.1 128.4v-.1c-.8.1-5 .3-14.2.3-7.4 0-12.7-.2-14.5-.3v.1c-28.5-1.3-49.8-6.2-49.8-12.1 0-5.9 21.3-10.8 49.8-12.1v19.3c1.9.1 7.3.5 14.7.5 8.8 0 13.3-.4 14-.5v-19.3c28.4 1.3 49.7 6.2 49.7 12.1 0 5.9-21.3 10.8-49.7 12.1Zm0-26.2V84.9h39.7V58.4H66.2v26.5h39.2v17.3c-32.1 1.5-56.2 7.8-56.2 15.4 0 7.6 24.1 13.9 56.2 15.4v55.2h28.7V133c32-1.5 56-7.8 56-15.4 0-7.6-24-13.9-56-15.4Z"
        fill="#FFFFFF"
      />
    </svg>
  );
}
