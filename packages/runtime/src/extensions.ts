import { existsSync } from "node:fs";
import { dirname } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import { parse } from "yaml";
import glob from "fast-glob";
import { z } from "zod";
import { hook, server, modes, type Config } from "@bigcode/core";
import { confined, read, readJson } from "@bigcode/core";
import { tool, str, sensitive, matches, result, type Policy, type Params, type Tool } from "@bigcode/core";
import { runProcess, shellCommand } from "@bigcode/core";
import type { Connection } from "@bigcode/core";

const list = z.union([str, str.array()]).transform((x) => (typeof x === "string" ? x.split(/,\s*/) : x));
const metadata = z.object({
  permissionMode: z.enum(modes).optional(),
  isolation: z.enum(["", "worktree"]).optional(),
  mode: z.enum(["inline", "fork"]).default("inline"),
  context: z.enum(["full", "recent", "none"]).default("full"),
  allowedTools: list.optional(),
  name: str.optional(),
  description: z.string().default(""),
  model: str.optional(),
  tools: list.optional(),
  disallowedTools: list.optional(),
  maxTurns: z.int().positive().default(50),
  background: z.boolean().optional(),
  "disable-model-invocation": z.boolean().optional(),
  "user-invocable": z.boolean().optional(),
});
export interface Document extends z.output<typeof metadata> {
  file: string;
  body: string;
  name: string;
}
const pluginEntry = z.object({ name: str.optional(), path: str, enabled: z.boolean().default(true) });
const manifest = z.object({
  name: str.optional(),
  enabled: z.boolean().default(true),
  skills: pluginEntry.array().default([]),
  agents: pluginEntry.array().default([]),
  hooks: hook.array().default([]),
  mcpServers: z.record(str, server).default({}),
});
function load(file: string, docs: Map<string, Document>, alias?: string) {
  const raw = read(file);
  const header = /^---\r?\n([\s\S]*?)\r?\n---(?:\r?\n|$)/.exec(raw);
  const meta = metadata.parse(header ? parse(header[1]) : {});
  const name = alias ?? meta.name;
  if (!name) throw Error("Missing name in " + file);
  docs.set(name, { ...meta, name, file, body: raw.slice(header?.[0].length ?? 0).trim() });
}
export class Extensions {
  skills = new Map<string, Document>();
  agents = new Map<string, Document>();
  plugins: string[] = [];
  active = new Set<string>();
  dynamic = new Map<string, Tool>();
  hooks: Config["hooks"] = [];
  servers: Config["servers"] = {};
  constructor(readonly config: Config) {
    this.reload();
  }
  reload() {
    const skills = new Map<string, Document>(),
      agents = new Map<string, Document>();
    const plugins = new Map<string, { root: string; data: z.output<typeof manifest> }>();
    const hooks = [...this.config.hooks],
      servers = { ...this.config.servers };
    for (const root of [fileURLToPath(new URL("../resources", import.meta.url)), ...this.config.roots]) {
      if (!existsSync(root)) continue;
      const find = (pattern: string) =>
        glob
          .sync(pattern, { cwd: root, followSymbolicLinks: false, dot: true, onlyFiles: true })
          .sort()
          .map((f) => confined(root, f));
      for (const file of find("skills/**/SKILL.md")) load(file, skills);
      for (const file of find("agents/**/*.md")) load(file, agents);
      for (const file of find("plugin/*/{.bigcode-plugin,.codex-plugin}/plugin.json")) {
        const data = manifest.parse(readJson(file, {}));
        const folder = dirname(dirname(file));
        if (data.enabled) plugins.set(data.name ?? folder.split(/[\\/]/).pop()!, { root: folder, data });
      }
    }
    for (const [name, { root, data }] of plugins) {
      for (const entry of data.skills)
        if (entry.enabled) load(confined(root, entry.path), skills, entry.name);
      for (const entry of data.agents)
        if (entry.enabled) load(confined(root, entry.path), agents, entry.name);
      hooks.push(...data.hooks);
      for (const [key, s] of Object.entries(data.mcpServers)) servers[name + "." + key] = s;
    }
    if (!this.config.settings.enable_verification_agent) agents.delete("Verification");
    this.plugins = [...plugins.keys()];
    this.skills = skills;
    this.agents = agents;
    this.hooks = hooks;
    this.servers = servers;
    this.dynamic.clear();
    for (const name of this.active) if (skills.has(name)) this.loadTools(skills.get(name)!);
  }
  activate(name: string, manual = false) {
    const doc = this.skills.get(name);
    if (!doc || (manual ? doc["user-invocable"] === false : doc["disable-model-invocation"]))
      throw Error("Unavailable skill " + name);
    this.loadTools(doc);
    this.active.add(name);
    return doc.body;
  }
  restore(name: string) {
    const doc = this.skills.get(name);
    if (doc) {
      this.loadTools(doc);
      this.active.add(name);
    }
  }
  clear() {
    this.active.clear();
    this.dynamic.clear();
  }
  private loadTools(doc: Document) {
    const folder = dirname(doc.file);
    const manifest = confined(folder, "tool.json");
    if (!existsSync(manifest)) return;
    const raw = readJson<unknown>(manifest, []);
    const schema = z.record(z.string(), z.unknown());
    const specs = z
      .array(
        z.object({
          name: z.string().regex(/^[\w-]+$/),
          description: str.optional(),
          parameters: schema.optional(),
          input_schema: schema.optional(),
        }),
      )
      .parse(Array.isArray(raw) ? raw : [raw]);
    for (const spec of specs) {
      const name = spec.name;
      const script = ["mjs", "js", "ts"]
        .map((ext) => confined(folder, "references/" + name + "." + ext))
        .find((f) => existsSync(f));
      if (!script) continue;
      this.dynamic.set(name, {
        name,
        label: name,
        kind: "agent",
        description: spec.description ?? "Tool provided by " + doc.name,
        parameters: spec.parameters ?? spec.input_schema ?? { type: "object" },
        execute: async (_, args, signal) => {
          const module = await import(pathToFileURL(script).href);
          if (typeof module.execute !== "function") throw Error("Missing execute export for " + name);
          return result({ skill: doc.name, tool: name, result: await module.execute(args, signal) });
        },
      });
    }
  }
  tools() {
    return [
      tool(
        "SkillLoad",
        "state",
        "Activate a skill by name.",
        z.object({ name: str, max_chars: z.int().positive().max(60000).optional() }),
        (a) => this.activate(a.name).slice(0, a.max_chars ?? 60000),
      ),
      tool(
        "SkillResourceRead",
        "read",
        "Read a resource within a loaded skill directory.",
        z.object({ name: str, resource_path: str }),
        (a) => {
          const doc = this.skills.get(a.name);
          if (!doc || !this.active.has(a.name)) throw Error("Activate the skill first");
          const path = confined(dirname(doc.file), a.resource_path);
          if (sensitive(path)) throw Error("Restricted file");
          return read(path);
        },
      ),
    ];
  }
}
function condition(expr: string, fields: Record<string, string>) {
  if (expr.includes("&&") && expr.includes("||")) throw Error("Mixed hook operators");
  const tests = expr.split(/&&|\|\|/).map((part) => {
    const match = /^\s*([\w.]+)\s*(==|!=|=~|~=)\s*(.*?)\s*$/.exec(part);
    if (!match) throw Error("Invalid hook condition " + expr);
    const [, key, op, raw] = match;
    const value = fields[key] ?? "",
      expected = raw.replace(/^"(.*)"$/, "$1");
    switch (op) {
      case "==":
        return value === expected;
      case "!=":
        return value !== expected;
      case "=~":
        return new RegExp(expected.replace(/^\/(.*)\/$/, "$1")).test(value);
      default:
        return matches(expected, value);
    }
  });
  return expr.includes("||") ? tests.some(Boolean) : tests.every(Boolean);
}
export class Hooks {
  prompts = new Set<string>();
  private used = new Set<Config["hooks"][number]>();
  private pending = new Set<Promise<void>>();
  constructor(
    readonly ext: Extensions,
    readonly policy: Policy,
    readonly connection: Connection,
  ) {}
  async fire(event: string, tool = "", args: Params = {}, message = "", signal?: AbortSignal) {
    const fields: Record<string, string> = { event, tool };
    const env: Record<string, string> = {
      EVENT: event,
      TOOL_NAME: tool,
      FILE_PATH: String(args.file_path ?? ""),
      MESSAGE: message,
      ERROR: event === "error" ? message : "",
    };
    for (const [k, v] of Object.entries(args)) {
      fields["args." + k] = String(v);
      env["TOOL_ARGS_" + k] = String(v);
    }
    const expand = (s: string) =>
      s.replace(
        /\$(EVENT|TOOL_NAME|FILE_PATH|MESSAGE|ERROR|TOOL_ARGS\.\w+)/g,
        (_, k: string) => env[k.replace(".", "_")] ?? "",
      );
    for (const h of this.ext.hooks) {
      if (h.event !== event || (h.once && this.used.has(h)) || (h.if && !condition(h.if, fields))) continue;
      this.used.add(h);
      const perform = async () => {
        const a = h.action;
        const deadline = AbortSignal.timeout(a.timeout * 1000);
        const cancel = signal ? AbortSignal.any([signal, deadline]) : deadline;
        let output = "";
        switch (a.type) {
          case "prompt":
            output = expand(a.message ?? "");
            if (!h.reject) this.prompts.add(output);
            break;
          case "command": {
            // Keep event data in the environment, never interpolate it as shell syntax.
            const cmd = (a.command ?? "").replace(
              /\$TOOL_ARGS\.(\w+)/g,
              (_, key: string) => "$TOOL_ARGS_" + key,
            );
            output = await runProcess(
              shellCommand(this.policy, cmd),
              this.policy.cwd,
              a.timeout,
              cancel,
              undefined,
              { ...process.env, ...env },
            );
            break;
          }
          case "http": {
            const res = await fetch(a.url!, {
              method: a.method,
              headers: a.headers,
              body: a.body ? expand(a.body) : undefined,
              signal: cancel,
            });
            if (!res.ok) throw Error("Hook HTTP " + res.status);
            output = await res.text();
            break;
          }
          case "agent":
            output = await this.connection.complete(expand(a.prompt ?? ""), cancel);
            break;
        }
        if (h.reject && event === "pre_tool_use") throw Error(output || "Rejected by hook " + h.id);
      };
      if (h.async && event !== "pre_tool_use") {
        const job = perform()
          .catch((e) => this.policy.emit("status", { status: "hook_error", metadata: { error: String(e) } }))
          .finally(() => this.pending.delete(job));
        this.pending.add(job);
      } else await perform();
    }
  }
  async drain() {
    await Promise.allSettled(this.pending);
  }
}
