import { defineConfig } from "vite";

export default defineConfig({
  clearScreen: false,
  server: {
    host: "127.0.0.1",
    port: 1420,
    strictPort: true,
    // Cargo writes build artifacts here while Tauri starts Vite.
    // Watching this tree on Windows can raise EBUSY and terminate Vite.
    watch: {
      ignored: ["**/src-tauri/**"]
    }
  },
  envPrefix: ["VITE_", "TAURI_ENV_*"],
  build: {
    // Companion is a Windows WebView2 application; keep standalone and
    // Tauri-invoked builds on the same target (top-level await is used).
    target: "chrome105",
    minify: !process.env.TAURI_ENV_DEBUG ? "esbuild" : false,
    sourcemap: Boolean(process.env.TAURI_ENV_DEBUG)
  }
});
