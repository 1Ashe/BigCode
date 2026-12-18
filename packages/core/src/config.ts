import { homedir } from "node:os";
import { basename, dirname, join, resolve } from "node:path";
import { existsSync, realpathSync, statSync } from "node:fs";
import { z } from "zod";
import { hash, readJson, slug } from "./files.js";

export const modes = ["default", "acceptEdits", "plan", "dontAsk", "auto", "bypassPermissions"] as const;
export type Mode = (typeof modes)[number];
const strings = z.array(z.string()).default([]);
const headers = z.record(z.string(), z.string());
const thinkingLevels = z.array(z.enum(["minimal", "low", "medium", "high", "xhigh", "max"])).default([]);
const model = z.object({
  provider: z.string().optional(),
  id: z.string().optional(),
  model: z.string().optional(),
  max_tokens: z.number().int().positive().optional(),
  max_output_tokens: z.number().int().positive().optional(),
  context_window: z.number().int().positive().default(128000),
  temperature: z.number().optional(),
  auto_config: z.boolean().optional(),
  thinking: z.boolean().optional(),
  thinking_level: z.enum(["minimal", "low", "medium", "high", "xhigh", "max"]).optional(),
  thinking_levels: thinkingLevels,
  capabilities: z.record(z.string(), z.boolean()).default({}),
});
export const providerProtocols = ["anthropic", "openai", "openai-responses"] as const;
export type ProviderProtocol = (typeof providerProtocols)[number];
const provider = z.object({
  base_url: z.url({ protocol: /^https?$/ }),
  protocol: z.enum(providerProtocols).default("anthropic"),
  api_key: z.string().optional(),
  api_key_env: z
    .string()
    .regex(/^[a-zA-Z_]\w*$/)
    .nullish(),
  default_headers: headers.default({}),
  anthropic_version: z.string().optional(),
  models: z.record(z.string(), model).default({}),
});
const registry = z.object({
  providers: z.record(z.string(), provider).default({}),
  models: z.record(z.string(), model).default({}),
  default_model: z.string().optional(),
  defaults: z.object({ model: z.string().optional() }).optional(),
});
export function parseModelRegistry(value: unknown) {
  return registry.parse(value);
}
const rules = z
  .array(
    z.union([
      z.string(),
      z.object({
        tool: z.string().optional(),
        tool_name: z.string().optional(),
        pattern: z.string().nullish(),
      }),
    ]),
  )
  .default([]);
export const hook = z.object({
  id: z.string().optional(),
  event: z.string(),
  if: z.string().optional(),
  once: z.boolean().optional(),
  reject: z.boolean().optional(),
  async: z.boolean().optional(),
  action: z.object({
    type: z.enum(["prompt", "http", "command", "agent"]),
    message: z.string().optional(),
    command: z.string().optional(),
    url: z.string().optional(),
    headers: headers.optional(),
    method: z.string().default("POST"),
    body: z.string().optional(),
    prompt: z.string().optional(),
    timeout: z.number().positive().default(30),
  }),
});
export const server = z.object({
  timeout: z.number().positive().max(3600).optional(),
  enabled: z.boolean().default(true),
  command: z.string().optional(),
  args: strings,
  env: headers.optional(),
  url: z.string().optional(),
  headers: headers.optional(),
  transport: z.string().optional(),
  type: z.string().optional(),
});
const settingsSchema = z.object({
  web_search: z
    .object({
      mcp_tool: z.string().regex(/^mcp__[\w-]+__[\w-]+$/),
      query_parameter: z
        .string()
        .regex(/^[\w-]+$/)
        .default("query"),
    })
    .optional(),
  fork_enabled: z.boolean().default(false),
  teammate_mode: z.enum(["in-process", "tmux", "iterm2"]).default("in-process"),
  default_model: z.string().optional(),
  workspace_roots: strings,
  permissions: z
    .object({
      mode: z.enum(modes).default("default"),
      allow: rules,
      deny: rules,
      ask: rules,
      always_allow: rules,
      always_deny: rules,
      always_ask: rules,
      should_avoid_permission_prompts: z.boolean().default(false),
    })
    .prefault({}),
  tasks: z.object({ default_task_list_id: z.string().optional() }).optional(),
  plan: z.object({ default_dir: z.string().default(".bigcode/plans") }).prefault({}),
  sandbox: z
    .object({
      enabled: z.boolean().default(true),
      fail_if_unavailable: z.boolean().default(false),
      allow_unsandboxed_commands: z.boolean().default(true),
      auto_allow_bash_if_sandboxed: z.boolean().default(false),
      excluded_commands: strings,
      filesystem: z
        .object({ allow_write: strings, deny_write: strings, deny_read: strings, allow_read: strings })
        .prefault({}),
      network: z.object({ allowed_domains: strings, denied_domains: strings }).prefault({}),
    })
    .prefault({}),
  compact: z
    .object({
      summary_min_tokens: z.number().positive().default(4000),
      summary_output_ratio: z.number().positive().max(1).default(0.1),
      safety_margin_min_tokens: z.number().nonnegative().default(4000),
      safety_margin_max_tokens: z.number().positive().default(20000),
      safety_margin_ratio: z.number().positive().max(1).default(0.06),
      time_microcompact_enabled: z.boolean().default(true),
      time_microcompact_gap_minutes: z.number().positive().default(60),
      time_microcompact_keep_recent: z.int().positive().default(5),
      context_collapse_enabled: z.boolean().default(false),
      collapse_trigger_ratio: z.number().positive().max(1).default(0.85),
      auto_compact_enabled: z.boolean().default(true),
      snip_enabled: z.boolean().default(true),
      snip_trigger_ratio: z.number().positive().max(1).default(0.65),
      fast_trigger_ratio: z.number().positive().max(1).default(0.93),
      protected_tail_messages: z.number().int().positive().default(8),
      snip_target_ratio: z.number().positive().max(1).default(0.55),
      micro_trigger_ratio: z.number().positive().max(1).default(0.75),
      collapse_target_ratio: z.number().positive().max(1).default(0.7),
      auto_max_failures: z.int().positive().default(3),
      auto_min_keep_messages: z.int().positive().default(6),
      auto_keep_tokens: z.number().int().positive().default(40000),
      working_reserve_tokens: z.number().nonnegative().default(5000),
      summary_max_tokens: z.number().positive().default(20000),
    })
    .prefault({}),
  memory: z.object({ auto_extract: z.boolean().default(true) }).prefault({}),
  worktree: z
    .object({ symlink_directories: strings, symlinkDirectories: z.array(z.string()).optional() })
    .prefault({}),
  subagents: z.object({ enable_verification_agent: z.boolean().optional() }).optional(),
  enable_verification_agent: z.boolean().default(false),
  bigcode: z.object({ mcp: z.object({ enabled: z.boolean().optional() }).optional() }).optional(),
});
type Dict = Record<string, unknown>;
function object(value: unknown): value is Dict {
  return !!value && typeof value === "object" && !Array.isArray(value);
}
function merge(a: Dict, b: Dict): Dict {
  if (!object(b)) throw Error("Expected JSON configuration object");
  const out = { ...a };
  for (const [key, v] of Object.entries(b)) {
    if (["__proto__", "constructor", "prototype"].includes(key)) continue;
    const prev = out[key];
    out[key] = object(prev) && object(v) ? merge(prev, v) : v;
  }
  return out;
}
export type ModelConfig = {
  ref: string;
  name: string;
  provider: z.infer<typeof provider>;
  userKeyEnv?: string;
  entry: z.infer<typeof model>;
};
export function loadConfig(dir: string, home = process.env.BIGCODE_HOME || join(homedir(), ".bigcode")) {
  const cwd = realpathSync.native(dir);
  if (!statSync(cwd).isDirectory()) throw Error("Invalid cwd");
  let repo = cwd;
  while (!existsSync(join(repo, ".git")) && dirname(repo) !== repo) repo = dirname(repo);
  if (!existsSync(join(repo, ".git"))) repo = cwd;
  home = resolve(home.replace(/^~(?=[\\/]|$)/, homedir()));
  const roots = [...new Set([home, join(repo, ".bigcode"), join(cwd, ".bigcode")])];
  const layers = (file: string) => roots.map((root) => readJson<Dict>(join(root, file), {}));
  const base = [...layers("settings.json"), ...layers("settings.local.json")];
  const settings = settingsSchema.parse(base.reduce(merge, {}));
  settings.enable_verification_agent =
    settings.subagents?.enable_verification_agent ?? settings.enable_verification_agent;
  settings.worktree.symlink_directories =
    settings.worktree.symlinkDirectories ?? settings.worktree.symlink_directories;
  const hooks = base.flatMap((s) => hook.array().parse(s.hooks ?? []));
  const modelLayers = layers("models.json");
  const data = registry.parse(modelLayers.reduce(merge, {}));
  // A project must never direct a Windows user-scope lookup to its own endpoint.
  const userOnly =
    home === join(homedir(), ".bigcode") &&
    modelLayers.slice(1).every((layer) => Object.keys(layer).length === 0);
  const models = new Map<string, ModelConfig>();
  for (const [name, p] of Object.entries(data.providers)) {
    for (const [key, entry] of Object.entries(p.models)) {
      const ref = name + ":" + key;
      models.set(ref, { ref, name, provider: p, entry });
    }
  }
  for (const [ref, entry] of Object.entries(data.models)) {
    const name = entry.provider;
    if (!name || !Object.hasOwn(data.providers, name)) throw Error("Unknown provider for " + ref);
    models.set(ref, { ref, name, provider: data.providers[name], entry });
  }
  if (userOnly) {
    for (const model of models.values()) model.userKeyEnv = model.provider.api_key_env ?? undefined;
  }
  const defaultModel =
    process.env.BIGCODE_MODEL || settings.default_model || data.default_model || data.defaults?.model;
  const mcp = z
    .object({
      mcpServers: z.record(z.string(), server).default({}),
      bigcode: z.object({ mcp: z.object({ enabled: z.boolean().optional() }).optional() }).optional(),
    })
    .parse(layers("mcp.json").reduce(merge, {}));
  const mcpEnabled = mcp.bigcode?.mcp?.enabled ?? settings.bigcode?.mcp?.enabled ?? true;
  const state = join(
    home,
    "projects",
    slug(basename(cwd), "project").slice(0, 80) + "-" + hash(cwd).slice(0, 16),
  );
  const workspace = settings.workspace_roots.map((s) =>
    realpathSync.native(resolve(cwd, s.replace(/^~(?=[\\/]|$)/, homedir()))),
  );
  return {
    cwd,
    repo,
    roots,
    home,
    settings,
    hooks,
    models,
    defaultModel,
    state,
    workspace,
    mcpEnabled,
    servers: mcp.mcpServers,
  };
}
export type Config = ReturnType<typeof loadConfig>;
export function selectModel(config: Config, ref = config.defaultModel) {
  const found = ref && config.models.get(ref);
  if (!found)
    throw Error(
      "Model " +
        (ref ?? "(unset)") +
        " unavailable. Configure " +
        join(config.home, "models.json") +
        " or pass --model provider:model",
    );
  return found;
}
