import * as http from "node:http";
import { configureTls } from "./tls.js";

let proxyConfigured = false;

/** Apply transport defaults once, before model or discovery requests are made. */
export function configureNetwork() {
  configureTls();
  if (proxyConfigured || process.env.NODE_USE_ENV_PROXY === "0") return;
  if (process.execArgv.includes("--no-use-env-proxy")) return;
  const flags = (process.env.NODE_OPTIONS ?? "").split(/\s+/);
  if (flags.includes("--no-use-env-proxy")) return;
  const hasProxy = ["HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy"].some(
    (name) => !!process.env[name]?.trim(),
  );
  if (!hasProxy || typeof http.setGlobalProxyFromEnv !== "function") return;
  // Node's native dispatcher respects NO_PROXY, including local model servers.
  // Never repeatedly replace it while a chat request may be streaming.
  http.setGlobalProxyFromEnv();
  proxyConfigured = true;
}
