export function TikTokLogo({ className = "w-5 h-5" }) {
  return (
    <svg
      viewBox="0 0 48 48"
      fill="none"
      xmlns="http://www.w3.org/2000/svg"
      className={className}
      aria-hidden="true"
    >
      {/* Authentic black rounded badge */}
      <rect width="48" height="48" rx="12" fill="#010101" />
      {/* Cyan (#25F4EE) offset layer */}
      <path
        d="M27.6 10.5h4.1c.4 3.2 2.4 5.7 5.5 6.4v4.1c-2.2-.1-4.2-.8-5.9-2v9.6c0 5.4-4.4 9.7-9.8 9.7-5.4 0-9.7-4.3-9.7-9.7 0-5.4 4.3-9.7 9.7-9.7.6 0 1.2.1 1.7.2v4.3c-.5-.2-1.1-.3-1.7-.3-3 0-5.4 2.4-5.4 5.5 0 3 2.4 5.5 5.4 5.5 3.1 0 5.6-2.4 5.6-5.5V10.5z"
        fill="#25F4EE"
        transform="translate(-1.3 -1.1)"
      />
      {/* Crimson Pink (#FE2C55) offset layer */}
      <path
        d="M27.6 10.5h4.1c.4 3.2 2.4 5.7 5.5 6.4v4.1c-2.2-.1-4.2-.8-5.9-2v9.6c0 5.4-4.4 9.7-9.8 9.7-5.4 0-9.7-4.3-9.7-9.7 0-5.4 4.3-9.7 9.7-9.7.6 0 1.2.1 1.7.2v4.3c-.5-.2-1.1-.3-1.7-.3-3 0-5.4 2.4-5.4 5.5 0 3 2.4 5.5 5.4 5.5 3.1 0 5.6-2.4 5.6-5.5V10.5z"
        fill="#FE2C55"
        transform="translate(1.3 1.1)"
      />
      {/* Crisp White (#FFFFFF) foreground musical note */}
      <path
        d="M27.6 10.5h4.1c.4 3.2 2.4 5.7 5.5 6.4v4.1c-2.2-.1-4.2-.8-5.9-2v9.6c0 5.4-4.4 9.7-9.8 9.7-5.4 0-9.7-4.3-9.7-9.7 0-5.4 4.3-9.7 9.7-9.7.6 0 1.2.1 1.7.2v4.3c-.5-.2-1.1-.3-1.7-.3-3 0-5.4 2.4-5.4 5.5 0 3 2.4 5.5 5.4 5.5 3.1 0 5.6-2.4 5.6-5.5V10.5z"
        fill="#FFFFFF"
      />
    </svg>
  );
}

export function TelegramLogo({ className = "w-4 h-4" }) {
  return (
    <svg
      viewBox="0 0 24 24"
      fill="none"
      xmlns="http://www.w3.org/2000/svg"
      className={className}
      aria-hidden="true"
    >
      <circle cx="12" cy="12" r="11" fill="#26A5E4" />
      <path
        d="M17.2 7.5L15.1 17.3c-.15.68-.56.85-1.14.53l-3.15-2.32-1.52 1.46c-.17.17-.31.31-.64.31l.23-3.22 5.86-5.29c.26-.23-.06-.35-.39-.13l-7.24 4.56-3.12-.97c-.68-.21-.69-.68.14-1.01l12.2-4.7c.56-.21 1.06.13.87.98z"
        fill="#FFFFFF"
      />
    </svg>
  );
}
