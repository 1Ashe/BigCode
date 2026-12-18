import { afterEach, expect, it, vi } from "vitest";
import tls from "node:tls";
import { configureTls } from "../apps/cli/src/tls.js";

function setup(platform = "win32", env: Record<string, string> = {}, execArgv: string[] = []) {
  vi.stubGlobal("process", { ...process, platform, env, execArgv });
  vi.spyOn(tls, "getCACertificates").mockImplementation((type) =>
    type === "system" ? ["common", "windows"] : ["bundled", "common", "extra"],
  );
  return vi.spyOn(tls, "setDefaultCACertificates").mockImplementation(() => {});
}

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

it("adds trusted Windows roots while keeping existing and extra roots", () => {
  const set = setup();
  configureTls();
  expect(set).toHaveBeenCalledWith(["bundled", "common", "extra", "windows"]);
});

it("leaves other platforms and explicit trust choices alone", () => {
  for (const set of [
    () => setup("linux"),
    () => setup("win32", { NODE_USE_SYSTEM_CA: "0" }),
    () => setup("win32", { NODE_OPTIONS: "--use-bundled-ca" }),
    () => setup("win32", {}, ["--use-openssl-ca"]),
    () => setup("win32", {}, ["--no-use-system-ca"]),
  ]) {
    const apply = set();
    configureTls();
    expect(apply).not.toHaveBeenCalled();
    expect(tls.getCACertificates).not.toHaveBeenCalled();
  }
});
