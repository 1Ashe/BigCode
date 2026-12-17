import { existsSync, readdirSync, statSync, appendFileSync, mkdirSync } from "node:fs";
import { join, dirname } from "node:path";
import { randomUUID } from "node:crypto";
import type { Message, AssistantMessage, JsonObject } from "@earendil-works/pi-ai";
import type { Config, Mode } from "./config.js";
import type { Connection } from "./model.js";
import { optional, readJson, save, atomic, slug, hash } from "./files.js";

export interface Snapshot {
  session_id: string;
  cwd: string;
  model?: string;
  updated_at: number;
  message_count: number;
  task_list_id?: string;
  team_name?: string;
  team_role?: "lead" | "teammate";
  original_task_list_id?: string;
  permission_mode?: Mode;
  loaded_skills?: string[];
  version?: number;
  compact_auto_failures?: number;
  plan_state?: { active?: boolean; approved_plan?: string; pre_plan_permission_mode?: Mode };
  active_tree?: string;
}
const snapshot = (state: string, id: string) => join(state, "sessions", id + ".json");
const log = (state: string, id: string) => join(state, "transcripts", id + ".jsonl");
export function lookup(state: string, id: string): Snapshot {
  if (!/^[a-zA-Z0-9_-]+$/.test(id)) throw Error("Invalid session id");
  const file = log(state, id);
  if (!existsSync(file)) throw Error("Missing transcript " + id);
  const meta = snapshot(state, id);
  const fallback: Snapshot = {
    session_id: id,
    cwd: "",
    message_count: 0,
    updated_at: statSync(file).mtimeMs / 1000,
  };
  if (existsSync(meta)) return { ...readJson<Snapshot>(meta, fallback), session_id: id };
  // The first turn can be interrupted before its snapshot reaches disk.
  for (const line of optional(file).split("\n")) {
    let row;
    try {
      row = JSON.parse(line);
    } catch {
      continue;
    }
    if (row?.message?.role || Array.isArray(row?.checkpoint)) {
      fallback.version = 3;
      fallback.message_count = row.checkpoint?.length ?? fallback.message_count + 1;
    } else if (row?.type === "metadata" && row.payload) {
      const p = row.payload;
      for (const key of ["cwd", "model", "task_list_id"] as const)
        if (typeof p[key] === "string") fallback[key] = p[key];
      if (typeof p.permission_mode === "string") fallback.permission_mode = p.permission_mode;
      if (Array.isArray(p.loaded_skills))
        fallback.loaded_skills = p.loaded_skills.filter((v: unknown) => typeof v === "string");
    } else if (["UserMessage", "AssistantMessage"].includes(row?.message_class)) fallback.message_count++;
  }
  return fallback;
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
  return completeMessages(messages);
}
export function completeMessages(messages: Message[]): Message[] {
  const pending = new Set<string>();
  const restored: Message[] = [];
  let complete = 0;
  for (const m of messages) {
    if (m.role === "system" || (m.role === "assistant" && ["aborted", "error"].includes(m.stopReason)))
      continue;
    if (m.role !== "toolResult" && pending.size) {
      restored.length = complete;
      pending.clear();
    }
    if (m.role === "assistant") for (const b of m.content) if (b.type === "toolCall") pending.add(b.id);
    if (m.role === "toolResult" && !pending.delete(m.toolCallId)) continue;
    restored.push(m);
    if (!pending.size) complete = restored.length;
  }
  return restored.slice(0, complete);
}
export class History {
  readonly file: string;
  readonly id: string;
  constructor(
    readonly config: Config,
    resume?: Snapshot,
    workerId?: string,
  ) {
    this.id =
      resume?.version === 3 ? resume.session_id : (workerId ?? "session_" + randomUUID().replaceAll("-", ""));
    if (!/^[\w-]+$/.test(this.id)) throw Error("Invalid session");
    this.file = log(config.state, this.id);
    this.resumed = resume?.version === 3;
  }
  private resumed = false;
  private prepareAppend() {
    if (!this.resumed) return;
    this.resumed = false;
    const raw = optional(this.file);
    const last = raw.trimEnd().split("\n").at(-1);
    if (!last) return;
    try {
      JSON.parse(last);
    } catch {
      atomic(this.file + "." + randomUUID() + ".partial", last);
      atomic(this.file, raw.slice(0, raw.trimEnd().lastIndexOf("\n") + 1));
      return;
    }
    if (!raw.endsWith("\n")) appendFileSync(this.file, "\n");
  }
  append(message: Message) {
    if (message.role === "system") return;
    this.prepareAppend();
    mkdirSync(dirname(this.file), { recursive: true });
    appendFileSync(this.file, JSON.stringify({ message }) + "\n", { mode: 0o600 });
  }
  replace(messages: Message[]) {
    const checkpoint = messages.filter((m) => m.role !== "system");
    this.prepareAppend();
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
    const path = join(
      this.config.state,
      "tool-results",
      this.id,
      slug(id).slice(0, 40) + "-" + hash(output).slice(0, 24) + ".txt",
    );
    if (!existsSync(path)) atomic(path, output);
    return (
      output.slice(0, Math.floor(limit * 0.7)) +
      "\n[Full output: " +
      path +
      "]\n" +
      output.slice(-Math.ceil(limit * 0.3))
    );
  }
}
