import { expect, it } from "vitest";
import type { Message } from "@earendil-works/pi-ai";
import { historyMetrics, projectChatHistory } from "./chat-history.js";

it("recovers older sessions from Pi usage, not from the displayed character count", () => {
  const transcript = [
    { role: "user", content: "hello", timestamp: 1 },
    {
      role: "assistant",
      content: [{ type: "text", text: "hi" }],
      durationMs: 2000,
      usage: { input: 25, output: 100, cacheRead: 75, cacheWrite: 0, totalTokens: 200 },
    },
  ] as unknown as Message[];
  const result = historyMetrics(transcript, transcript, 64000);
  expect(result).toMatchObject({
    tps: 50,
    tpsEstimated: true,
    cacheHitRate: 0.75,
    context: { window: 64000 },
  });
  expect(result?.context?.breakdown.map((item) => item.id)).toEqual(["messages"]);
});

it("restores ordered thinking and tools into a single reply with footer timestamp", () => {
  const transcript = [
    { role: "user", content: "检查文件", timestamp: 1 },
    {
      role: "assistant",
      content: [
        { type: "thinking", thinking: "需要先读取文件" },
        { type: "thinking", thinking: "must not display", redacted: true },
        { type: "toolCall", id: "t1", name: "Read", arguments: { path: "test.ts", api_key: "secret-value" } },
      ],
      timestamp: 2,
    },
    {
      role: "toolResult",
      toolCallId: "t1",
      toolName: "Read",
      isError: false,
      content: [{ type: "text", text: "file content" }],
      timestamp: 3,
    },
    { role: "assistant", content: [{ type: "text", text: "检查完成" }], timestamp: 4 },
  ] as unknown as Message[];
  const messages = projectChatHistory("session_a", transcript);
  expect(messages).toHaveLength(2);
  expect(messages[1]).toMatchObject({ role: "assistant", content: "检查完成", timestamp: 4 });
  expect(messages[1].process?.map((entry) => entry.kind)).toEqual(["thinking", "tool"]);
  expect(messages[1].timeline?.map((entry) => entry.kind)).toEqual(["thinking", "tool", "text"]);
  expect(messages[1].timeline?.[2]).toMatchObject({ kind: "text", text: "检查完成" });
  expect(messages[1].process?.[1].text).toBe("file content");
  expect(JSON.stringify(messages)).not.toContain("secret-value");
  expect(JSON.stringify(messages)).not.toContain("must not display");
});

it("keeps partial cancelled text visible instead of dropping it from the chat history", () => {
  const messages = projectChatHistory("session_partial", [
    { role: "user", content: "请检查", timestamp: 1 },
    {
      role: "assistant",
      content: [{ type: "text", text: "已经检查一部分" }],
      stopReason: "aborted",
      timestamp: 2,
    },
  ] as unknown as Message[]);
  expect(messages).toHaveLength(2);
  expect(messages[1].content).toBe("已经检查一部分");
});
