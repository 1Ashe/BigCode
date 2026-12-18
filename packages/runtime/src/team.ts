import { randomUUID } from "node:crypto";
import { join } from "node:path";
import { existsSync, readdirSync, unlinkSync } from "node:fs";
import { setTimeout as sleep } from "node:timers/promises";
import { z } from "zod";
import { locked, save, slug, readJson, errorText } from "@bigcode/core";
import { str, tool, type Policy } from "@bigcode/core";
import type { Tasks } from "./tasks.js";
import type { Worktrees } from "./worktree.js";
import type { Extensions, Document } from "./extensions.js";

interface Mail {
  from_agent: string;
  to_agent: string;
  content: string;
  summary: string;
  message_type: string;
  metadata?: Record<string, unknown>;
}
interface TeamState {
  name: string;
  lead: string;
  members: Record<string, string>;
  description: string;
  backend: string;
  generation?: string;
}
export class Team {
  constructor(
    readonly state: string,
    readonly name: string,
  ) {}
  get root() {
    return join(this.state, "teams", slug(this.name.toLowerCase()));
  }
  get file() {
    return join(this.root, "config.json");
  }
  stateFile() {
    if (!existsSync(this.file)) throw Error("Missing team " + this.name);
    return readJson<TeamState>(this.file, {} as TeamState);
  }
  async release(tasks: Tasks, name?: string, id?: string) {
    await locked(this.root, async () => {
      const config = this.stateFile();
      const names = name ? [name] : Object.keys(config.members);
      if (name && config.members[name] !== id) return;
      await tasks.release(names.flatMap((n) => [n, config.members[n]]));
      for (const n of names) delete config.members[n];
      save(this.file, config);
    });
  }
  async create(lead: string, description: string, backend = "in-process") {
    await locked(this.root, () => {
      if (existsSync(this.file)) throw Error("Team exists");
      save(this.file, {
        name: this.name,
        lead,
        description,
        backend,
        members: {},
        generation: randomUUID(),
      });
    });
  }
  async register(name: string, id: string) {
    return locked(this.root, () => {
      const config = this.stateFile();
      if (
        Object.keys(config.members).some((n) => n.toLowerCase() === name.toLowerCase()) ||
        ["lead", "__proto__", "constructor", "prototype"].includes(name.toLowerCase())
      )
        throw Error("Duplicate teammate");
      config.members[name] = id;
      save(this.file, config);
    });
  }
  private inbox(name: string) {
    const generation = this.stateFile().generation;
    return join(this.root, "mailbox", generation ? slug(generation) : "", slug(name));
  }
  async send(mail: Mail) {
    const config = this.stateFile();
    const recipient =
      mail.to_agent === config.lead
        ? "lead"
        : (Object.keys(config.members).find((k) => config.members[k] === mail.to_agent) ?? mail.to_agent);
    const targets =
      mail.to_agent === "*"
        ? ["lead", ...Object.keys(config.members)].filter((x) => x !== mail.from_agent)
        : [recipient];
    for (const to of targets) {
      if (to !== "lead" && !Object.hasOwn(config.members, to)) throw Error("Unknown teammate " + to);
      const id = randomUUID();
      save(join(this.inbox(to), Date.now() + "_" + id + ".json"), {
        ...mail,
        id,
        to_agent: to,
        timestamp: Date.now() / 1000,
      });
    }
    return targets;
  }
  consume(name: string) {
    const dir = this.inbox(name);
    if (!existsSync(dir)) return [];
    return readdirSync(dir)
      .filter((f) => f.endsWith(".json"))
      .sort()
      .map((f) => {
        const path = join(dir, f),
          mail = readJson<Mail>(path, {} as Mail);
        unlinkSync(path);
        return mail;
      });
  }
}
export interface Worker {
  readonly closed?: boolean;
  start(): Promise<void>;
  turn(prompt: string): Promise<string>;
  close(): Promise<void>;
  abort(): void;
  tasks: Tasks;
  id: string;
}
type Launch = (
  doc: Document,
  cwd: string,
  model?: string,
  team?: Team,
  name?: string,
  background?: boolean,
  fork?: boolean,
) => Worker;
export class Supervisor {
  readonly children = new Map<string, Worker>();
  readonly jobs = new Set<Promise<void>>();
  readonly notices: string[] = [];
  original: string;
  private busy = new Set<string>();
  private ordinary = new Set<Promise<void>>();
  private resumed = false;
  restore(name: string, prior: string) {
    const team = new Team(this.p.config.state, name);
    if (!existsSync(team.file) || team.stateFile().lead !== this.p.id) {
      this.tasks.listId = prior;
      return;
    }
    this.team = team;
    this.p.teamLead = true;
    this.original = prior;
    this.resumed = true;
  }
  async start() {
    if (this.team && this.resumed) {
      await this.team.release(this.tasks);
      this.resumed = false;
    }
  }
  get active() {
    return this.busy.size;
  }
  get members() {
    return this.team ? this.team.stateFile().members : {};
  }
  private async idle() {
    while (this.busy.size && !this.closing) await sleep(50);
  }
  private closing = false;
  constructor(
    readonly p: Policy,
    readonly tasks: Tasks,
    readonly ext: Extensions,
    readonly trees: Worktrees,
    readonly launch: Launch,
    public team?: Team,
    readonly member?: string,
  ) {
    this.original = tasks.listId;
  }
  poll() {
    return this.notices
      .splice(0)
      .concat(this.team && !this.member ? this.team.consume("lead").map((m) => JSON.stringify(m)) : []);
  }
  abort() {
    for (const worker of this.children.values()) worker.abort();
  }
  async close() {
    this.closing = true;
    this.abort();
    await Promise.allSettled(this.jobs);
  }
  async wait() {
    await Promise.allSettled(this.ordinary);
    await this.idle();
  }
  private async run(child: Worker, prompt: string, name: string, team?: Team, signal?: AbortSignal) {
    this.busy.add(child.id);
    const abort = () => child.abort();
    signal?.addEventListener("abort", abort, { once: true });
    try {
      await child.start();
      let output = "";
      for (let i = 0; i < 50 && !this.closing; i++) {
        signal?.throwIfAborted();
        if (prompt) {
          this.busy.add(child.id);
          output = await child.turn(prompt);
          if (!team) return output;
          await team.send({
            from_agent: name,
            to_agent: "lead",
            content: output,
            summary: "Turn completed",
            message_type: "result",
          });
        }
        if (!team || child.closed) return output;
        prompt = "";
        while (!prompt && !this.closing && !child.closed) {
          const mail = team.consume(name);
          if (mail.some((m) => m.message_type === "shutdown_request")) return output;
          if (mail.length) {
            prompt = JSON.stringify(mail);
            break;
          }
          const next = await child.tasks.claimNext();
          if (next) {
            prompt =
              "Work on " +
              JSON.stringify(next) +
              '. When done call TaskUpdate(id="' +
              next.id +
              '", status="completed").';
            break;
          }
          this.busy.delete(child.id);
          await sleep(350);
          if (child.closed) return output;
        }
      }
      return output;
    } finally {
      signal?.removeEventListener("abort", abort);
      this.busy.delete(child.id);
      this.children.delete(child.id);
      try {
        await child.close();
      } finally {
        if (team) await team.release(child.tasks, name, child.id);
      }
    }
  }
  tools() {
    const send = tool(
      "SendMessage",
      "state",
      "Send to a team member, lead, or * for broadcast.",
      z.object({
        to: str,
        message: str,
        summary: z.string().optional(),
        message_type: str.optional(),
        metadata: z.record(str, z.unknown()).optional(),
      }),
      (a) => {
        if (!this.team) throw Error("No active team");
        return this.team.send({
          from_agent: this.member ?? "lead",
          to_agent: a.to,
          content: a.message,
          summary: a.summary ?? "",
          message_type: a.message_type ?? "text",
          metadata: a.metadata,
        });
      },
    );
    if (this.member) return [send];
    return [
      send,
      tool(
        "TeamCreate",
        "state",
        "Create a team sharing a task list.",
        z.object({ team_name: str, description: z.string().optional() }),
        async (a) => {
          if (this.team) throw Error("Team already active");
          const team = new Team(this.p.config.state, slug(a.team_name.toLowerCase()));
          await team.create(this.p.id, a.description ?? "", this.p.config.settings.teammate_mode);
          this.team = team;
          this.p.teamLead = true;
          this.tasks.listId = team.name;
          return { team_name: team.name, task_list_id: team.name };
        },
      ),
      tool(
        "TeamDelete",
        "agent",
        "Stop this session's team and disband it. Keep task history.",
        z.object({ team_name: str }),
        async (a) => {
          if (!this.team || this.team.name !== a.team_name || this.team.stateFile().lead !== this.p.id)
            throw Error("Not your active team");
          await this.close();
          unlinkSync(this.team.file);
          this.closing = false;
          this.team = undefined;
          this.p.teamLead = false;
          this.tasks.listId = this.original;
          return { deleted: true };
        },
      ),
      tool(
        "Agent",
        "agent",
        "Run an independent agent. Provide team_name and name for a persistent teammate.",
        z.object({
          prompt: str,
          description: str,
          subagent_type: str.optional(),
          model: str.optional(),
          run_in_background: z.boolean().optional(),
          name: str.optional(),
          isolation: z.enum(["worktree"]).optional(),
          team_name: str.optional(),
        }),
        async (a, signal) => {
          const doc = this.ext.agents.get(a.subagent_type ?? "general-purpose");
          if (!doc) throw Error("Unknown agent type");
          const team = a.team_name ? this.team : undefined;
          if (a.team_name && team?.name !== a.team_name) throw Error("Create the team first");
          const background = !!team || (a.run_in_background ?? doc.background ?? false);
          const name = slug(a.name ?? "worker-" + randomUUID().slice(0, 8));
          const fork = !team && !a.subagent_type && this.p.config.settings.fork_enabled;
          const cwd = a.isolation || doc.isolation === "worktree" ? this.trees.create(name) : this.p.cwd;
          const child = this.launch(doc, cwd, a.model, team, name, background, fork);
          if (team) await team.register(name, child.id);
          this.children.set(child.id, child);
          const job = this.run(child, a.prompt, name, team, background ? undefined : signal);
          const info = { agent_id: child.id, name, cwd };
          if (!background) return { ...info, result: await job };
          const done = job
            .then((output) => {
              if (!team) this.notices.push(JSON.stringify({ ...info, output }));
              this.p.emit("status", { status: "agent_completed", metadata: { ...info, output } });
            })
            .catch((e) => {
              this.notices.push(name + " failed " + errorText(e));
              this.p.emit("status", { status: "agent_failed", metadata: { ...info, error: errorText(e) } });
            })
            .finally(() => this.jobs.delete(done));
          if (!team) {
            this.ordinary.add(done);
            void done.finally(() => this.ordinary.delete(done));
          }
          this.jobs.add(done);
          return { ...info, background: true };
        },
      ),
    ];
  }
}
