import { createServer, type IncomingMessage, type ServerResponse } from "node:http";
import type { AddressInfo } from "node:net";
import { mkdirSync, mkdtempSync, readFileSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { afterEach, describe, expect, it, vi } from "vitest";
import { connect, loadConfig, readJson, save, selectModel } from "@bigcode/core";
import {
  discoverProviderModels,
  readModelRegistry,
  smartModelDefaults,
  writeModelRegistry,
  type ModelRegistryInput,
} from "./model-config.js";

const roots: string[] = [];
const cleanups: (() => Promise<void>)[] = [];

afterEach(async () => {
  vi.unstubAllEnvs();
  for (const cleanup of cleanups.splice(0)) await cleanup();
  for (const root of roots.splice(0)) rmSync(root, { recursive: true, force: true, maxRetries: 3 });
});

function setup() {
  const root = mkdtempSync(join(tmpdir(), "bigcode-model-config-"));
  roots.push(root);
  const home = join(root, "home");
  const repo = join(root, "repo");
  mkdirSync(repo);
  return { root, home, repo };
}

async function modelsEndpoint(
  reply: (request: IncomingMessage, response: ServerResponse) => void,
): Promise<{ url: string; requests: IncomingMessage[] }> {
  const requests: IncomingMessage[] = [];
  const server = createServer((request, response) => {
    requests.push(request);
    reply(request, response);
  });
  await new Promise<void>((resolve) => server.listen(0, "127.0.0.1", resolve));
  cleanups.push(
    () =>
      new Promise<void>((resolve, reject) => {
        server.close((error) => (error ? reject(error) : resolve()));
        server.closeAllConnections();
      }),
  );
  return { url: `http://127.0.0.1:${(server.address() as AddressInfo).port}`, requests };
}

function editorInput(home: string, apiKey?: string): ModelRegistryInput {
  const view = readModelRegistry(home);
  return {
    ...view,
    providers: view.providers.map((provider) => ({
      ...provider,
      apiKey,
      models: provider.models.map((model) => ({
        ...model,
        autoConfig: true,
        thinking: true,
        thinkingLevel: "high",
        thinkingLevels: ["low", "medium", "high"],
      })),
    })),
  };
}

describe("model registry editor", () => {
  it("redacts keys, preserves blank keys and unedited data, and accepts a new key", async () => {
    const { home, repo } = setup();
    vi.stubEnv("MODEL_CONFIG_TEST_KEY", "environment-secret");
    save(join(home, "models.json"), {
      default_model: "acme:main",
      defaults: { model: "acme:shared", preserve: true },
      models: { shared: { provider: "acme", id: "shared-model" } },
      providers: {
        acme: {
          base_url: "https://example.invalid/v1/",
          protocol: "openai",
          api_key: "initial-secret",
          api_key_env: "MODEL_CONFIG_TEST_KEY",
          default_headers: { "x-custom": "preserved" },
          anthropic_version: "custom-version",
          models: {
            main: {
              id: "gpt-5",
              context_window: 100000,
              thinking: true,
              capabilities: { supports_images: true },
            },
          },
        },
      },
    });

    const initial = readModelRegistry(home);
    expect(initial).toMatchObject({
      defaultModel: "acme:main",
      providers: [
        {
          name: "acme",
          baseUrl: "https://example.invalid/v1/",
          hasApiKey: true,
          apiKeyEnv: "MODEL_CONFIG_TEST_KEY",
          models: [
            {
              key: "main",
              id: "gpt-5",
              input: ["text", "image"],
              autoConfig: false,
            },
          ],
        },
      ],
    });
    expect(JSON.stringify(initial)).not.toContain("initial-secret");
    expect(initial.providers[0]).not.toHaveProperty("apiKey");
    expect(initial.providers[0]).not.toHaveProperty("api_key");

    const blankResult = await writeModelRegistry(home, editorInput(home, "  "));
    expect(JSON.stringify(blankResult)).not.toContain("initial-secret");
    const blankRaw = readJson<Record<string, any>>(join(home, "models.json"), {});
    expect(blankRaw.providers.acme).toMatchObject({
      base_url: "https://example.invalid/v1",
      api_key: "initial-secret",
      default_headers: { "x-custom": "preserved" },
      anthropic_version: "custom-version",
    });
    expect(blankRaw.providers.acme.models.main).toMatchObject({
      auto_config: true,
      thinking_level: "high",
      thinking_levels: ["low", "medium", "high"],
    });
    expect(blankRaw.models).toEqual({ shared: { provider: "acme", id: "shared-model" } });
    expect(blankRaw.defaults).toEqual({ model: "acme:shared", preserve: true });

    const config = loadConfig(repo, home);
    expect(selectModel(config).entry).toMatchObject({
      auto_config: true,
      thinking_level: "high",
      thinking_levels: ["low", "medium", "high"],
    });
    expect(connect(selectModel(config)).key()).toBe("initial-secret");
    expect(connect(selectModel(config)).thinkingLevel).toBe("high");

    const updated = await writeModelRegistry(home, editorInput(home, "replacement-secret"));
    expect(JSON.stringify(updated)).not.toContain("replacement-secret");
    expect(updated.providers[0].hasApiKey).toBe(true);
    const updatedRaw = readFileSync(join(home, "models.json"), "utf8");
    expect(updatedRaw).toContain("replacement-secret");
    expect(connect(selectModel(loadConfig(repo, home))).key()).toBe("replacement-secret");
  });

  it("reports environment-only credentials and keeps old configurations parseable", () => {
    const { home, repo } = setup();
    save(join(home, "models.json"), {
      default_model: "legacy:test",
      providers: {
        legacy: {
          base_url: "https://example.invalid",
          api_key_env: "LEGACY_KEY",
          models: { test: {} },
        },
      },
    });
    const view = readModelRegistry(home);
    expect(view.providers[0]).toMatchObject({ hasApiKey: true, apiKeyEnv: "LEGACY_KEY" });
    expect(view.providers[0].models[0]).toMatchObject({
      contextWindow: 128000,
      maxOutputTokens: 8192,
      thinking: false,
      thinkingLevels: [],
    });
    expect(() => loadConfig(repo, home)).not.toThrow();
  });

  it("preserves credentials and shared references when renaming a provider", async () => {
    const { home, repo } = setup();
    save(join(home, "models.json"), {
      default_model: "acme:main",
      defaults: { model: "acme:shared", preserved: true },
      models: { shared: { provider: "acme", id: "shared-model" } },
      providers: {
        acme: {
          base_url: "https://example.invalid/v1",
          api_key: "rename-secret",
          models: { main: { id: "gpt-5" } },
        },
      },
    });
    const initial = readModelRegistry(home);
    const result = await writeModelRegistry(home, {
      ...initial,
      defaultModel: "renamed:main",
      providers: [{ ...initial.providers[0], name: "renamed", originalName: "acme", apiKey: " " }],
    });
    expect(result.defaultModel).toBe("renamed:main");
    expect(JSON.stringify(result)).not.toContain("rename-secret");
    const raw = readJson<Record<string, any>>(join(home, "models.json"), {});
    expect(raw.providers.acme).toBeUndefined();
    expect(raw.providers.renamed.api_key).toBe("rename-secret");
    expect(raw.models.shared.provider).toBe("renamed");
    expect(raw.defaults).toEqual({ model: "renamed:shared", preserved: true });
    expect(() => loadConfig(repo, home)).not.toThrow();
  });

  it("rejects stale edits instead of deleting changes from another client", async () => {
    const { home } = setup();
    save(join(home, "models.json"), {
      providers: { acme: { base_url: "https://example.invalid", models: { main: {} } } },
    });
    const stale = readModelRegistry(home);
    await writeModelRegistry(home, {
      ...stale,
      providers: [
        ...stale.providers,
        { name: "new", baseUrl: "https://new.invalid", protocol: "openai", hasApiKey: false, models: [] },
      ],
    });
    await expect(writeModelRegistry(home, stale)).rejects.toThrow("changed since it was opened");
    expect(readModelRegistry(home).providers.map((provider) => provider.name)).toEqual(["acme", "new"]);
  });

  it("removes dangling shared aliases when a provider is deleted", async () => {
    const { home, repo } = setup();
    save(join(home, "models.json"), {
      defaults: { model: "acme:shared" },
      models: { shared: { provider: "acme", id: "shared-model" } },
      providers: { acme: { base_url: "https://example.invalid", models: { main: {} } } },
    });
    const current = readModelRegistry(home);
    await writeModelRegistry(home, { ...current, defaultModel: undefined, providers: [] });
    const raw = readJson<Record<string, any>>(join(home, "models.json"), {});
    expect(raw.models).toEqual({});
    expect(raw.defaults.model).toBeUndefined();
    expect(() => loadConfig(repo, home)).not.toThrow();
  });

  it("validates edited values before saving and honors disabled thinking", async () => {
    const { home, repo } = setup();
    save(join(home, "models.json"), {
      default_model: "acme:main",
      providers: {
        acme: {
          base_url: "https://example.invalid",
          models: {
            main: { thinking: false, thinking_level: "medium", capabilities: { supports_thinking: true } },
          },
        },
      },
    });
    expect(connect(selectModel(loadConfig(repo, home))).thinkingLevel).toBe("off");
    const invalid = editorInput(home);
    invalid.providers[0].models[0].temperature = "hot" as unknown as number;
    await expect(writeModelRegistry(home, invalid)).rejects.toThrow();
    expect(
      readJson<Record<string, any>>(join(home, "models.json"), {}).providers.acme.models.main.temperature,
    ).toBeUndefined();
  });
});

describe("provider model discovery", () => {
  it("requests /models with an OpenAI bearer key and applies sorted smart defaults", async () => {
    const { home } = setup();
    save(join(home, "models.json"), {
      providers: {
        acme: { base_url: "https://saved.invalid", api_key: "saved-secret" },
      },
    });
    const endpoint = await modelsEndpoint((_request, response) => {
      response.writeHead(200, { "content-type": "application/json" });
      response.end(
        JSON.stringify({
          data: [
            { id: "text-model" },
            { id: "claude-sonnet-4" },
            { id: "o3-mini" },
            { id: "generic-vision" },
          ],
        }),
      );
    });
    const models = await discoverProviderModels(home, {
      name: "acme",
      baseUrl: endpoint.url + "/v1/",
      protocol: "openai",
      apiKey: "request-secret",
    });
    expect(endpoint.requests).toHaveLength(1);
    expect(endpoint.requests[0].url).toBe("/v1/models");
    expect(endpoint.requests[0].headers.authorization).toBe("Bearer request-secret");
    expect(models.map((model) => model.id)).toEqual([
      "claude-sonnet-4",
      "generic-vision",
      "o3-mini",
      "text-model",
    ]);
    expect(models[2]).toMatchObject({
      autoConfig: true,
      contextWindow: 1_000_000,
      maxOutputTokens: 128_000,
      input: ["text", "image"],
      thinking: true,
      thinkingLevel: "medium",
      thinkingLevels: ["low", "medium", "high", "xhigh", "max"],
      capabilities: { supports_images: true, supports_thinking: true, supports_tools: true },
    });
    expect(models[0]).toMatchObject({
      contextWindow: 200000,
      maxOutputTokens: 8192,
      input: ["text", "image"],
      thinkingLevels: ["low", "medium", "high"],
    });
    expect(models[1].input).toEqual(["text", "image"]);
    expect(models[3]).toMatchObject({
      autoConfig: false,
      contextWindow: 128000,
      maxOutputTokens: 8192,
      input: ["text"],
      thinking: false,
      thinkingLevels: [],
      capabilities: { supports_images: false, supports_thinking: false, supports_tools: true },
    });
  });

  it("uses an environment key and Anthropic version without exposing either", async () => {
    const { home } = setup();
    vi.stubEnv("ANTHROPIC_DISCOVERY_TEST_KEY", "anthropic-environment-secret");
    const endpoint = await modelsEndpoint((_request, response) => {
      response.writeHead(200, { "content-type": "application/json" });
      response.end(JSON.stringify({ data: [{ id: "claude-opus-4" }] }));
    });
    save(join(home, "models.json"), {
      providers: {
        claude: {
          base_url: endpoint.url,
          api_key_env: "ANTHROPIC_DISCOVERY_TEST_KEY",
          anthropic_version: "2024-test-version",
        },
      },
    });
    const models = await discoverProviderModels(home, {
      name: "claude",
      baseUrl: endpoint.url,
      protocol: "anthropic",
      apiKey: "",
    });
    expect(endpoint.requests[0].url).toBe("/v1/models");
    expect(endpoint.requests[0].headers["x-api-key"]).toBe("anthropic-environment-secret");
    expect(endpoint.requests[0].headers["anthropic-version"]).toBe("2024-test-version");
    expect(JSON.stringify(models)).not.toContain("anthropic-environment-secret");
  });

  it("uses Bearer for Responses discovery and never sends stored secrets to another base URL", async () => {
    const { home } = setup();
    const endpoint = await modelsEndpoint((_req, res) =>
      res.end(JSON.stringify({ data: [{ id: "gpt-test" }] })),
    );
    save(join(home, "models.json"), {
      providers: {
        demo: {
          protocol: "openai-responses",
          base_url: endpoint.url + "/v1",
          api_key: "fixture-only",
        },
      },
    });
    const input = { name: "demo", protocol: "openai-responses" as const, baseUrl: endpoint.url + "/v1/" };
    await discoverProviderModels(home, input);
    await discoverProviderModels(home, { ...input, baseUrl: endpoint.url + "/other" });
    expect(endpoint.requests[0].url).toBe("/v1/models");
    expect(endpoint.requests[0].headers.authorization).toBe("Bearer fixture-only");
    expect(endpoint.requests[1].headers.authorization).toBeUndefined();
  });

  it("reports HTTP, JSON and empty-list failures clearly", async () => {
    const { home } = setup();
    const http = await modelsEndpoint((_request, response) => {
      response.writeHead(503).end("unavailable");
    });
    await expect(
      discoverProviderModels(home, {
        name: "new",
        baseUrl: http.url,
        protocol: "openai",
        apiKey: "do-not-leak",
      }),
    ).rejects.toThrow("HTTP 503");

    const json = await modelsEndpoint((_request, response) => response.end("not-json"));
    await expect(
      discoverProviderModels(home, { name: "new", baseUrl: json.url, protocol: "openai" }),
    ).rejects.toThrow("invalid JSON");

    const empty = await modelsEndpoint((_request, response) => {
      response.writeHead(200, { "content-type": "application/json" });
      response.end(JSON.stringify({ data: [] }));
    });
    await expect(
      discoverProviderModels(home, { name: "new", baseUrl: empty.url, protocol: "openai" }),
    ).rejects.toThrow("no models");
  });
});

describe("smart model defaults", () => {
  it("recognizes GPT, codex, Claude and conservative text models", () => {
    expect(smartModelDefaults("gpt-5.2", "openai").thinkingLevels).toHaveLength(5);
    expect(smartModelDefaults("codex-mini", "openai").autoConfig).toBe(true);
    expect(smartModelDefaults("claude-haiku", "anthropic").input).toEqual(["text", "image"]);
    expect(smartModelDefaults("qwen3-vl", "openai").input).toEqual(["text", "image"]);
    expect(smartModelDefaults("plain-model", "openai").capabilities).toEqual({
      supports_images: false,
      supports_thinking: false,
      supports_tools: true,
    });
  });
});
