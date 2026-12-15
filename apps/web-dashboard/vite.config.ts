import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

const runtime = globalThis as typeof globalThis & {
  process?: { env?: Record<string, string | undefined> };
};
const isDesktopBuild = runtime.process?.env?.VITE_BUILD_TARGET === "desktop";

export default defineConfig({
  // Electron loads index.html from file://, so packaged assets must be relative.
  // GitHub Pages still needs its repository path prefix.
  base: isDesktopBuild ? "./" : "/VOICEBRIDGE/",
  plugins: [react()],
  server: { host: "127.0.0.1", port: 5173 }
});
