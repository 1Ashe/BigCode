import type { ChatMessage, MessageTimelineEntry, ProcessEntry, RuntimeEvent } from "./types";

function messageTimeline(message: ChatMessage): MessageTimelineEntry[] {
  if (message.timeline) return [...message.timeline];
  const timeline: MessageTimelineEntry[] = [...(message.process ?? [])];
  for (const [responseId, text] of Object.entries(message.responseParts ?? {}))
    timeline.push({ id: `response:${responseId}`, kind: "text", text });
  return timeline;
}

export function applyRuntimeEvent(message: ChatMessage, event: RuntimeEvent): ChatMessage {
  if (event.event_type === "stream" || event.event_type === "response_completed") {
    const responseId = event.response_id ?? "legacy";
    const parts = { ...(message.responseParts ?? {}) };
    parts[responseId] =
      event.event_type === "response_completed"
        ? String(event.text ?? "")
        : (parts[responseId] ?? "") + String(event.text ?? "");
    const timeline = messageTimeline(message);
    const id = `response:${responseId}`;
    const index = timeline.findIndex((entry) => entry.id === id && entry.kind === "text");
    const entry = { id, kind: "text" as const, text: parts[responseId] };
    if (index === -1) timeline.push(entry);
    else timeline[index] = entry;
    const content = timeline
      .filter((item) => item.kind === "text")
      .map((item) => item.text)
      .filter(Boolean)
      .join("\n\n");
    return { ...message, responseParts: parts, content, timeline };
  }

  const process = [...(message.process ?? [])];
  const timeline = messageTimeline(message);
  const update = (id: string, create: ProcessEntry, patch: (entry: ProcessEntry) => ProcessEntry) => {
    const index = process.findIndex((entry) => entry.id === id);
    const next = patch(index === -1 ? create : process[index]);
    if (index === -1) process.push(next);
    else process[index] = next;
    const timelineIndex = timeline.findIndex((entry) => entry.id === id && entry.kind !== "text");
    if (timelineIndex === -1) timeline.push(next);
    else timeline[timelineIndex] = next;
  };
  if (event.event_type.startsWith("thinking_") && event.thinking_id) {
    const id = "thinking:" + event.thinking_id;
    update(id, { id, kind: "thinking", text: "", status: "running" }, (entry) => ({
      ...entry,
      text:
        event.event_type === "thinking_delta"
          ? entry.text + String(event.text ?? "")
          : event.event_type === "thinking_end" && event.text
            ? String(event.text)
            : entry.text,
      status: event.event_type === "thinking_end" ? "done" : "running",
      durationMs: event.duration_ms ?? entry.durationMs,
    }));
    return { ...message, process, timeline };
  }
  if (event.event_type === "tool_started" && event.tool_use_id) {
    // A tool starts only after the preceding model thinking block is finished.
    for (const entry of process)
      if (entry.kind === "thinking" && entry.status === "running") entry.status = "done";
    for (const entry of timeline)
      if (entry.kind === "thinking" && entry.status === "running") entry.status = "done";
    const id = "tool:" + event.tool_use_id;
    update(id, { id, kind: "tool", name: event.tool_name, text: "", status: "running" }, (entry) => ({
      ...entry,
      args: event.args,
      status: "running",
    }));
    return { ...message, process, timeline };
  }
  if (event.event_type === "tool_completed" && event.tool_use_id) {
    const id = "tool:" + event.tool_use_id;
    update(id, { id, kind: "tool", name: event.tool_name, text: "", status: "running" }, (entry) => ({
      ...entry,
      status: event.is_error ? "error" : "done",
      text: event.output ?? entry.text,
      durationMs: event.duration_ms,
    }));
    return { ...message, process, timeline };
  }
  if (event.event_type === "metrics" && event.metrics) return { ...message, metrics: event.metrics };
  return message;
}

export function finishMessage(message: ChatMessage, cancelled = false): ChatMessage {
  const status = cancelled ? "cancelled" : message.failed ? "error" : "done";
  return {
    ...message,
    streaming: false,
    timestamp: Date.now(),
    process: message.process?.map((entry) =>
      entry.status === "running" ? { ...entry, status } : entry,
    ),
    timeline: message.timeline?.map((entry) =>
      entry.kind !== "text" && entry.status === "running" ? { ...entry, status } : entry,
    ),
  };
}
