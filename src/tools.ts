import { z } from "zod";
import type { AgentTool, AgentToolUpdateCallback } from "@earendil-works/pi-agent-core";
import type { Config, Mode } from "./config.js";
import { basename, join, resolve, relative } from "node:path";
import picomatch from "picomatch";
import { canonical, inside } from "./files.js";

export type Params = Record<string, unknown>;
export type Kind = "read" | "write" | "state" | "network" | "bash" | "agent" | "mcp" | "control";
export interface Tool extends AgentTool<object> {
  kind: Kind;
}
export type Emit = (event: string, data?: Params) => void;
export type Ask = (question: string, signal?: AbortSignal) => Promise<string>;
export const str = z.string().min(1);
export function result(output: unknown) {
  return {
    content: [{ type: "text" as const, text: typeof output === "string" ? output : JSON.stringify(output) }],
    details: undefined,
  };
}
export function tool<S extends z.ZodObject>(
  name: string,
  kind: Kind,
  description: string,
  schema: S,
  run: (args: z.output<S>, signal?: AbortSignal, update?: AgentToolUpdateCallback) => unknown,
): Tool {
  const { $schema: _, ...parameters } = z.toJSONSchema(schema, { target: "draft-7", io: "input" });
  return {
    name,
    label: name,
    kind,
    description,
    parameters,
    execute: async (_, args, signal, update) => {
      signal?.throwIfAborted();
      return result(await run(schema.parse(args), signal, update));
    },
  };
}
export const sensitive = (path: string) =>
  /^(\.env(\..*)?|\.npmrc|\.pypirc|\.netrc|id_rsa|id_dsa|id_ecdsa|id_ed25519|credentials|.*\.pem)$/i.test(
    basename(path),
  );
export function matches(pattern: string, value: string) {
  return picomatch.isMatch(value.replaceAll("\\", "/"), pattern.replaceAll("\\", "/"), {
    dot: true,
    nonegate: true,
    nocase: process.platform === "win32",
  });
}
export class Policy {
  mode: Mode;
  cwd: string;
  plan: string;
  teamLead = false;
  onRequest?: (name: string, args: Params, signal?: AbortSignal) => Promise<void>;
  sandboxed?: (command: string) => boolean;
  readonly artifacts: string;
  constructor(
    readonly config: Config,
    readonly id: string,
    readonly ask: Ask | undefined,
    readonly emit: Emit,
  ) {
    this.cwd = config.cwd;
    this.mode = config.settings.permissions.mode;
    this.plan = resolve(this.cwd, config.settings.plan.default_dir, id + ".md");
    this.artifacts = join(config.state, "tool-results", id);
  }
  path(raw: string) {
    return canonical(resolve(this.cwd, raw));
  }
  inWorkspace(path: string) {
    return [this.cwd, ...this.config.workspace].some((root) => inside(root, path));
  }
  fileAllowed(path: string, toolName: string) {
    return (
      !sensitive(path) &&
      !this.rule("deny", toolName, path) &&
      !this.rule("deny", toolName, relative(this.cwd, path)) &&
      !this.config.settings.sandbox.filesystem.deny_read.some((s) => inside(this.path(s), path))
    );
  }
  rule(kind: "allow" | "deny" | "ask", name: string, value: string) {
    const p = this.config.settings.permissions;
    return [...p[kind], ...p[("always_" + kind) as "always_ask" | "always_allow" | "always_deny"]].some(
      (r) => {
        const match = typeof r === "string" ? /^([^()]+)(?:\((.*)\))?$/.exec(r.trim()) : null;
        const tool = typeof r === "string" ? match?.[1]?.trim() : (r.tool_name ?? r.tool ?? "*");
        const pattern = typeof r === "string" ? match?.[2] : r.pattern;
        if (tool !== "*" && tool !== name) return false;
        if (pattern == null) return true;
        return matches(pattern, value) || pattern === "*";
      },
    );
  }
  async authorize(t: Tool, id: string, args: Params, signal?: AbortSignal) {
    const { kind, name } = t;
    const file = ["Glob", "Grep", "Read", "Write", "Edit"].includes(name)
      ? String(args.file_path ?? args.path ?? ".")
      : undefined;
    const path = file !== undefined ? this.path(file) : undefined;
    const target = path ?? String(args.command ?? args.url ?? args.query ?? "");
    const p = this.config.settings.permissions;
    if (this.rule("deny", name, target) || (file && this.rule("deny", name, file)))
      throw Error("Denied by permission rule");
    if (path && (!this.fileAllowed(path, name) || sensitive(file!))) throw Error("Restricted path");
    const write = kind === "write";
    if (
      write &&
      path &&
      (/^\/(bin|sbin|etc|usr|var|dev|proc|boot|sys)(\/|$)/.test(path) ||
        /^[a-z]:\\(windows|program files)(\\|$)/i.test(path) ||
        this.config.settings.sandbox.filesystem.deny_write.some((s) => inside(this.path(s), path)))
    )
      throw Error("Protected path");
    if (kind === "bash") {
      if (/(^|[\s;&|])(su|sudo)(\s|$)|\brm\s+-\w*r\w*f\w*\s+(\/|~|\$HOME)(\s|$)/i.test(target))
        throw Error("Dangerous command denied");
      if (this.teamLead && /\bgit\b.*\b(add|commit|config|push)\b/.test(target))
        throw Error("Team lead cannot modify shared Git state");
    }
    const planFile = write && path === this.plan && canonical(this.plan) === this.plan;
    if (
      this.mode === "plan" &&
      !planFile &&
      !(
        ["read", "control"].includes(kind) ||
        ["TaskGet", "TaskList", "SkillLoad", "Tool_Search"].includes(name)
      )
    )
      throw Error("Plan mode permits only inspection and editing " + this.plan);
    if (kind === "control") return;
    const outside = path && !this.inWorkspace(path) && !(name === "Read" && inside(this.artifacts, path));
    if (outside && this.mode === "plan" && !planFile) throw Error("Outside workspace");
    const explicit = this.rule("ask", name, target) || (!!file && this.rule("ask", name, file));
    const allowed =
      (kind === "bash" && !!this.sandboxed?.(target)) ||
      this.rule("allow", name, target) ||
      (!!file && this.rule("allow", name, file)) ||
      ["auto", "bypassPermissions"].includes(this.mode) ||
      kind === "read" ||
      kind === "state" ||
      (write && this.mode === "acceptEdits") ||
      planFile;
    if (!explicit && (!outside || planFile) && allowed && !args.dangerously_disable_sandbox) return;
    const summary = name + " " + JSON.stringify(args);
    const meta = { tool_name: name, tool_use_id: id };
    this.emit("permission_requested", { ...meta, summary });
    await this.onRequest?.(name, args, signal);
    const interactive = this.ask && this.mode !== "dontAsk" && !p.should_avoid_permission_prompts;
    const approved = !!interactive && /^y(es)?$/i.test((await this.ask!(summary + " [y/N] ", signal)).trim());
    this.emit("permission_resolved", { ...meta, approved, source: interactive ? "user" : "non_interactive" });
    if (file && this.path(file) !== path) throw Error("Path changed during approval");
    if (!approved) throw Error("Permission denied for " + name);
  }
}
