import { defineConfig, loadEnv } from "vite";
import react from "@vitejs/plugin-react";
import path from "path";

export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, process.cwd(), "");
  const rawApiUrl = (env.VITE_API_URL || "http://localhost:8000").trim();

  let API_TARGET = "http://localhost:8000";
  let API_PREFIX = "/api/v1"; // valeur par défaut si non détectée

  try {
    const parsed = new URL(rawApiUrl);
    API_TARGET = `${parsed.protocol}//${parsed.host}`;
    API_PREFIX = parsed.pathname === "/" ? "/api/v1" : parsed.pathname.replace(/\/$/, "");
  } catch (e) {
    if (rawApiUrl.startsWith("/")) {
      API_PREFIX = rawApiUrl.replace(/\/$/, "");
    } else {
      API_PREFIX = "/api/v1";
    }
  }

  const useProxy = (env.VITE_USE_BACKEND_PROXY || env.VITE_USE_PROXY || "true").toLowerCase() === "true";

  return {
    plugins: [react()],
    resolve: {
      alias: {
        "@": path.resolve(__dirname, "src"),
      },
    },
    optimizeDeps: {
      exclude: ["lucide-react"],
    },
    server: {
      host: true,
      port: Number(env.VITE_DEV_PORT || 5173),
      strictPort: false,
      proxy: useProxy
        ? {
          "^/api($|/)": {
            target: API_TARGET,
            changeOrigin: true,
            secure: false,
            ws: true,
            rewrite: (path) => path.replace(/^\/api/, API_PREFIX),
          },
          "^/huggingface($|/)": {
            target: API_TARGET,
            changeOrigin: true,
            secure: false,
            ws: false,
            rewrite: (path) => path.replace(/^\/huggingface/, `${API_PREFIX}/huggingface`),
          },
          "^/socket.io($|/)": {
            target: API_TARGET,
            changeOrigin: true,
            secure: false,
            ws: true,
          },
        }
        : undefined,
    },
    preview: {
      port: Number(env.VITE_PREVIEW_PORT || 4173),
      host: true,
    },
    define: {
      __API_PREFIX__: JSON.stringify(API_PREFIX),
    },
  };
});
