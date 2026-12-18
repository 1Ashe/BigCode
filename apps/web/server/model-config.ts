import { join } from "node:path";
import {
  errorText,
  hash,
  locked,
  parseModelRegistry,
  providerBaseUrl,
  readJson,
  save,
  userVariable,
  type ProviderProtocol,
} from "@bigcode/core";

export type ReasoningLevel = "minimal" | "low" | "medium" | "high" | "xhigh" | "max";

export interface ModelEditor {
  key: string;
  id: string;
  contextWindow: number;
  maxOutputTokens: number;
  autoConfig: boolean;
  input: string[];
  thinking: boolean;
  thinkingLevel?: ReasoningLevel;
  thinkingLevels: ReasoningLevel[];
  capabilities: Record<string, boolean>;
  temperature?: number;
}

export interface ProviderEditor {
  name: string;
  baseUrl: string;
  protocol: ProviderProtocol;
  hasApiKey: boolean;
  apiKeyEnv?: string;
  models: ModelEditor[];
}

export interface ModelRegistryView {
  revision: string;
  providers: ProviderEditor[];
  defaultModel?: string;
}

export class ModelConfigError extends Error {}
export class ModelConfigConflictError extends Error {}

export interface ProviderEditorInput extends ProviderEditor {
  apiKey?: string;
  originalName?: string;
}

export interface ModelRegistryInput extends Omit<ModelRegistryView, "providers"> {
  providers: ProviderEditorInput[];
}

export interface DiscoverProviderInput {
  name: string;
  baseUrl: string;
  protocol: ProviderProtocol;
  apiKey?: string;
}

type RawModel = {
  provider?: string;
  id?: string;
  model?: string;
  max_tokens?: number;
  max_output_tokens?: number;
  context_window?: number;
  temperature?: number;
  auto_config?: boolean;
  thinking?: boolean;
  thinking_level?: ReasoningLevel;
  thinking_levels?: ReasoningLevel[];
  capabilities?: Record<string, boolean>;
  [key: string]: unknown;
};

type RawProvider = {
  base_url: string;
  protocol?: ProviderProtocol;
  api_key?: string;
  api_key_env?: string | null;
  default_headers?: Record<string, string>;
  anthropic_version?: string;
  models?: Record<string, RawModel>;
  [key: string]: unknown;
};

type RawRegistry = {
  providers?: Record<string, RawProvider>;
  models?: Record<string, RawModel>;
  default_model?: string;
  defaults?: { model?: string; [key: string]: unknown };
  [key: string]: unknown;
};

const registryPath = (home: string) => join(home, "models.json");
const readRaw = (home: string) => readJson<RawRegistry>(registryPath(home), {});
const registryRevision = (raw: RawRegistry) => hash(JSON.stringify(raw));
const reservedKeys = new Set(["__proto__", "prototype", "constructor"]);

function modelEditor(key: string, model: RawModel): ModelEditor {
  const contextWindow = model.context_window ?? 128000;
  return {
    key,
    id: model.id ?? model.model ?? key,
    contextWindow,
    maxOutputTokens:
      model.max_output_tokens ?? model.max_tokens ?? Math.min(8192, Math.floor(contextWindow / 4)),
    autoConfig: model.auto_config ?? false,
    input: model.capabilities?.supports_images ? ["text", "image"] : ["text"],
    thinking: model.thinking ?? false,
    thinkingLevel: model.thinking_level,
    thinkingLevels: [...(model.thinking_levels ?? [])],
    capabilities: { ...(model.capabilities ?? {}) },
    temperature: model.temperature,
  };
}

function providerEditor(name: string, provider: RawProvider): ProviderEditor {
  return {
    name,
    baseUrl: provider.base_url,
    protocol: provider.protocol ?? "anthropic",
    hasApiKey: Boolean(provider.api_key || provider.api_key_env),
    apiKeyEnv: provider.api_key_env ?? undefined,
    models: Object.entries(provider.models ?? {}).map(([key, model]) => modelEditor(key, model)),
  };
}

function registryView(raw: RawRegistry): ModelRegistryView {
  return {
    revision: registryRevision(raw),
    providers: Object.entries(raw.providers ?? {}).map(([name, provider]) => providerEditor(name, provider)),
    defaultModel: raw.default_model ?? raw.defaults?.model,
  };
}

export function readModelRegistry(home: string): ModelRegistryView {
  return registryView(readRaw(home));
}

export async function writeModelRegistry(
  home: string,
  input: ModelRegistryInput,
): Promise<ModelRegistryView> {
  return locked(home, () => {
    const current = readRaw(home);
    if (input.revision !== registryRevision(current))
      throw new ModelConfigConflictError(
        "Model configuration changed since it was opened; reload it before saving",
      );
    const providers: Record<string, RawProvider> = {};
    const renames = new Map<string, string>();
    for (const provider of input.providers) {
      if (reservedKeys.has(provider.name)) throw new Error("Provider name is reserved");
      if (providers[provider.name]) throw new Error("Duplicate provider name: " + provider.name);
      const previousName = provider.originalName ?? provider.name;
      const previous = current.providers?.[previousName] ?? { base_url: provider.baseUrl };
      if (previousName !== provider.name) renames.set(previousName, provider.name);
      const models: Record<string, RawModel> = {};
      for (const model of provider.models) {
        if (reservedKeys.has(model.key)) throw new Error("Model key is reserved: " + model.key);
        if (models[model.key]) throw new Error("Duplicate model key: " + model.key);
        models[model.key] = {
          ...previous.models?.[model.key],
          id: model.id,
          context_window: model.contextWindow,
          max_output_tokens: model.maxOutputTokens,
          auto_config: model.autoConfig,
          thinking: model.thinking,
          thinking_level: model.thinkingLevel,
          thinking_levels: [...model.thinkingLevels],
          capabilities: {
            ...model.capabilities,
            supports_images: model.input.includes("image"),
            supports_thinking: model.thinking,
          },
          temperature: model.temperature,
        };
      }
      const next: RawProvider = {
        ...previous,
        base_url: normalizedBaseUrl(provider.baseUrl),
        protocol: provider.protocol,
        api_key_env: provider.apiKeyEnv || undefined,
        models,
      };
      if (provider.apiKey !== undefined && provider.apiKey.trim() !== "") {
        next.api_key = provider.apiKey;
      }
      providers[provider.name] = next;
    }
    const sharedModels = Object.fromEntries(
      Object.entries(current.models ?? {}).flatMap(([key, model]) => {
        const previousProvider = model.provider;
        const provider = previousProvider ? (renames.get(previousProvider) ?? previousProvider) : undefined;
        if (!provider || !Object.hasOwn(providers, provider)) return [];
        return [[key, { ...model, provider }]];
      }),
    );
    const previousDefault = current.defaults?.model;
    const defaultProvider = previousDefault?.split(":", 1)[0];
    let fallbackModel = previousDefault;
    if (defaultProvider && renames.has(defaultProvider))
      fallbackModel = `${renames.get(defaultProvider)}:${previousDefault!.slice(defaultProvider.length + 1)}`;
    const fallbackProvider = fallbackModel?.split(":", 1)[0];
    if (fallbackProvider && !Object.hasOwn(providers, fallbackProvider)) fallbackModel = undefined;
    if (
      input.defaultModel &&
      !Object.hasOwn(sharedModels, input.defaultModel) &&
      !input.providers.some((provider) =>
        provider.models.some((model) => `${provider.name}:${model.key}` === input.defaultModel),
      )
    )
      throw new ModelConfigError("Default model is not configured: " + input.defaultModel);
    const next: RawRegistry = {
      ...current,
      providers,
      models: sharedModels,
      defaults: current.defaults
        ? {
            ...current.defaults,
            model: fallbackModel,
          }
        : undefined,
      default_model: input.defaultModel,
    };
    try {
      parseModelRegistry(next);
    } catch (error) {
      throw new ModelConfigError(errorText(error));
    }
    save(registryPath(home), next);
    return registryView(next);
  });
}

function capabilities(images: boolean, thinking: boolean): Record<string, boolean> {
  return {
    supports_images: images,
    supports_thinking: thinking,
    supports_tools: true,
  };
}

export function smartModelDefaults(id: string, _protocol: ProviderProtocol): ModelEditor {
  const normalized = id.toLowerCase();
  const gpt = /(^|[\/:_-])(gpt|o\d+(?:\.\d+)?|codex)(?:$|[-\/:._])/.test(normalized);
  const claude = normalized.includes("claude");
  const images =
    gpt ||
    claude ||
    /vision|gemini|llava|pixtral/.test(normalized) ||
    /(^|[\/:_-])vl(?:$|[-\/:._])/.test(normalized);
  if (gpt) {
    return {
      key: id,
      id,
      contextWindow: 1_000_000,
      maxOutputTokens: 128_000,
      autoConfig: true,
      input: ["text", "image"],
      thinking: true,
      thinkingLevel: "medium",
      thinkingLevels: ["low", "medium", "high", "xhigh", "max"],
      capabilities: capabilities(true, true),
    };
  }
  if (claude) {
    return {
      key: id,
      id,
      contextWindow: 200000,
      maxOutputTokens: 8192,
      autoConfig: true,
      input: ["text", "image"],
      thinking: true,
      thinkingLevel: "medium",
      thinkingLevels: ["low", "medium", "high"],
      capabilities: capabilities(true, true),
    };
  }
  return {
    key: id,
    id,
    contextWindow: 128000,
    maxOutputTokens: 8192,
    autoConfig: false,
    input: images ? ["text", "image"] : ["text"],
    thinking: false,
    thinkingLevels: [],
    capabilities: capabilities(images, false),
  };
}

function normalizedBaseUrl(value: string): string {
  const baseUrl = value.trim().replace(/\/+$/, "");
  let url: URL;
  try {
    url = new URL(baseUrl);
  } catch {
    throw new ModelConfigError("Provider base URL is invalid");
  }
  if (url.protocol !== "http:" && url.protocol !== "https:") {
    throw new ModelConfigError("Provider base URL must use HTTP or HTTPS");
  }
  return baseUrl;
}

function discoveryError(error: unknown, secrets: string[]): Error {
  if (error instanceof Error && ["AbortError", "TimeoutError"].includes(error.name)) {
    return new Error("Model discovery timed out after 10 seconds");
  }
  let message = error instanceof Error ? error.message : String(error);
  for (const secret of secrets) {
    if (secret) message = message.split(secret).join("[redacted]");
  }
  return new Error("Unable to discover provider models: " + message);
}

export async function discoverProviderModels(
  home: string,
  input: DiscoverProviderInput,
): Promise<ModelEditor[]> {
  const base = providerBaseUrl(normalizedBaseUrl(input.baseUrl), input.protocol);
  const candidate = readRaw(home).providers?.[input.name];
  const saved =
    candidate && providerBaseUrl(candidate.base_url, input.protocol) === base ? candidate : undefined;
  const suppliedKey = input.apiKey?.trim() ? input.apiKey : undefined;
  const environmentKey = saved?.api_key_env
    ? (process.env[saved.api_key_env] ?? userVariable(saved.api_key_env))
    : undefined;
  const apiKey = suppliedKey || saved?.api_key || environmentKey;
  const headers: Record<string, string> = { ...(saved?.default_headers ?? {}) };
  if (apiKey) {
    if (input.protocol === "anthropic") headers["x-api-key"] = apiKey;
    else headers.Authorization = `Bearer ${apiKey}`;
  }
  if (input.protocol === "anthropic") {
    headers["anthropic-version"] = saved?.anthropic_version ?? "2023-06-01";
  }
  const url = base + (input.protocol === "anthropic" ? "/v1/models" : "/models");
  let response: Response;
  try {
    response = await fetch(url, {
      method: "GET",
      headers,
      redirect: "error",
      signal: AbortSignal.timeout(10000),
    });
  } catch (error) {
    throw discoveryError(error, [input.apiKey ?? "", saved?.api_key ?? "", environmentKey ?? ""]);
  }
  if (!response.ok) {
    throw new Error(`Model discovery failed with HTTP ${response.status}`);
  }
  let body: unknown;
  try {
    body = await response.json();
  } catch {
    throw new Error("Model discovery returned invalid JSON");
  }
  const entries = Array.isArray(body)
    ? body
    : body && typeof body === "object" && Array.isArray((body as { data?: unknown }).data)
      ? (body as { data: unknown[] }).data
      : undefined;
  if (!entries) throw new Error("Model discovery response does not contain a model list");
  const ids = [
    ...new Set(
      entries
        .map((entry) =>
          entry && typeof entry === "object" && typeof (entry as { id?: unknown }).id === "string"
            ? (entry as { id: string }).id
            : "",
        )
        .filter((id) => id.length > 0),
    ),
  ].sort((a, b) => a.localeCompare(b));
  if (ids.length === 0) throw new Error("Model discovery returned no models");
  return ids.map((id) => smartModelDefaults(id, input.protocol));
}
