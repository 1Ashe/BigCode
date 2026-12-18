import { describe, expect, it } from "vitest";
import { applyRuntimeEvent, finishMessage } from "./chat-state";
import type { ChatMessage } from "./types";

describe("chat process timeline", () => {
  it("keeps real thinking and tools in event order without inventing reasoning", () => {
    let message: ChatMessage = { id: "a", role: "assistant", content: "", timestamp: 1 };
    message = applyRuntimeEvent(message, { event_type: "thinking_start", thinking_id: "1" });
    message = applyRuntimeEvent(message, {
      event_type: "thinking_delta",
      thinking_id: "1",
      text: "先检查文件",
    });
    message = applyRuntimeEvent(message, { event_type: "thinking_end", thinking_id: "1", duration_ms: 1200 });
    message = applyRuntimeEvent(message, {
      event_type: "tool_started",
      tool_use_id: "t1",
      tool_name: "Read",
      args: { path: "test.ts" },
    });
    message = applyRuntimeEvent(message, {
      event_type: "tool_completed",
      tool_use_id: "t1",
      tool_name: "Read",
      output: "file content",
      duration_ms: 10,
    });
    expect(message.process?.map((entry) => entry.kind)).toEqual(["thinking", "tool"]);
    expect(message.process?.[0].text).toBe("先检查文件");
    expect(message.process?.[1]).toMatchObject({ status: "done", text: "file content", durationMs: 10 });
    expect(message.content).toBe("");
  });

  it("separates model responses and reconciles initial content without duplicate text", () => {
    let message: ChatMessage = { id: "a", role: "assistant", content: "", timestamp: 1 };
    message = applyRuntimeEvent(message, { event_type: "stream", response_id: "0", text: "检查前" });
    message = applyRuntimeEvent(message, {
      event_type: "response_completed",
      response_id: "0",
      text: "检查前。",
    });
    message = applyRuntimeEvent(message, { event_type: "stream", response_id: "1", text: "tail" });
    message = applyRuntimeEvent(message, {
      event_type: "response_completed",
      response_id: "1",
      text: "prefixtail",
    });
    expect(message.content).toBe("检查前。\n\nprefixtail");
  });

  it("keeps intermediate reply text at its actual position around tool calls", () => {
    let message: ChatMessage = { id: "a", role: "assistant", content: "", timestamp: 1 };
    message = applyRuntimeEvent(message, { event_type: "stream", response_id: "0", text: "先检查。" });
    message = applyRuntimeEvent(message, {
      event_type: "response_completed",
      response_id: "0",
      text: "先检查。",
    });
    message = applyRuntimeEvent(message, {
      event_type: "tool_started",
      tool_use_id: "t1",
      tool_name: "Read",
    });
    message = applyRuntimeEvent(message, {
      event_type: "tool_completed",
      tool_use_id: "t1",
      tool_name: "Read",
      output: "file content",
    });
    message = applyRuntimeEvent(message, { event_type: "stream", response_id: "1", text: "检查完成。" });
    expect(message.timeline?.map((entry) => entry.kind)).toEqual(["text", "tool", "text"]);
    expect(message.timeline?.map((entry) => entry.text)).toEqual(["先检查。", "file content", "检查完成。"]);
    expect(message.content).toBe("先检查。\n\n检查完成。");
  });

  it("marks active work cancelled instead of showing it as successful", () => {
    const message: ChatMessage = {
      id: "a",
      role: "assistant",
      content: "",
      timestamp: 1,
      process: [{ id: "t", kind: "tool", name: "Bash", text: "", status: "running" }],
    };
    expect(finishMessage(message, true).process?.[0].status).toBe("cancelled");
  });
});
