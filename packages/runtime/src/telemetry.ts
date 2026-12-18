import type { Message } from "@earendil-works/pi-ai";

export type ThinkingLevel = "off" | "minimal" | "low" | "medium" | "high" | "xhigh" | "max";
export interface TokenUsage {
  input: number;
  output: number;
  cacheRead: number;
  cacheWrite: number;
  totalTokens: number;
}
export interface ContextSnapshot {
  window: number;
  estimatedTokens: number;
  estimated: true;
  breakdown: {
    id: "messages" | "systemPrompt" | "systemTools" | "mcpTools";
    label: string;
    tokens: number;
  }[];
}
export interface Metrics {
  /** Provider-reported usage accumulated over the current user turn, never an estimate. */
  usage: TokenUsage;
  /** Latest request's provider output tokens / generation seconds; null without output or time. */
  tps: number | null;
  cacheHitRate: number | null;
  /** First text/thinking delta to response end, or request start when no delta was received. */
  generationMs: number;
  requestCount: number;
  /** Elapsed wall time for this user turn, including tools and request preparation. */
  durationMs: number;
  context: ContextSnapshot | null;
}
const bytes = (value: unknown) => Buffer.byteLength(JSON.stringify(value), "utf8");

/** Partition the exact serialized request transcript used by Context's UTF-8 bytes / 3 budget.
 * Tool declarations live in system.toolsAdded: the runtime execution registry must not be
 * counted again. All system instructions (including skills) stay in systemPrompt. JSON
 * envelopes/separators belong to their containing message; outer framing belongs to messages.
 */
export function contextBreakdown(
  messages: readonly Message[],
  tools: readonly { name: string; kind?: string }[],
  window: number,
): ContextSnapshot {
  const mcp = new Set(tools.filter((t) => t.kind === "mcp").map((t) => t.name));
  const sizes = {
    messages: 2 + Math.max(0, messages.length - 1),
    systemPrompt: 0,
    systemTools: 0,
    mcpTools: 0,
  };
  for (const message of messages) {
    if (message.role !== "system") {
      sizes.messages += bytes(message);
      continue;
    }
    let declarations = 0;
    for (const declaration of message.toolsAdded ?? []) {
      const size = bytes(declaration);
      sizes[mcp.has(declaration.name) ? "mcpTools" : "systemTools"] += size;
      declarations += size;
    }
    sizes.systemPrompt += bytes(message) - declarations;
  }
  const labels = {
    messages: "消息（含工具结果）",
    systemPrompt: "系统提示与技能",
    systemTools: "系统工具定义",
    mcpTools: "MCP 工具定义",
  };
  // Round the cumulative partition, not each bucket: the sum remains exactly the budget.
  let cumulative = 0;
  let allocated = 0;
  const breakdown = (Object.keys(sizes) as (keyof typeof sizes)[]).map((id) => {
    cumulative += sizes[id];
    const rounded = Math.ceil(cumulative / 3);
    const tokens = rounded - allocated;
    allocated = rounded;
    return { id, label: labels[id], tokens };
  });
  return { window, estimatedTokens: allocated, estimated: true, breakdown };
}

export function computeMetrics(input: {
  usage: TokenUsage;
  requestUsage: TokenUsage;
  generationMs: number;
  requestCount: number;
  durationMs: number;
  context: ContextSnapshot | null;
}): Metrics {
  const { requestUsage, ...metrics } = input;
  const generationMs = Number.isFinite(input.generationMs) ? Math.max(0, input.generationMs) : 0;
  // Pi's input excludes cached input; output already includes reported reasoning tokens.
  const promptTokens = requestUsage.input + requestUsage.cacheRead + requestUsage.cacheWrite;
  return {
    ...metrics,
    usage: { ...input.usage },
    generationMs,
    tps: requestUsage.output > 0 && generationMs > 0 ? (requestUsage.output * 1000) / generationMs : null,
    cacheHitRate: promptTokens > 0 ? requestUsage.cacheRead / promptTokens : null,
  };
}

const secretKey =
  /(?:api[_-]?key|token|password|passwd|secret|authorization|cookie|credential|private[_-]?key|(?:^|[_-])key$)/i;
export function redactText(text: string): string {
  return text
    .replace(
      /-----BEGIN (?:[A-Z]+ )?PRIVATE KEY-----[\s\S]*?-----END (?:[A-Z]+ )?PRIVATE KEY-----/g,
      "[REDACTED PRIVATE KEY]",
    )
    .replace(
      /^([\t ]*(?:authorization|proxy-authorization|cookie|set-cookie)\s*:\s*)[^\r\n]*/gim,
      "$1[REDACTED]",
    )
    .replace(/\b(Bearer|Basic)\s+[^\s"',;]+/gi, "$1 [REDACTED]")
    .replace(/\bBearer\s+[^\s"',;]+/gi, "Bearer [REDACTED]")
    .replace(/\b(?:sk-[a-zA-Z0-9_-]{8,}|gh[pousr]_[a-zA-Z0-9_]+|github_pat_[a-zA-Z0-9_]+)\b/g, "[REDACTED]")
    .replace(
      /((?:["']?)\b[\w.-]*(?:api[_-]?key|token|password|passwd|secret|authorization|cookie|credential|private[_-]?key|\bkey)[\w.-]*(?:["']?)\s*[:=]\s*)(?:"(?:\\.|[^"\\\r\n])*"|'(?:\\.|[^'\\\r\n])*'|[^\s,;\r\n}]+)/gi,
      "$1[REDACTED]",
    );
}
/** JSON-safe telemetry only: never expose credentials, opaque images, or arbitrary result details. */
export function redactTelemetry(value: unknown, seen = new Set<object>()): unknown {
  if (typeof value === "string") return redactText(value);
  if (value === null || typeof value === "number" || typeof value === "boolean") return value;
  if (typeof value !== "object") return null;
  if (seen.has(value)) return "[Circular]";
  seen.add(value);
  const result: unknown = Array.isArray(value)
    ? value.map((item) => redactTelemetry(item, seen))
    : Object.fromEntries(
        Object.entries(value).map(([key, item]) => [
          key,
          secretKey.test(key) ? "[REDACTED]" : redactTelemetry(item, seen),
        ]),
      );
  seen.delete(value);
  return result;
}
export function safePreview(value: unknown, limit = 12000): string {
  const safe = redactTelemetry(value);
  const text = typeof safe === "string" ? safe : JSON.stringify(safe);
  return text.slice(0, Math.max(0, limit));
}
export function outputPreview(result: unknown): { output: string; truncated: boolean } {
  const content = result && typeof result === "object" && "content" in result ? result.content : undefined;
  const text = Array.isArray(content)
    ? content
        .flatMap((part: unknown) =>
          part &&
          typeof part === "object" &&
          "type" in part &&
          part.type === "text" &&
          "text" in part &&
          typeof part.text === "string"
            ? [part.text]
            : [],
        )
        .join("\n")
    : typeof result === "string"
      ? result
      : "";
  const safe = redactText(text);
  return { output: safe.slice(0, 12000), truncated: safe.length > 12000 };
}
