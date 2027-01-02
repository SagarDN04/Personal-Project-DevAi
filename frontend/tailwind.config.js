/** @type {import('tailwindcss').Config} */
export default {
  content: [
    "./index.html",
    "./src/**/*.{js,ts,jsx,tsx}",
  ],
  darkMode: "class",
  theme: {
    extend: {
      colors: {
        bg: {
          DEFAULT: "var(--color-bg)",
          secondary: "var(--color-bg-secondary)",
        },
        surface: {
          DEFAULT: "var(--color-surface)",
          elevated: "var(--color-surface-elevated)",
        },
        input: {
          DEFAULT: "var(--color-input)",
          border: "var(--color-input-border)",
        },
        dropdown: {
          DEFAULT: "var(--color-dropdown)",
        },
        hover: {
          DEFAULT: "var(--color-hover)",
        },
        text: {
          primary: "var(--color-text-primary)",
          secondary: "var(--color-text-secondary)",
          muted: "var(--color-text-muted)",
          placeholder: "var(--color-placeholder)",
        },
        border: {
          DEFAULT: "var(--color-border)",
        },
        accent: {
          DEFAULT: "var(--color-accent)",
          hover: "var(--color-accent-hover)",
          subtle: "var(--color-accent-subtle)",
        },
        status: {
          success: "var(--color-success)",
          warning: "var(--color-warning)",
          error: "var(--color-error)",
          info: "var(--color-info)",
        },
        palette: {
          sage: "var(--color-sage)",
          clay: "var(--color-clay)",
          sand: "var(--color-sand)",
          slate: "var(--color-slate)",
          rose: "var(--color-rose)",
        },
      },
      borderRadius: {
        card: "12px",
        input: "9px",
        button: "9px",
      },
      fontFamily: {
        sans: ["Inter", "-apple-system", "BlinkMacSystemFont", "Segoe UI", "Roboto", "sans-serif"],
        mono: ["'JetBrains Mono'", "monospace"],
        heading: ["'Plus Jakarta Sans'", "Inter", "sans-serif"],
      },
      boxShadow: {
        subtle: "0 1px 3px 0 var(--shadow-color, rgba(0, 0, 0, 0.05)), 0 1px 2px 0 var(--shadow-color, rgba(0, 0, 0, 0.03))",
        elevated: "0 4px 6px -1px var(--shadow-color, rgba(0, 0, 0, 0.08)), 0 2px 4px -1px var(--shadow-color, rgba(0, 0, 0, 0.04))",
        overlay: "0 10px 15px -3px var(--shadow-color, rgba(0, 0, 0, 0.12)), 0 4px 6px -2px var(--shadow-color, rgba(0, 0, 0, 0.06))",
      },
      transitionDuration: {
        theme: "180ms",
      },
    },
  },
  plugins: [],
}
