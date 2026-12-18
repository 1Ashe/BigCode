import { existsSync, readdirSync, statSync, appendFileSync, mkdirSync } from "node:fs";
import { join, dirname } from "node:path";
import { randomUUID } from "node:crypto";
import type { Message } from "@earendil-works/pi-ai";
import type { Config, Mode } from "@bigcode/core";
import { optional, readJson, save, atomic, slug, hash } from "@bigcode/core";
import type { Metrics, ThinkingLevel } from "./telemetry.js";

export interface Snapshot {
  session_id: string;
  cwd: string;
  model?: string;
  thinking_level?: ThinkingLevel;
  metrics?: Metrics;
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
    }
  }
  return fallback;
}
export function sessions(state: string) {
  const dir = join(state, "transcripts");
  return (existsSync(dir) ? readdirSync(dir) : [])
    .filter((x) => /^[\w-]+\.jsonl$/.test(x))
    .map((x) => lookup(state, x.slice(0, -6)))
    .filter((snapshot) => snapshot.version === 3)
    .sort((a, b) => b.updated_at - a.updated_at);
}
interface Row {
  checkpoint?: Message[];
  message?: Message;
}
export function replay(state: string, id: string) {
  lookup(state, id);
  const messages: Message[] = [];
  const rows = optional(log(state, id)).trimEnd().split("\n");
  for (const [n, line] of rows.entries()) {
    if (!line.trim()) continue;
    let row: Row;
    try {
      row = JSON.parse(line);
    } catch {
      if (n === rows.length - 1) break;
      throw Error("Invalid transcript line " + (n + 1));
    }
    if (row.checkpoint) {
      messages.length = 0;
      messages.push(...row.checkpoint);
    } else if (row.message?.role) messages.push(row.message);
  }
  return completeMessages(messages);
}

/** Full append-only conversation for display, not a safe model replay context. */
export function displayHistory(state: string, id: string): Message[] {
  lookup(state, id);
  const messages: Message[] = [];
  const rows = optional(log(state, id)).trimEnd().split("\n");
  for (const [index, line] of rows.entries()) {
    if (!line.trim()) continue;
    let row: Row;
    try {
      row = JSON.parse(line);
    } catch {
      if (index === rows.length - 1) break;
      throw Error("Invalid transcript line " + (index + 1));
    }
    if (row.message?.role) messages.push(row.message);
  }
  return messages;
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
    this.id = resume ? resume.session_id : (workerId ?? "session_" + randomUUID().replaceAll("-", ""));
    if (!/^[\w-]+$/.test(this.id)) throw Error("Invalid session");
    this.file = log(config.state, this.id);
    this.resumed = !!resume;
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
