import type { Config } from "tailwindcss";

// Argus identity: deep black / bright white / sakura pink + glassmorphism + cyberpunk.
const sakura = {
  50: "#FFF0F7",
  100: "#FFE0EF",
  200: "#FFC2DF",
  300: "#FF8FC2",
  400: "#FF4DA3",
  500: "#FA0980",
  600: "#D1066B",
  700: "#A80556",
  800: "#7A043F",
  900: "#4D0228",
  950: "#2A0116",
};

const ink = {
  void: "#000002",
  950: "#050508",
  900: "#0A0A0F",
  850: "#0D0D14",
  800: "#14141B",
  700: "#1E1E28",
  600: "#2A2A36",
  500: "#3D3D4E",
  400: "#55556A",
};

// Semantic warning amber, kept distinct from brand pink and critical red.
const warn = {
  100: "#FFF1CC",
  200: "#FFE3A3",
  300: "#FFD076",
  400: "#FFB020",
  500: "#FF9F1C",
  600: "#E07B00",
  950: "#241500",
};

// Legacy purple family remapped to neutral ink so old classes follow the new theme.
const purpleRemap = {
  50: "#F8F8FC",
  100: "#F1F1F7",
  200: "#E2E2EC",
  300: "#C6C6D4",
  400: "#9A9AAC",
  500: "#55556A",
  600: "#3D3D4E",
  700: "#1E1E28",
  800: "#14141B",
  850: "#0D0D14",
  900: "#0A0A0F",
  950: "#050508",
};

const config: Config = {
  content: [
    "./src/pages/**/*.{js,ts,jsx,tsx,mdx}",
    "./src/components/**/*.{js,ts,jsx,tsx,mdx}",
    "./src/app/**/*.{js,ts,jsx,tsx,mdx}",
  ],
  theme: {
    extend: {
      colors: {
        sakura,
        ink,
        warn,
        white: "#FEFEFE",
        black: "#000002",
        // Legacy aliases: existing amber/gold/purple classes render the new palette.
        amber: sakura,
        gold: sakura,
        purple: purpleRemap,
        yellow: { 500: "#FF6FB5" },
        indigo: { 600: "#FA0980" },
        gray: { 50: "#050508", 300: "#26262E" },
        argus: {
          void: ink.void,
          black: ink[950],
          night: ink[900],
          card: "#101016",
          cardHover: ink[800],
          border: ink[700],
        },
      },
      fontFamily: {
        sans: ["Inter", "ui-sans-serif", "system-ui", "sans-serif"],
        mono: ["JetBrains Mono", "IBM Plex Mono", "ui-monospace", "SFMono-Regular", "Menlo", "monospace"],
      },
      boxShadow: {
        "gold-glow": "0 0 25px -5px rgba(250, 9, 128, 0.45)",
        "gold-sm": "0 0 12px rgba(250, 9, 128, 0.28)",
        "purple-glow": "0 0 30px -5px rgba(250, 9, 128, 0.20)",
        "neon-sm": "0 0 12px rgba(250, 9, 128, 0.28)",
        neon: "0 0 24px -4px rgba(250, 9, 128, 0.5)",
        "neon-lg": "0 0 40px -6px rgba(250, 9, 128, 0.55)",
      },
      animation: {
        "spin-slow": "spin 2s linear infinite",
        "pulse-gold": "pulseGold 2s infinite ease-in-out",
        "pulse-neon": "pulseNeon 2s infinite ease-in-out",
        "rise-in": "riseIn 0.5s ease-out both",
      },
      keyframes: {
        pulseGold: {
          "0%, 100%": { opacity: "1", transform: "scale(1)" },
          "50%": { opacity: "0.85", transform: "scale(1.02)" },
        },
        pulseNeon: {
          "0%, 100%": { opacity: "1", boxShadow: "0 0 8px rgba(250, 9, 128, 0.5)" },
          "50%": { opacity: "0.7", boxShadow: "0 0 16px rgba(250, 9, 128, 0.8)" },
        },
        riseIn: {
          "0%": { opacity: "0", transform: "translateY(12px)" },
          "100%": { opacity: "1", transform: "translateY(0)" },
        },
      },
    },
  },
  plugins: [],
};

export default config;