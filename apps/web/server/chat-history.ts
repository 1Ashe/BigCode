import type { Message } from "@earendil-works/pi-ai";
import { textOf } from "@bigcode/core";
import { safePreview, computeMetrics, contextBreakdown, type TokenUsage } from "@bigcode/runtime";

// Before metrics snapshots were introduced, Pi already stored per-response usage.
// Recover the last user turn without running tools or changing the transcript.
export function historyMetrics(transcript: Message[], activeMessages: Message[], window?: number) {
  const turn = transcript.slice(transcript.findLastIndex((message) => message.role === "user") + 1);
  const replies = turn.filter((message) => message.role === "assistant");
  const last = replies.at(-1);
  if (!last) return;
  const usage: TokenUsage = { input: 0, output: 0, cacheRead: 0, cacheWrite: 0, totalTokens: 0 };
  for (const reply of replies) {
    for (const key of Object.keys(usage) as (keyof TokenUsage)[]) usage[key] += reply.usage?.[key] ?? 0;
  }
  const duration = last.durationMs ?? 0;
  const context = window ? contextBreakdown(activeMessages, [], window) : null;
  // System prompts and tool schemas are not persisted with historical messages.
  if (context) context.breakdown = context.breakdown.filter((item) => item.id === "messages");
  return {
    ...computeMetrics({
      usage,
      requestUsage: last.usage ?? { ...usage, input: 0, output: 0, cacheRead: 0, cacheWrite: 0 },
      generationMs: duration,
      durationMs: duration,
      requestCount: replies.length,
      context,
    }),
    tpsEstimated: true,
    historyOnly: true,
  };
}

interface Entry {
  id: string;
  kind: "thinking" | "tool";
  name?: string;
  text: string;
  status: "done" | "error" | "cancelled";
  args?: unknown;
}
interface ResponseTextEntry {
  id: string;
  kind: "text";
  text: string;
}
type TimelineEntry = Entry | ResponseTextEntry;
export interface HistoryMessage {
  id: string;
  role: "user" | "assistant";
  content: string;
  timestamp: number;
  process?: Entry[];
  timeline?: TimelineEntry[];
  failed?: boolean;
}

export function projectChatHistory(sessionId: string, transcript: Message[]): HistoryMessage[] {
  const messages: HistoryMessage[] = [];
  const tools = new Map<string, Entry>();
  let assistant: HistoryMessage | undefined;
  for (const [index, message] of transcript.entries()) {
    if (message.role === "user") {
      const content = textOf(message);
      if (content.trim())
        messages.push({ id: `${sessionId}:${index}`, role: "user", content, timestamp: message.timestamp });
      assistant = undefined;
    } else if (message.role === "assistant") {
      if (!assistant) {
        assistant = {
          id: `${sessionId}:${index}`,
          role: "assistant",
          content: "",
          timestamp: message.timestamp,
          process: [],
          timeline: [],
        };
        messages.push(assistant);
      }
      assistant.timestamp = message.timestamp;
      assistant.failed = message.stopReason === "error" || undefined;
      for (const [partIndex, part] of message.content.entries()) {
        if (part.type === "text" && part.text) {
          assistant.content += (assistant.content ? "\n\n" : "") + part.text;
          assistant.timeline!.push({ id: `response:${index}/${partIndex}`, kind: "text", text: part.text });
        } else if (part.type === "thinking" && !part.redacted && part.thinking) {
          const entry: Entry = {
            id: `thinking:${index}/${partIndex}`,
            kind: "thinking",
            text: part.thinking,
            status: "done",
          };
          assistant.process!.push(entry);
          assistant.timeline!.push(entry);
        } else if (part.type === "toolCall") {
          const entry: Entry = {
            id: "tool:" + part.id,
            kind: "tool",
            name: part.name,
            text: "",
            status: "done",
            args: safePreview(part.arguments),
          };
          assistant.process!.push(entry);
          assistant.timeline!.push(entry);
          tools.set(part.id, entry);
        }
      }
      if (message.stopReason === "aborted") {
        for (const entry of assistant.process ?? []) if (entry.status === "done") entry.status = "cancelled";
        if (!assistant.content) assistant.content = "已停止生成。";
      }
      if (message.stopReason === "error" && !assistant.content)
        assistant.content = "该次回复未完成，请重试。";
    } else if (message.role === "toolResult") {
      const entry = tools.get(message.toolCallId);
      if (entry) {
        entry.status = message.isError ? "error" : "done";
        entry.text = safePreview(textOf(message));
      }
    }
  }
  return messages.filter((message) => message.content.trim() || message.process?.length);
}
