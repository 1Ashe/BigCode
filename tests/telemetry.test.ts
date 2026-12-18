import { describe, expect, it } from "vitest";
import type { Message } from "@earendil-works/pi-ai";
import { Session, type Event, sessions } from "@bigcode/runtime";
import {
  computeMetrics,
  contextBreakdown,
  outputPreview,
  redactTelemetry,
  type TokenUsage,
} from "../packages/runtime/src/telemetry.js";
import { endpoint, fixture } from "./fixture.js";

const zero: TokenUsage = { input: 0, output: 0, cacheRead: 0, cacheWrite: 0, totalTokens: 0 };
describe("request telemetry", () => {
  it("uses provider output and exclusive uncached/cache input for request rates", () => {
    const usage = { input: 100, output: 60, cacheRead: 300, cacheWrite: 100, totalTokens: 560 };
    const cumulative = { input: 200, output: 90, cacheRead: 400, cacheWrite: 200, totalTokens: 890 };
    const metrics = computeMetrics({
      usage: cumulative,
      requestUsage: usage,
      generationMs: 2000,
      durationMs: 5000,
      requestCount: 2,
      context: null,
    });
    expect(metrics).toEqual({
      usage: cumulative,
      tps: 30,
      cacheHitRate: 0.6,
      generationMs: 2000,
      durationMs: 5000,
      requestCount: 2,
      context: null,
    });
    expect(metrics.usage).not.toBe(cumulative);
  });
  it("returns null rather than invented rates without tokens or elapsed time", () => {
    const base = {
      usage: zero,
      requestUsage: zero,
      generationMs: 0,
      durationMs: 0,
      requestCount: 1,
      context: null,
    };
    expect(computeMetrics(base)).toMatchObject({ tps: null, cacheHitRate: null });
    expect(computeMetrics({ ...base, requestUsage: { ...zero, output: 5 } }).tps).toBeNull();
    expect(computeMetrics({ ...base, generationMs: 100 }).tps).toBeNull();
    expect(computeMetrics({ ...base, generationMs: -1 }).generationMs).toBe(0);
  });
  it("partitions the exact UTF-8 request budget without duplicating tools or tool results", () => {
    const builtin = { name: "Read", description: "读取", parameters: { type: "object" } };
    const remote = { name: "remote", description: "MCP", parameters: { type: "object" } };
    const messages: Message[] = [
      {
        role: "system",
        content: "instructions and loaded skills",
        toolsAdded: [builtin, remote],
        timestamp: 1,
      },
      { role: "user", content: "你好", timestamp: 2 },
      {
        role: "toolResult",
        toolCallId: "id",
        toolName: "remote",
        content: [{ type: "text", text: "result" }],
        isError: false,
        timestamp: 3,
      },
    ];
    const result = contextBreakdown(
      messages,
      [{ name: "Read" }, { name: "remote", kind: "mcp" }, { name: "deferred", kind: "mcp" }],
      64000,
    );
    expect(result.estimatedTokens).toBe(Math.ceil(Buffer.byteLength(JSON.stringify(messages)) / 3));
    expect(result.breakdown.reduce((n, part) => n + part.tokens, 0)).toBe(result.estimatedTokens);
    expect(result.breakdown.map((part) => part.id)).toEqual([
      "messages",
      "systemPrompt",
      "systemTools",
      "mcpTools",
    ]);
    expect(result.breakdown[2].tokens).toBeCloseTo(Buffer.byteLength(JSON.stringify(builtin)) / 3, 0);
    expect(Math.abs(result.breakdown[3].tokens - Buffer.byteLength(JSON.stringify(remote)) / 3)).toBeLessThan(
      1,
    );
    expect(result).toMatchObject({ window: 64000, estimated: true });
    // The registry is classification metadata, not another copy of all schema declarations.
    expect(contextBreakdown(messages, [{ name: "remote", kind: "mcp" }], 64000).estimatedTokens).toBe(
      result.estimatedTokens,
    );
  });
  it("classifies no invented skill bucket and handles empty requests", () => {
    expect(contextBreakdown([], [], 64000)).toMatchObject({ estimatedTokens: 1, estimated: true });
    const result = contextBreakdown(
      [{ role: "system", content: "skills are part of this prompt", timestamp: 0 }],
      [],
      100,
    );
    expect(result.breakdown.find((part) => part.id === "systemPrompt")!.tokens).toBeGreaterThan(0);
    expect(
      result.breakdown
        .filter((part) => part.id === "systemTools" || part.id === "mcpTools")
        .every((part) => part.tokens === 0),
    ).toBe(true);
  });
  it("redacts nested credentials and bounds text-only output previews", () => {
    const value = {
      api_key: "sensitive",
      key: "standalone",
      nested: {
        password: "private",
        command: "TOKEN=tokenvalue Authorization: Bearer abcd sk-secretsecret key=anothersecret",
      },
    };
    const safe = JSON.stringify(redactTelemetry(value));
    for (const secret of [
      "sensitive",
      "standalone",
      "private",
      "tokenvalue",
      "abcd",
      "sk-secretsecret",
      "anothersecret",
    ])
      expect(safe).not.toContain(secret);
    const preview = outputPreview({
      content: [
        { type: "image", data: "invisible" },
        { type: "text", text: "password=secret " + "x".repeat(15000) },
      ],
      details: { apiKey: "invisible" },
    });
    expect(preview.truncated).toBe(true);
    expect(preview.output).toHaveLength(12000);
    expect(preview.output).not.toContain("secret");
    expect(preview.output).not.toContain("invisible");
  });
  it("redacts complete Basic credentials and escaped quoted secret values", () => {
    const basic = outputPreview({ content: [{ type: "text", text: "Authorization: Basic dXNlcjpwYXNz" }] });
    expect(basic.output).not.toContain("dXNlcjpwYXNz");
    const quoted = outputPreview({
      content: [{ type: "text", text: JSON.stringify({ password: 'prefix"SECRET_SUFFIX' }) }],
    });
    expect(quoted.output).not.toContain("SECRET_SUFFIX");
  });
  it("emits request/turn metrics and persists effective thinking settings", async () => {
    const api = await endpoint("anthropic", (_, n) =>
      n ? "done" : { name: "Read", args: { file_path: "missing" } },
    );
    try {
      const { config } = fixture(api.url, "anthropic");
      const events: Event[] = [];
      const session = new Session(config, { thinkingLevel: "off", output: (event) => events.push(event) });
      await session.turn("read missing file");
      await session.close();
      const metrics = events.filter((event) => event.event_type === "metrics").map((event) => event.metrics);
      expect(metrics).toHaveLength(2);
      expect(metrics[0]).toMatchObject({ requestCount: 1, usage: { input: 5, output: 5 } });
      expect(metrics[1]).toMatchObject({
        requestCount: 2,
        usage: { input: 10, output: 10, totalTokens: 20 },
        cacheHitRate: 0,
      });
      expect(events.filter((event) => event.event_type === "context")).toHaveLength(2);
      expect(events.find((event) => event.event_type === "tool_started")).toMatchObject({
        args: { file_path: "missing" },
      });
      expect(events.find((event) => event.event_type === "tool_completed")).toMatchObject({
        truncated: false,
        output: expect.any(String),
        duration_ms: expect.any(Number),
      });
      expect(events.at(-1)).toMatchObject({
        event_type: "turn_completed",
        metadata: { metrics: { requestCount: 2, usage: { input: 10, output: 10 } } },
      });
      expect(sessions(config.state)[0]).toMatchObject({
        thinking_level: "off",
        metrics: { requestCount: 2 },
      });
      expect(new Session(config, { resume: session.id }).agent.state.thinkingLevel).toBe("off");
      expect(
        new Session(config, { resume: session.id, thinkingLevel: "high" }).agent.state.thinkingLevel,
      ).toBe("high");
      const original = config.models.get("local:test")!;
      config.models.set("local:other", {
        ...original,
        ref: "local:other",
        entry: { ...original.entry, thinking: true, thinking_level: "low" },
      });
      expect(
        new Session(config, { resume: session.id, model: "local:other" }).agent.state.thinkingLevel,
      ).toBe("low");
      config.models.get("local:test")!.entry.thinking_level = "medium";
      expect(new Session(config, { resume: session.id }).agent.state.thinkingLevel).toBe("off");
      await session.turn("next user turn");
      expect(events.at(-1)).toMatchObject({
        metadata: {
          metrics: { requestCount: 1, usage: { input: 5, output: 5 } },
          usage: { input: 15, output: 15 },
        },
      });
    } finally {
      api.close();
    }
  }, 20000);
  it("emits real thinking deltas and final content, suppressing redacted blocks", async () => {
    const { config } = fixture();
    const events: Event[] = [];
    const session = new Session(config, { output: (event) => events.push(event) });
    const dispatch = session as unknown as { event(event: unknown): Promise<void> };
    const partial = { role: "assistant", content: [{ type: "thinking", thinking: "real thoughts" }] };
    for (const event of [
      { type: "thinking_start" },
      { type: "thinking_delta", delta: "real " },
      { type: "thinking_end", content: "real thoughts" },
    ])
      await dispatch.event({
        type: "message_update",
        assistantMessageEvent: { ...event, contentIndex: 0, partial },
      });
    expect(events.map((event) => [event.event_type, event.thinking_id, event.text])).toEqual([
      ["thinking_start", "0/0", ""],
      ["thinking_delta", "0/0", "real "],
      ["thinking_end", "0/0", "real thoughts"],
    ]);
    partial.content = [{ type: "thinking", thinking: "redacted", ...{ redacted: true } }];
    await dispatch.event({
      type: "message_update",
      assistantMessageEvent: { type: "thinking_end", contentIndex: 0, partial, content: "must not escape" },
    });
    expect(events).toHaveLength(3);
  });
});
