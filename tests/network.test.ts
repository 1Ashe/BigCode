import { afterEach, beforeEach, expect, it, vi } from "vitest";

const applyProxy = vi.hoisted(() => vi.fn());
vi.mock("node:http", async (original) => ({
  ...(await original<typeof import("node:http")>()),
  setGlobalProxyFromEnv: applyProxy,
}));

beforeEach(() => {
  vi.resetModules();
  applyProxy.mockReset();
  for (const name of [
    "HTTP_PROXY",
    "HTTPS_PROXY",
    "http_proxy",
    "https_proxy",
    "NODE_USE_ENV_PROXY",
    "NODE_OPTIONS",
  ])
    vi.stubEnv(name, "");
});
afterEach(() => vi.unstubAllEnvs());

it("uses existing environment proxy settings once without replacing live dispatchers repeatedly", async () => {
  vi.stubEnv("HTTPS_PROXY", "http://127.0.0.1:8080");
  const { configureNetwork } = await import("../packages/core/src/network.js");
  configureNetwork();
  configureNetwork();
  expect(applyProxy).toHaveBeenCalledTimes(1);
  expect(applyProxy).toHaveBeenCalledWith();
});

it("preserves direct networking when no proxy is configured", async () => {
  const { configureNetwork } = await import("../packages/core/src/network.js");
  configureNetwork();
  expect(applyProxy).not.toHaveBeenCalled();
});

it.each(["environment", "flag"])("respects an explicit proxy opt-out through %s", async (mode) => {
  vi.stubEnv("https_proxy", "http://127.0.0.1:8080");
  if (mode === "environment") vi.stubEnv("NODE_USE_ENV_PROXY", "0");
  else vi.stubEnv("NODE_OPTIONS", "--no-use-env-proxy");
  const { configureNetwork } = await import("../packages/core/src/network.js");
  configureNetwork();
  expect(applyProxy).not.toHaveBeenCalled();
});
