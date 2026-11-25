import type { Config } from "tailwindcss";

export default {
  content: ["./index.html", "./src/**/*.{ts,tsx}"],
  theme: {
    extend: {
      colors: {
        pine: "#16382f",
        snow: "#f6fbff",
        moraine: "#495057"
      }
    }
  },
  plugins: []
} satisfies Config;

