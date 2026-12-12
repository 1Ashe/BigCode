import type { StreamFn } from "@earendil-works/pi-agent-core";
import { normalizeContext, type Model, type Message } from "@earendil-works/pi-ai";
import type { ModelConfig } from "./config.js";

export function connect({ ref, name, provider: p, entry: m }: ModelConfig) {
  const open = p.protocol === "openai";
  const headers = { ...p.default_headers };
  if (p.anthropic_version) headers["anthropic-version"] ??= p.anthropic_version;
  const model: Model<"openai-completions" | "anthropic-messages"> = {
    id: m.id ?? m.model ?? ref.slice(ref.indexOf(":") + 1),
    name: ref,
    provider: name,
    api: open ? "openai-completions" : "anthropic-messages",
    baseUrl: p.base_url.replace(/\/+$/, ""),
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
    if (!p.api_key_env)
      return Object.keys(headers).some((k) => /^(authorization|x-api-key)$/i.test(k)) ? undefined : "local";
    const value = process.env[p.api_key_env];
    if (!value) throw Error("Missing environment variable " + p.api_key_env);
    return value;
  }
  const stream: StreamFn = async (_, context, options) => {
    const opts = {
      ...options,
      apiKey: key(),
      headers,
      temperature: m.temperature,
      maxTokens: options?.maxTokens ?? model.maxTokens,
      maxRetries: 0,
    };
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
    tools: m.capabilities.supports_tools !== false,
  };
}
export type Connection = ReturnType<typeof connect>;
export function textOf(m: Message) {
  return typeof m.content === "string"
    ? m.content
    : m.content.map((b) => (b.type === "text" ? b.text : "")).join("");
}
