import tls from "node:tls";

// HTTPS inspection may use a root trusted by the OS but absent from Node's
// bundle. Preserve the current roots, including NODE_EXTRA_CA_CERTS.
export function configureTls() {
  if (!["win32", "linux"].includes(process.platform) || process.env.NODE_USE_SYSTEM_CA === "0") return;
  const flags = [...process.execArgv, ...(process.env.NODE_OPTIONS ?? "").split(/\s+/)];
  if (flags.some((flag) => /^--(?:no-use-system|use-bundled|use-openssl)-ca$/.test(flag))) return;
  if (typeof tls.setDefaultCACertificates !== "function") return;
  const current = tls.getCACertificates("default");
  const combined = new Set([...current, ...tls.getCACertificates("system")]);
  if (combined.size > new Set(current).size) tls.setDefaultCACertificates([...combined]);
}
