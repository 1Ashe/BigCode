import { fileURLToPath } from "node:url";
import { defineConfig } from "vitest/config";

export default defineConfig({
  resolve: {
    alias: {
      "@bigcode/core": fileURLToPath(new URL("./packages/core/src/index.ts", import.meta.url)),
      "@bigcode/runtime": fileURLToPath(new URL("./packages/runtime/src/index.ts", import.meta.url)),
    },
  },
});
