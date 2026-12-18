import { spawnSync } from "node:child_process";
import { homedir } from "node:os";
import { join } from "node:path";
import type { StreamFn } from "@earendil-works/pi-agent-core";
import { normalizeContext, type Model, type Message, type ModelThinkingLevel } from "@earendil-works/pi-ai";
import type { ModelConfig, ProviderProtocol } from "./config.js";

const adapters = {
  anthropic: "anthropic-messages",
  openai: "openai-completions",
  "openai-responses": "openai-responses",
} as const satisfies Record<ProviderProtocol, string>;

// Anthropic's SDK appends /v1/messages; OpenAI's SDK expects the version in the base URL.
export function providerBaseUrl(base: string, protocol: ProviderProtocol) {
  const url = base.trim().replace(/\/+$/, "");
  if (protocol === "anthropic") return url.replace(/\/v1(?:\/messages)?$/i, "");
  return url.replace(/\/(?:chat\/completions|responses)$/i, "");
}

// Long-running Windows terminals may predate a change in the user's environment.
// Keep the result scoped to this connection, away from tool subprocesses and logs.
export function userVariable(name: string): string | undefined {
  const root = process.env.SystemRoot;
  if (process.platform !== "win32" || !root || !/^[A-Za-z_]\w*$/.test(name)) return;
  const shell = join(root, "System32", "WindowsPowerShell", "v1.0", "powershell.exe");
  const result = spawnSync(
    shell,
    [
      "-NoLogo",
      "-NoProfile",
      "-NonInteractive",
      "-Command",
      "[Console]::OutputEncoding=[Text.Encoding]::UTF8;[Console]::Write([Environment]::GetEnvironmentVariable('" +
        name +
        "','User'))",
    ],
    {
      encoding: "utf8",
      windowsHide: true,
      cwd: homedir(),
      timeout: 5000,
      stdio: ["ignore", "pipe", "ignore"],
    },
  );
  return result.status === 0 ? result.stdout.replace(/^\uFEFF/, "").trim() || undefined : undefined;
}

export function connect({ ref, name, provider: p, entry: m, userKeyEnv }: ModelConfig) {
  let cachedUserKey: string | undefined;
  const open = p.protocol === "openai";
  const headers = { ...p.default_headers };
  if (p.protocol === "anthropic" && p.anthropic_version) headers["anthropic-version"] ??= p.anthropic_version;
  const model: Model<(typeof adapters)[ProviderProtocol]> = {
    id: m.id ?? m.model ?? ref.slice(ref.indexOf(":") + 1),
    name: ref,
    provider: name,
    api: adapters[p.protocol],
    baseUrl: providerBaseUrl(p.base_url, p.protocol),
    input: m.capabilities.supports_images ? ["text", "image"] : ["text"],
    reasoning: !!(m.thinking || m.capabilities.supports_thinking),
    cost: { input: 0, output: 0, cacheRead: 0, cacheWrite: 0 },
    contextWindow: m.context_window,
    maxTokens: m.max_output_tokens ?? m.max_tokens ?? Math.min(8192, Math.floor(m.context_window / 4)),
    ...(open && name !== "openai"
      ? {
          compat: {
            supportsStore: false,
            supportsDeveloperRole: false,
            maxTokensField: "max_tokens" as const,
          },
        }
      : {}),
  };
  function key() {
    if (p.api_key) return p.api_key;
    if (!p.api_key_env)
      return Object.keys(headers).some((k) => /^(authorization|x-api-key)$/i.test(k)) ? undefined : "local";
    let value = process.env[p.api_key_env];
    if (value === undefined && p.api_key_env === userKeyEnv) {
      value = cachedUserKey ??= userVariable(userKeyEnv);
    }
    if (!value) throw Error("Missing environment variable " + p.api_key_env);
    return value;
  }
  const thinkingLevel: ModelThinkingLevel =
    m.thinking === false
      ? "off"
      : (m.thinking_level ?? (m.thinking || m.capabilities.supports_thinking ? "medium" : "off"));
  const stream: StreamFn = async (_, context, options) => {
    const opts = {
      ...options,
      apiKey: key(),
      headers,
      temperature: m.temperature,
      maxTokens: options?.maxTokens ?? model.maxTokens,
      maxRetries: 0,
    };
    if (p.protocol === "openai-responses") {
      const api = await import("@earendil-works/pi-ai/api/openai-responses");
      return api.streamSimple(model as Model<"openai-responses">, context, opts);
    }
    if (open) {
      const api = await import("@earendil-works/pi-ai/api/openai-completions");
      return api.streamSimple(model as Model<"openai-completions">, context, opts);
    }
    const api = await import("@earendil-works/pi-ai/api/anthropic-messages");
    return api.streamSimple(model as Model<"anthropic-messages">, context, opts);
  };
  async function complete(prompt: string, signal?: AbortSignal, maxTokens = 1024) {
    const messages: Message[] = [{ role: "user", content: prompt, timestamp: Date.now() }];
    const result = await (
      await stream(model, normalizeContext({ messages }), {
        signal,
        maxTokens: Math.min(maxTokens, model.maxTokens),
      })
    ).result();
    if (result.stopReason === "error" || result.stopReason === "aborted")
      throw Error(result.errorMessage ?? result.stopReason);
    return textOf(result);
  }
  return {
    model,
    stream,
    complete,
    key,
    thinking: m.thinking,
    thinkingLevel,
    tools: m.capabilities.supports_tools !== false,
  };
}
export type Connection = ReturnType<typeof connect>;
export function textOf(m: Message) {
  return typeof m.content === "string"
    ? m.content
    : m.content.map((b) => (b.type === "text" ? b.text : "")).join("");
}
