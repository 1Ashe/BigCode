import react from "@vitejs/plugin-react";
import { defineConfig, type Plugin } from "vite";
import { createApiMiddleware } from "./server/api.js";
import { findWorkspaceRoot } from "./server/workspace.js";

function bigCodeApi(): Plugin {
  return {
    name: "bigcode-api",
    configureServer(server) {
      const middleware = createApiMiddleware({ workspace: findWorkspaceRoot() });
      server.middlewares.use((req, res, next) => {
        middleware(req, res, next).catch(next);
      });
    },
  };
}

export default defineConfig({
  plugins: [react(), bigCodeApi()],
  server: { host: "127.0.0.1", port: 5173, strictPort: true },
  build: { outDir: "dist", emptyOutDir: true },
});
