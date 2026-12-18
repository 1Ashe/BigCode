import { mkdirSync } from "node:fs";
import lockfile from "proper-lockfile";
import { Agent, runToolCall, type AgentEvent } from "@earendil-works/pi-agent-core";
import { z } from "zod";
import { type Config, type Mode, selectModel } from "@bigcode/core";
import { History, replay, lookup, completeMessages } from "./history.js";
import { connect, textOf } from "@bigcode/core";
import { Context, Planning, extract } from "./context.js";
import { Extensions, Hooks, type Document } from "./extensions.js";
import { Supervisor, type Team } from "./team.js";
import { PaneWorker } from "./pane.js";
import { Tasks } from "./tasks.js";
import { Worktrees } from "./worktree.js";
import { Mcp } from "./mcp.js";
import { shellCommand } from "@bigcode/core";
import { fileTools } from "./file-tools.js";
import { webTools } from "./web.js";
import { Policy, tool, str, type Tool, type Params, type Ask } from "@bigcode/core";
import { dirname } from "node:path";
import { errorText } from "@bigcode/core";
import {
  contextBreakdown,
  computeMetrics,
  redactTelemetry,
  outputPreview,
  type ThinkingLevel,
  type TokenUsage,
  type Metrics,
  type ContextSnapshot,
} from "./telemetry.js";

export interface Event extends Params {
  event_type: string;
  session_id: string;
  schema_version: 1;
  timestamp: number;
}
export interface Options {
  workerId?: string;
  model?: string;
  thinkingLevel?: ThinkingLevel;
  resume?: string;
  ask?: Ask;
  output?: (event: Event) => void;
  child?: Document;
  team?: Team;
  member?: string;
  list?: string;
}
// A document can narrow inherited permissions, never silently elevate them.
export function childMode(parent: Mode, requested?: Mode): Mode {
  if (!requested || parent === "plan" || parent === "dontAsk") return parent;
  if (requested === "plan" || requested === "dontAsk") return requested;
  if (parent === "default" || requested === "default") return "default";
  if (parent === "acceptEdits" || requested === "acceptEdits") return "acceptEdits";
  return parent;
}
export class Session {
  readonly history: History;
  readonly id: string;
  readonly policy: Policy;
  readonly tasks: Tasks;
  readonly ext: Extensions;
  readonly hooks: Hooks;
  readonly mcp: Mcp;
  readonly trees: Worktrees;
  readonly supervisor: Supervisor;
  readonly planning: Planning;
  readonly context: Context;
  readonly agent: Agent;
  readonly ref: string;
  readonly connection: ReturnType<typeof connect>;
  private base: Tool[];
  private selected = new Set<string>();
  readonly usage = { input: 0, output: 0, cacheRead: 0, cacheWrite: 0, totalTokens: 0 };
  private turnUsage: TokenUsage = { input: 0, output: 0, cacheRead: 0, cacheWrite: 0, totalTokens: 0 };
  private metrics?: Metrics;
  private requestContext: ContextSnapshot | null = null;
  private requestCount = 0;
  private turnStarted = 0;
  private requestStarted = 0;
  private firstDelta?: number;
  private toolStarted = new Map<string, number>();
  private thinkingStarted = new Map<string, number>();
  private recentMessages: Agent["state"]["messages"] = [];
  private steps = 0;
  private unknown = 0;
  private toolCount = 0;
  private stop = "end_turn";
  private last = "";
  private providerStop = "";
  private notifications: string[] = [];
  private memoryTask?: Promise<void>;
  private memoryController?: AbortController;
  private maxSteps: number;
  private unlock?: () => Promise<void>;
  constructor(
    readonly config: Config,
    readonly opts: Options = {},
  ) {
    const snapshot = opts.resume ? lookup(config.state, opts.resume) : undefined;
    if (snapshot && snapshot.version !== 3) throw Error("Unsupported session version; expected 3");
    const model = selectModel(config, opts.model ?? snapshot?.model ?? config.defaultModel);
    this.ref = model.ref;
    this.connection = connect(model);
    const thinkingLevel =
      opts.thinkingLevel ??
      (snapshot?.model === this.ref ? snapshot.thinking_level : undefined) ??
      this.connection.thinkingLevel;
    this.metrics = snapshot?.metrics;
    this.history = new History(config, snapshot, opts.workerId);
    this.id = this.history.id;
    this.policy = new Policy(config, this.id, opts.ask, this.emit);

    this.tasks = new Tasks(
      config.state,
      opts.list ??
        snapshot?.task_list_id ??
        (process.env.BIGCODE_TASK_LIST_ID || config.settings.tasks?.default_task_list_id || this.id),
      opts.member ?? this.id,
    );
    this.ext = new Extensions(config);
    for (const name of snapshot?.loaded_skills ?? []) if (this.ext.skills.has(name)) this.ext.restore(name);
    this.hooks = new Hooks(this.ext, this.policy, this.connection);
    this.policy.sandboxed = (cmd) =>
      config.settings.sandbox.auto_allow_bash_if_sandboxed && shellCommand(this.policy, cmd)[0] === "bwrap";
    this.policy.onRequest = (name, args, signal) =>
      this.hooks.fire("permission_request", name, args, "", signal);
    this.mcp = new Mcp(this.ext);
    this.trees = new Worktrees(this.policy);
    if (snapshot?.active_tree) this.trees.enter(snapshot.active_tree, false);
    this.planning = new Planning(this.policy);
    if (snapshot?.permission_mode === "plan" || snapshot?.plan_state?.active) {
      this.planning.enter();
    } else this.planning.approved = snapshot?.plan_state?.approved_plan;
    this.supervisor = new Supervisor(
      this.policy,
      this.tasks,
      this.ext,
      this.trees,
      (child, cwd, override, team, member, background, fork) => {
        const mode = childMode(this.policy.mode, child.permissionMode);
        const requested = override ?? child.model;
        const model =
          requested && requested !== "inherit" && (override || config.models.has(requested))
            ? requested
            : this.ref;
        const backend = config.settings.teammate_mode;
        if (team && member && backend !== "in-process")
          return new PaneWorker(backend, {
            root: config.cwd,
            home: config.home,
            cwd,
            state: config.state,
            team: team.name,
            name: member,
            type: child.name,
            model,
            list: this.tasks.listId,
            mode,
          });
        const worker = new Session(
          {
            ...config,
            cwd,
            repo: cwd === config.cwd ? config.repo : cwd,
            workspace: cwd === config.cwd ? config.workspace : [],
          },
          {
            model,
            child,
            team,
            member: team ? member : undefined,
            list: this.tasks.listId,
            ask: background || fork ? undefined : opts.ask,
            output: (event) => {
              if (
                ["permission_requested", "permission_resolved", "tool_started", "tool_completed"].includes(
                  event.event_type,
                )
              )
                this.emit("status", {
                  status: "agent_progress",
                  metadata: {
                    agent_id: event.session_id,
                    agent_type: child.name,
                    activity: event.event_type,
                    tool_name: event.tool_name,
                  },
                });
            },
          },
        );
        worker.policy.mode = mode;
        if (fork) {
          // Exclude the parent's still-pending Agent call from the child's transcript.
          const past = completeMessages(this.agent.state.messages);
          worker.replace(structuredClone(past));
          worker.hooks.prompts.add(
            "You are a forked worker. Only complete the delegated task and report its result. Do not ask for input or re-delegate.",
          );
        }
        if (team && member)
          worker.hooks.prompts.add(
            "You are " +
              member +
              " on team " +
              team.name +
              ". Claim tasks with TaskUpdate, mark completed work, and send results to lead.",
          );
        return worker;
      },
      opts.team,
      opts.member,
    );
    if (snapshot?.team_name && snapshot.team_role === "lead") {
      this.supervisor.restore(snapshot.team_name, snapshot.original_task_list_id ?? this.id);
    }
    this.context = new Context(
      this.policy,
      this.ext,
      this.hooks,
      this.tasks,
      this.connection,
      this.history,
      opts.child,
    );
    this.context.failures = snapshot?.compact_auto_failures ?? 0;
    this.maxSteps = opts.child?.maxTurns ?? 50;
    this.base = [
      ...fileTools(this.policy),
      ...this.tasks.tools(),
      ...this.ext.tools(),
      ...webTools(this.policy, (query, signal) => this.searchWeb(query, signal)),
      ...this.planning.tools(),
      ...(opts.child ? [] : this.trees.tools()),
      ...(opts.child && !opts.team ? [] : this.supervisor.tools()),
      tool(
        "Tool_Search",
        "read",
        "Find configured tools by keyword or select:name,name.",
        z.object({ query: str, max_results: z.int().min(1).max(20).optional() }),
        ({ query, max_results }) => {
          const names = query
            .slice(7)
            .split(",")
            .map((s) => s.trim());
          const found = this.tools
            .filter((t) =>
              query.startsWith("select:")
                ? names.includes(t.name)
                : (t.name + " " + t.description).toLowerCase().includes(query.toLowerCase()),
            )
            .slice(0, max_results ?? 5)
            .map(({ name, description, parameters }) => ({ name, description, parameters }));
          for (const t of found) this.selected.add(t.name);
          return found;
        },
      ),
    ];
    const messages = opts.resume ? replay(config.state, opts.resume) : [];
    if (snapshot && snapshot.updated_at > 0 && Date.now() / 1000 - snapshot.updated_at > 86400)
      this.supervisor.notices.push(
        "Resuming after more than 24 hours. Re-read workspace files before relying on previous contents.",
      );
    this.agent = new Agent({
      sessionId: this.id,
      toolExecution: "sequential",
      streamFn: this.connection.stream,
      initialState: {
        model: this.connection.model,
        tools: this.tools,
        messages,
        thinkingLevel,
      },
      prepareRequest: async ({ context }, signal) => {
        const { messages } = context;
        await this.hooks.fire("pre_send", "", {}, "", signal);
        this.notifications.push(...this.supervisor.poll());
        const prepared = await this.context.prepare(
          messages,
          this.visibleTools,
          [...this.notifications, this.catalog()],
          false,
          signal,
        );
        if (prepared.changed) this.replace(prepared.messages);
        this.requestContext = contextBreakdown(
          prepared.messages,
          this.tools,
          this.connection.model.contextWindow,
        );
        this.emit("context", { context: this.requestContext });
        this.requestStarted = performance.now();
        this.firstDelta = undefined;
        this.requestCount++;
        this.emit("status", { status: "model_request_started", metadata: { step: this.steps } });
        return { context: { messages: prepared.messages, tools: this.tools } };
      },
      beforeToolCall: async ({ toolCall, args }, signal) => {
        const t = this.tools.find((t) => t.name === toolCall.name);
        if (!t || this.deferred(t) || this.planning.end) return { block: true, reason: "Tool unavailable" };
        const params = args as Params;
        await this.hooks.fire("pre_tool_use", t.name, params, "", signal);
        await this.policy.authorize(t, toolCall.id, params, signal);
        return undefined;
      },
      afterToolCall: async ({ toolCall, args, result, isError }, signal) => {
        const params = args as Params;
        const output = result.content.map((c) => (c.type === "text" ? c.text : "")).join("\n");
        const value = this.history.budget(toolCall.id, output);
        await this.hooks.fire("post_tool_use", toolCall.name, params, value, signal);
        if (!isError && ["Edit", "Write"].includes(toolCall.name))
          await this.hooks.fire("file_change", toolCall.name, params, value, signal);
        return { content: [{ type: "text", text: value }], terminate: this.planning.end };
      },
      finishTurn: ({ toolResults }) => {
        this.steps++;
        for (const t of toolResults)
          this.unknown = this.tools.some((x) => x.name === t.toolName) ? 0 : this.unknown + 1;
        if (this.unknown >= 3) this.stop = "unknown_tool_limit";
        else if (this.steps >= this.maxSteps && toolResults.length) this.stop = "max_steps";
        if (this.stop !== "end_turn" || this.planning.end) return { action: "end" };
      },
    });
    this.agent.subscribe((e) => this.event(e));
  }
  emit = (event_type: string, data: Params = {}) => {
    this.opts.output?.({
      schema_version: 1,
      event_type,
      session_id: this.id,
      timestamp: Date.now() / 1000,
      metadata: {},
      ...data,
    });
  };
  private async searchWeb(query: string, signal?: AbortSignal) {
    const settings = this.config.settings.web_search;
    const target = this.tools.find((t) => t.kind === "mcp" && t.name === settings?.mcp_tool);
    if (!settings || !target)
      throw Error("No available web_search.mcp_tool. Use Tool_Search to find a search provider.");
    const { messages } = this.agent.state;
    const assistantMessage = messages.findLast((m) => m.role === "assistant");
    if (!assistantMessage) throw Error("Missing assistant message");
    this.selected.add(target.name);
    const { result, isError } = await runToolCall(
      {
        type: "toolCall",
        id: "search_" + this.steps,
        name: target.name,
        arguments: { [settings.query_parameter]: query },
      },
      {
        assistantMessage,
        tools: [target],
        context: { messages, tools: this.tools },
        signal,
        beforeToolCall: this.agent.beforeToolCall,
        afterToolCall: this.agent.afterToolCall,
      },
    );
    const text = result.content.map((c) => (c.type === "text" ? c.text : "")).join("\n");
    if (isError) throw Error(text);
    return text;
  }
  get tools() {
    if (!this.connection.tools) return [];
    const child = this.opts.child;
    const known = [...this.base, ...this.mcp.tools];
    for (const t of this.ext.dynamic.values())
      if (!known.some((other) => other.name === t.name)) known.push(t);
    return known.filter((t) => {
      if (t.name === "WebSearch" && !this.config.settings.web_search) return false;
      if (!child) return true;
      if ((child.tools && !child.tools.includes(t.name)) || child.disallowedTools?.includes(t.name))
        return false;
      if (
        ["Agent", "TeamCreate", "TeamDelete", "EnterPlanMode", "ExitPlanMode", "AskUserQuestion"].includes(
          t.name,
        )
      )
        return false;
      if (["Explore", "Plan", "Verification"].includes(child.name))
        return t.kind === "read" || t.name === "SkillLoad";
      return true;
    });
  }
  private deferred(t: Tool) {
    return (
      (t.kind === "mcp" || ["EnterWorktree", "ExitWorktree"].includes(t.name)) && !this.selected.has(t.name)
    );
  }
  get visibleTools() {
    return this.tools.filter((t) => !this.deferred(t));
  }
  private catalog() {
    const names = this.tools.filter((t) => this.deferred(t)).map((t) => t.name);
    return names.length
      ? "Deferred tools. Call Tool_Search with select:name to load schemas.\n" + names.join(", ")
      : "";
  }
  async start(signal?: AbortSignal) {
    signal?.throwIfAborted();
    this.connection.key();
    if (!this.unlock) {
      mkdirSync(dirname(this.history.file), { recursive: true });
      this.unlock = await lockfile
        .lock(this.history.file, { retries: 0, realpath: false })
        .catch((e: NodeJS.ErrnoException) => {
          if (e.code === "ELOCKED") throw Error("Session is already open: " + this.id);
          throw e;
        });
    }
    signal?.throwIfAborted();
    await this.supervisor.start();
    signal?.throwIfAborted();
    await this.hooks.fire("startup", "", {}, "", signal);
    signal?.throwIfAborted();
    await this.discover(signal);
    signal?.throwIfAborted();
    await this.hooks.fire("session_start", "", {}, "", signal);
  }
  async discover(signal?: AbortSignal) {
    await this.mcp.discover(undefined, signal);
    this.agent.state.tools = this.tools;
    for (const error of this.mcp.errors) this.emit("status", { status: "mcp_error", metadata: { error } });
  }
  private async event(e: AgentEvent) {
    switch (e.type) {
      case "message_update": {
        const part = e.assistantMessageEvent;
        if (part.type === "toolcall_start") {
          const call = part.partial.content[part.contentIndex];
          if (call?.type === "toolCall")
            this.emit("status", {
              status: "model_tool_call_started",
              metadata: { tool_use_id: call.id, tool_name: call.name },
            });
        }
        if (part.type === "text_delta" || part.type === "thinking_delta")
          this.firstDelta ??= performance.now();
        if (part.type === "text_delta")
          this.emit("stream", { text: part.delta, response_id: String(this.steps) });
        if (
          part.type === "thinking_start" ||
          part.type === "thinking_delta" ||
          part.type === "thinking_end"
        ) {
          const block = part.partial.content[part.contentIndex];
          const thinkingId = this.steps + "/" + part.contentIndex;
          if (part.type === "thinking_start") this.thinkingStarted.set(thinkingId, performance.now());
          const thinkingStart = this.thinkingStarted.get(thinkingId);
          if (block?.type === "thinking" && !block.redacted)
            this.emit(part.type, {
              id: this.steps + "/" + part.contentIndex,
              thinking_id: this.steps + "/" + part.contentIndex,
              step: this.steps,
              contentIndex: part.contentIndex,
              duration_ms:
                part.type === "thinking_end" && thinkingStart !== undefined
                  ? performance.now() - thinkingStart
                  : undefined,
              text:
                part.type === "thinking_delta"
                  ? part.delta
                  : part.type === "thinking_end"
                    ? part.content
                    : "",
            });
          if (part.type === "thinking_end") this.thinkingStarted.delete(thinkingId);
        }
        break;
      }
      case "message_end":
        this.history.append(e.message);
        if (e.message.role === "user" || e.message.role === "assistant") this.recentMessages.push(e.message);
        if (e.message.role === "assistant") {
          this.emit("response_completed", { response_id: String(this.steps), text: textOf(e.message) });
          const usage = e.message.usage;
          for (const key of Object.keys(this.usage) as (keyof typeof this.usage)[]) {
            this.usage[key] += usage[key] ?? 0;
            this.turnUsage[key] += usage[key] ?? 0;
          }
          const now = performance.now();
          this.metrics = computeMetrics({
            usage: this.turnUsage,
            requestUsage: usage,
            generationMs: now - (this.firstDelta ?? this.requestStarted),
            requestCount: this.requestCount,
            durationMs: now - this.turnStarted,
            context: this.requestContext,
          });
          this.emit("metrics", { metrics: this.metrics });
          this.emit("status", { status: "model_response_completed", metadata: { step: this.steps, usage } });
          this.last = textOf(e.message) || this.last;
          this.providerStop = e.message.stopReason;
          await this.hooks.fire("post_receive", "", {}, this.last);
        }
        break;
      case "tool_execution_start":
        this.toolStarted.set(e.toolCallId, performance.now());
        this.emit("tool_started", {
          tool_use_id: e.toolCallId,
          tool_name: e.toolName,
          args: redactTelemetry(e.args),
        });
        break;
      case "tool_execution_update":
        this.emit("tool_progress", {
          tool_use_id: e.toolCallId,
          tool_name: e.toolName,
          progress: redactTelemetry(e.partialResult.content),
        });
        break;
      case "tool_execution_end": {
        this.toolCount++;
        const started = this.toolStarted.get(e.toolCallId);
        this.toolStarted.delete(e.toolCallId);
        this.emit("tool_completed", {
          tool_use_id: e.toolCallId,
          tool_name: e.toolName,
          is_error: e.isError,
          duration_ms: e.durationMs ?? (started === undefined ? 0 : Math.max(0, performance.now() - started)),
          ...outputPreview(e.result),
        });
        break;
      }
    }
  }
  private save() {
    this.history.save({
      cwd: this.policy.cwd,
      model: this.ref,
      thinking_level: this.agent.state.thinkingLevel,
      metrics: this.metrics,
      permission_mode: this.policy.mode,
      task_list_id: this.tasks.listId,
      team_role: this.supervisor.team ? (this.opts.member ? "teammate" : "lead") : undefined,
      team_name: this.supervisor.team?.name,
      original_task_list_id: this.supervisor.original,
      active_tree: this.trees.active,
      compact_auto_failures: this.context.failures,
      plan_state: {
        active: this.policy.mode === "plan",
        approved_plan: this.planning.approved,
        pre_plan_permission_mode: this.planning.previous,
      },
      loaded_skills: [...this.ext.active],
      message_count: this.agent.state.messages.filter((m) => m.role !== "system").length,
    });
  }
  private finishMetrics() {
    if (this.metrics) this.metrics = { ...this.metrics, durationMs: performance.now() - this.turnStarted };
  }
  private replace(messages: Agent["state"]["messages"]) {
    this.history.replace(messages);
    this.agent.state.messages = messages;
  }
  async skill(name: string, prompt: string) {
    const doc = this.ext.skills.get(name);
    if (!doc || doc["user-invocable"] === false) throw Error("Unknown skill " + name);
    if (doc.mode === "inline") {
      this.ext.activate(name, true);
      await this.turn("Use skill " + name + ". " + prompt);
      return;
    }
    const history = this.agent.state.messages.filter((m) => m.role === "assistant" || m.role === "user");
    const previous = doc.context === "none" ? [] : doc.context === "recent" ? history.slice(-5) : history;
    const input = previous
      .map((m) => m.role + " " + textOf(m).slice(0, doc.context === "recent" ? 300 : 200))
      .join("\n");
    const child = this.supervisor.launch(
      { ...doc, tools: doc.allowedTools ?? doc.tools },
      this.policy.cwd,
      doc.model,
    );
    this.supervisor.children.set(child.id, child);
    try {
      await child.start();
      return await child.turn([input, prompt || "Apply " + name].filter(Boolean).join("\n"));
    } finally {
      this.supervisor.children.delete(child.id);
      await child.close();
    }
  }
  async compact() {
    const prepared = await this.context.prepare(
      this.agent.state.messages,
      this.visibleTools,
      [this.catalog()],
      true,
    );
    if (prepared.changed) {
      this.replace(prepared.messages);
      this.save();
    }
    return prepared.changed;
  }
  clear() {
    this.agent.reset();
    this.replace([]);
    this.ext.clear();
    this.save();
  }
  abort() {
    this.stop = "cancelled";
    this.agent.abort();
    this.supervisor.abort();
    this.memoryController?.abort();
  }
  async turn(prompt: string) {
    this.turnStarted = performance.now();
    this.turnUsage = { input: 0, output: 0, cacheRead: 0, cacheWrite: 0, totalTokens: 0 };
    this.requestCount = 0;
    this.requestContext = null;
    this.metrics = undefined;
    this.toolStarted.clear();
    this.thinkingStarted.clear();
    this.steps = this.unknown = this.toolCount = 0;
    this.stop = "end_turn";
    this.planning.end = false;
    this.notifications = this.planning.approved
      ? ["Previously approved plan\n" + this.planning.approved]
      : [];
    this.last = "";
    this.providerStop = "";
    this.emit("status", { status: "turn_started", metadata: { max_steps: this.maxSteps } });
    this.recentMessages = [];
    try {
      await this.hooks.fire("turn_start", "", {}, prompt);
      await this.agent.prompt(prompt);
      const failure = this.agent.state.errorMessage;
      if (this.providerStop === "aborted") this.stop = "cancelled";
      if (failure && this.stop !== "cancelled") throw Error(failure);
      await this.hooks.fire("turn_end", "", {}, this.last);
      if (this.planning.end && !this.last) {
        this.last = this.planning.show();
        this.emit("stream", { text: this.last });
      }
      if (this.stop === "max_steps")
        this.emit("status", { status: "turn_max_steps", metadata: { max_steps: this.maxSteps } });
      else if (this.stop === "unknown_tool_limit")
        this.emit("error", {
          message: "Stopping turn after 3 consecutive unknown tool calls.",
          metadata: { limit: 3, consecutive_unknown_tools: this.unknown },
          tool_name: null,
          tool_use_id: null,
        });
      else if (this.stop === "cancelled")
        this.emit("error", { message: "Operation cancelled", tool_name: null, tool_use_id: null });
      else
        this.emit("status", {
          status: "turn_completed",
          metadata: { stop_reason: this.stop, provider_stop_reason: this.providerStop },
        });
      this.finishMetrics();
      this.emit("turn_completed", {
        assistant_text: this.last,
        stop_reason: this.stop,
        tool_result_count: this.toolCount,
        metadata: {
          provider_stop_reason: this.providerStop,
          usage: { ...this.usage },
          metrics: this.metrics,
        },
      });
      if (
        !this.opts.child &&
        this.config.settings.memory.auto_extract &&
        this.stop === "end_turn" &&
        this.policy.mode !== "plan"
      ) {
        this.memoryController?.abort();
        this.memoryController = new AbortController();
        const signal = AbortSignal.any([this.memoryController.signal, AbortSignal.timeout(10000)]);
        this.memoryTask = extract(this.policy, this.connection, this.recentMessages, signal).catch(() => {
          if (!signal.aborted) this.emit("status", { status: "memory_extraction_failed" });
        });
      }
      return this.last;
    } catch (error) {
      this.emit("error", { message: errorText(error), tool_use_id: null, tool_name: null });
      await this.hooks.fire("error", "", {}, errorText(error));
      throw error;
    } finally {
      this.save();
    }
  }
  async close() {
    try {
      await this.supervisor.close();
      await this.mcp.close();
      await this.memoryTask;
      if (!this.unlock) return;
      await this.hooks.fire("session_end");
      await this.hooks.fire("shutdown");
      await this.hooks.drain();
    } finally {
      await this.unlock?.();
      this.unlock = undefined;
    }
  }
}
