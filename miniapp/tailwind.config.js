/** @type {import('tailwindcss').Config} */
export default {
  content: ["./index.html", "./src/**/*.{js,jsx,ts,tsx}"],
  theme: {
    extend: {
      colors: {
        obsidian: "#0B1215",
        surface: "#111C21",
        emeraldBrand: "#26A17B",
        mint: "#34D399",
        gold: "#F3BA2F",
        danger: "#EF4444",
      },
      fontFamily: {
        sans: [
          "Plus Jakarta Sans",
          "Inter",
          "-apple-system",
          "BlinkMacSystemFont",
          "Segoe UI",
          "Roboto",
          "sans-serif",
        ],
        mono: [
          "JetBrains Mono",
          "ui-monospace",
          "SFMono-Regular",
          "Menlo",
          "monospace",
        ],
      },
      boxShadow: {
        "emerald-glow": "0 0 24px -4px rgba(38, 161, 123, 0.45)",
        "mint-glow": "0 0 20px -4px rgba(52, 211, 153, 0.4)",
        "gold-glow": "0 0 20px -4px rgba(243, 186, 47, 0.35)",
      },
    },
  },
  plugins: [],
};
