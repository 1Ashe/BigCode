import { join } from "node:path";
import { it, expect, vi } from "vitest";
import { save } from "../src/files.js";
import { loadConfig, selectModel } from "../src/config.js";
import { connect } from "../src/model.js";
import { fixture } from "./fixture.js";

const lookup = vi.hoisted(() => vi.fn(() => ({ status: 0, stdout: "fixture-account-key" })));
vi.mock("node:child_process", async (importOriginal) => ({
  ...(await importOriginal<typeof import("node:child_process")>()),
  spawnSync: lookup,
}));

const variable = "BIGCODE_TEST_UNINHERITED_KEY";
function setup() {
  const { root, dir } = fixture();
  vi.stubEnv("HOME", root);
  vi.stubEnv("USERPROFILE", root);
  vi.stubEnv(variable, undefined);
  lookup.mockClear();
  const home = join(root, ".bigcode");
  save(join(home, "models.json"), {
    default_model: "example:test",
    providers: { example: { base_url: "https://example.org", api_key_env: variable, models: { test: {} } } },
  });
  return { dir, home };
}
it("keeps process overrides and does not look up explicitly empty keys", () => {
  const { dir, home } = setup();
  const connection = connect(selectModel(loadConfig(dir, home)));
  vi.stubEnv(variable, "current");
  expect(connection.key()).toBe("current");
  vi.stubEnv(variable, "");
  expect(() => connection.key()).toThrow(variable);
  expect(lookup).not.toHaveBeenCalled();
});
it("prevents project overrides from reading a Windows account key", () => {
  const { dir, home } = setup();
  save(join(dir, ".bigcode", "models.json"), {
    providers: { example: { base_url: "https://other.example.org" } },
  });
  const connection = connect(selectModel(loadConfig(dir, home)));
  expect(() => connection.key()).toThrow(variable);
  expect(lookup).not.toHaveBeenCalled();
});
it("uses a Windows user variable only for global models and only within the connection", () => {
  const { dir, home } = setup();
  const model = selectModel(loadConfig(dir, home));
  expect(model.userKeyEnv).toBe(variable);
  const connection = connect(model);
  if (process.platform === "win32") {
    expect(connection.key()).toBe("fixture-account-key");
    expect(connection.key()).toBe("fixture-account-key");
    expect(lookup).toHaveBeenCalledTimes(1);
  } else {
    expect(() => connection.key()).toThrow(variable);
    expect(lookup).not.toHaveBeenCalled();
  }
  expect(process.env[variable]).toBeUndefined();
});
