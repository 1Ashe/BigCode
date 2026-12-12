import { existsSync, readdirSync, statSync, appendFileSync, mkdirSync } from "node:fs";
import { join, dirname } from "node:path";
import { randomUUID } from "node:crypto";
import type { Message, AssistantMessage, JsonObject } from "@earendil-works/pi-ai";
import type { Config, Mode } from "./config.js";
import type { Connection } from "./model.js";
import { optional, readJson, save, atomic, slug } from "./files.js";

export interface Snapshot {
  session_id: string;
  cwd: string;
  model?: string;
  updated_at: number;
  message_count: number;
  task_list_id?: string;
  permission_mode?: Mode;
  loaded_skills?: string[];
  version?: number;
  plan?: string;
  active_tree?: string;
}
const snapshot = (state: string, id: string) => join(state, "sessions", id + ".json");
const log = (state: string, id: string) => join(state, "transcripts", id + ".jsonl");
export function lookup(state: string, id: string): Snapshot {
  if (!/^[a-zA-Z0-9_-]+$/.test(id)) throw Error("Invalid session id");
  const file = log(state, id);
  if (!existsSync(file)) throw Error("Missing transcript " + id);
  return {
    ...readJson<Snapshot>(snapshot(state, id), {
      session_id: id,
      cwd: "",
      message_count: 0,
      updated_at: statSync(file).mtimeMs / 1000,
    }),
    session_id: id,
  };
}
export function sessions(state: string) {
  const dir = join(state, "transcripts");
  return (existsSync(dir) ? readdirSync(dir) : [])
    .filter((x) => /^[\w-]+\.jsonl$/.test(x))
    .map((x) => lookup(state, x.slice(0, -6)))
    .sort((a, b) => b.updated_at - a.updated_at);
}
interface LegacyBlock {
  type: string;
  text?: string;
  content?: unknown;
  name?: string;
  id?: string;
  input?: JsonObject;
  tool_use_id?: string;
  is_error?: boolean;
  thinking?: string;
  signature?: string;
}
interface Row {
  uuid?: string;
  compact_type?: string;
  summary?: string;
  covered_message_ids?: string[];
  superseded_record_ids?: string[];
  cleared_tool_use_ids?: string[];
  checkpoint?: Message[];
  message?: Message;
  reset?: boolean;
  message_class?: string;
  content?: LegacyBlock[];
  timestamp?: number;
}
export function replay(state: string, id: string, connection: Connection) {
  lookup(state, id);
  const messages: Message[] = [];
  const names = new Map<string, string>();
  const rows = optional(log(state, id)).trimEnd().split("\n");
  const parsed: Row[] = [];
  for (const [n, line] of rows.entries()) {
    if (!line.trim()) continue;
    let row: Row;
    try {
      row = JSON.parse(line);
    } catch {
      if (n === rows.length - 1) break;
      throw Error("Invalid transcript line " + (n + 1));
    }
    parsed.push(row);
  }
  // Python stores compaction as records referring back to original message UUIDs.
  const records = parsed.filter((r) => r.message_class === "CompactRecordMessage");
  const superseded = new Set(records.flatMap((r) => r.superseded_record_ids ?? []));
  const hidden = new Set<string>(),
    cleared = new Set<string>(),
    summaries = new Map<string, string>();
  for (const record of records) {
    if (record.uuid && superseded.has(record.uuid)) continue;
    if (record.compact_type === "time_micro") {
      record.cleared_tool_use_ids?.forEach((id) => cleared.add(id));
      continue;
    }
    const covered = new Set(record.covered_message_ids);
    for (const id of covered) hidden.add(id);
    const first = parsed.find((r) => r.uuid && covered.has(r.uuid));
    if (first?.uuid && record.summary) summaries.set(first.uuid, record.summary);
  }
  for (const row of parsed) {
    if (row.checkpoint) {
      messages.length = 0;
      messages.push(...row.checkpoint);
      continue;
    }
    const summary =
      row.message_class === "ContextSummaryMessage" ? row.summary : row.uuid && summaries.get(row.uuid);
    if (summary)
      messages.push({
        role: "user",
        content: "[Earlier conversation summary]\n" + summary,
        timestamp: (row.timestamp ?? 0) * 1000,
      });
    if (row.uuid && hidden.has(row.uuid)) continue;
    if (row.reset) messages.length = 0;
    if (row.message?.role) {
      messages.push(row.message);
      continue;
    }
    if (!Array.isArray(row.content)) continue;
    const timestamp = (row.timestamp ?? 0) * 1000;
    if (row.message_class === "UserMessage") {
      for (const b of row.content) {
        if (b.type === "text" && b.text) messages.push({ role: "user", content: b.text, timestamp });
        if (b.type === "tool_result" && b.tool_use_id)
          messages.push({
            role: "toolResult",
            toolCallId: b.tool_use_id,
            toolName: names.get(b.tool_use_id) ?? "unknown",
            isError: !!b.is_error,
            content: [
              {
                type: "text",
                text: cleared.has(b.tool_use_id)
                  ? "[Archived result]"
                  : typeof b.content === "string"
                    ? b.content
                    : JSON.stringify(b.content ?? ""),
              },
            ],
            timestamp,
          });
      }
    } else if (row.message_class === "AssistantMessage") {
      const content: AssistantMessage["content"] = [];
      for (const b of row.content) {
        if (b.type === "text" && b.text) content.push({ type: "text", text: b.text });
        if (b.type === "thinking" && b.thinking)
          content.push({ type: "thinking", thinking: b.thinking, thinkingSignature: b.signature });
        if (b.type === "tool_use" && b.id && b.name) {
          names.set(b.id, b.name);
          content.push({ type: "toolCall", id: b.id, name: b.name, arguments: b.input ?? {} });
        }
      }
      const { api, provider, id: model } = connection.model;
      if (content.length)
        messages.push({
          role: "assistant",
          api,
          provider,
          model,
          content,
          timestamp,
          stopReason: content.some((b) => b.type === "toolCall") ? "toolUse" : "stop",
          usage: {
            input: 0,
            output: 0,
            cacheRead: 0,
            cacheWrite: 0,
            totalTokens: 0,
            cost: { input: 0, output: 0, cacheRead: 0, cacheWrite: 0, total: 0 },
          },
        });
    }
  }
  const pending = new Set<string>();
  let complete = 0;
  for (const [i, m] of messages.entries()) {
    if (m.role === "assistant") for (const b of m.content) if (b.type === "toolCall") pending.add(b.id);
    if (m.role === "toolResult") pending.delete(m.toolCallId);
    if (pending.size === 0) complete = i + 1;
  }
  return messages
    .slice(0, complete)
    .filter(
      (m) => m.role !== "system" && !(m.role === "assistant" && ["aborted", "error"].includes(m.stopReason)),
    );
}
export class History {
  readonly file: string;
  readonly id: string;
  constructor(
    readonly config: Config,
    resume?: Snapshot,
  ) {
    this.id = resume?.version === 3 ? resume.session_id : "session_" + randomUUID().replaceAll("-", "");
    if (!/^[\w-]+$/.test(this.id)) throw Error("Invalid session");
    this.file = log(config.state, this.id);
  }
  append(message: Message) {
    if (message.role === "system") return;
    mkdirSync(dirname(this.file), { recursive: true });
    appendFileSync(this.file, JSON.stringify({ message }) + "\n", { mode: 0o600 });
  }
  replace(messages: Message[]) {
    const checkpoint = messages.filter((m) => m.role !== "system");
    mkdirSync(dirname(this.file), { recursive: true });
    appendFileSync(this.file, JSON.stringify({ checkpoint }) + "\n", { mode: 0o600 });
  }
  save(data: Omit<Snapshot, "session_id" | "updated_at">) {
    save(snapshot(this.config.state, this.id), {
      ...data,
      version: 3,
      session_id: this.id,
      updated_at: Date.now() / 1000,
      transcript_path: this.file,
      repo_root: this.config.repo,
    });
  }
  budget(id: string, output: string, limit = 24000) {
    if (output.length <= limit) return output;
    const path = join(this.config.state, "tool-results", this.id, slug(id) + "-" + randomUUID() + ".txt");
    atomic(path, output);
    return (
      output.slice(0, Math.floor(limit * 0.7)) +
      "\n[Full output: " +
      path +
      "]\n" +
      output.slice(-Math.ceil(limit * 0.3))
    );
  }
}
