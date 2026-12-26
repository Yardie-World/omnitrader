const withAlpha = (name) => `rgb(var(${name}) / <alpha-value>)`;

/** @type {import('tailwindcss').Config} */
export default {
  content: ["./index.html", "./src/**/*.{js,ts,jsx,tsx}"],
  darkMode: "class",
  theme: {
    extend: {
      colors: {
        base: withAlpha("--color-base"),
        surface: withAlpha("--color-surface"),
        elevated: withAlpha("--color-elevated"),
        border: withAlpha("--color-border"),
        accent: withAlpha("--color-accent"),
        "accent-dim": withAlpha("--color-accent-dim"),
        danger: withAlpha("--color-danger"),
        warning: withAlpha("--color-warning"),
        info: withAlpha("--color-info"),
        purple: withAlpha("--color-purple"),
        overlay: withAlpha("--color-overlay"),
        gray: {
          50: withAlpha("--gray-50"),
          100: withAlpha("--gray-100"),
          200: withAlpha("--gray-200"),
          300: withAlpha("--gray-300"),
          400: withAlpha("--gray-400"),
          500: withAlpha("--gray-500"),
          600: withAlpha("--gray-600"),
          700: withAlpha("--gray-700"),
          800: withAlpha("--gray-800"),
          900: withAlpha("--gray-900"),
          950: withAlpha("--gray-950"),
        },
      },
      fontFamily: {
        sans: ["Inter", "system-ui", "sans-serif"],
        mono: ["JetBrains Mono", "monospace"],
        display: ["Space Grotesk", "Inter", "system-ui", "sans-serif"],
      },
      boxShadow: {
        glow: "0 0 24px -6px rgb(var(--color-accent) / 0.65)",
        "glow-info": "0 0 24px -6px rgb(var(--color-info) / 0.65)",
        "glow-danger": "0 0 24px -6px rgb(var(--color-danger) / 0.65)",
      },
    },
  },
  plugins: [],
};
