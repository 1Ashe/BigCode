import { existsSync, readdirSync, unlinkSync } from "node:fs";
import { join } from "node:path";
import { z } from "zod";
import { atomic, optional, readJson, save, slug, locked } from "@bigcode/core";
import { tool, str } from "@bigcode/core";

const fields = z.object({
  subject: str.optional(),
  title: str.optional(),
  owner: z.string().nullish(),
  assignee: z.string().nullish(),
  description: z.string().optional(),
  active_form: z.string().optional(),
  metadata: z.record(z.string(), z.unknown()).optional(),
  blocks: z.array(str).optional(),
  blocked_by: z.array(str).optional(),
});
const byId = z.object({ id: str.optional(), task_id: str.optional() });
const patch = fields.extend(byId.shape).extend({
  status: z.enum(["pending", "in_progress", "completed", "deleted"]).optional(),
  deleted: z.boolean().optional(),
  addBlocks: z.array(str).optional(),
  addBlockedBy: z.array(str).optional(),
});
type Input = z.infer<typeof patch>;
export interface Task {
  id: string;
  subject: string;
  owner: string | null;
  description: string;
  active_form: string;
  metadata: Record<string, unknown>;
  blocks: string[];
  blocked_by: string[];
  status: "pending" | "in_progress" | "completed";
}
function normalize(id: string, a: Input): Task {
  const subject = (a.subject ?? a.title ?? "").trim();
  if (!subject) throw Error("Task subject is required");
  return {
    id,
    subject,
    owner: (a.owner ?? a.assignee)?.trim() || null,
    description: a.description ?? "",
    active_form: a.active_form || subject,
    metadata: a.metadata ?? {},
    blocks: a.blocks ?? [],
    blocked_by: a.blocked_by ?? [],
    status: a.status === "completed" || a.status === "in_progress" ? a.status : "pending",
  };
}
function refusal(task: Task, all: Task[], who: string, busy = false) {
  if (task.status === "completed") return "already_resolved";
  if (task.owner && task.owner !== who) return "already_claimed";
  if (all.some((other) => task.blocked_by.includes(other.id) && other.status !== "completed"))
    return "blocked";
  if (
    busy &&
    all.some((other) => other.id !== task.id && other.owner === who && other.status !== "completed")
  )
    return "agent_busy";
}
export class Tasks {
  constructor(
    readonly state: string,
    public listId: string,
    readonly actor: string,
  ) {}
  get dir() {
    return join(this.state, "tasks", slug(this.listId));
  }
  private path(id: string) {
    if (!/^[\w-]+$/.test(id)) throw Error("Invalid task id");
    return join(this.dir, id + ".json");
  }
  list() {
    if (!existsSync(this.dir)) return [];
    return readdirSync(this.dir)
      .filter((f) => /^[\w-]+\.json$/.test(f))
      .map((f) => {
        const id = f.slice(0, -5);
        return normalize(id, readJson<Input>(this.path(id), {}));
      })
      .sort((a, b) => a.id.localeCompare(b.id, "en", { numeric: true }));
  }
  private store(t: Task) {
    save(this.path(t.id), { ...t, title: t.subject, assignee: t.owner ?? "" });
  }
  private high() {
    const file = join(this.dir, ".highwatermark");
    const max = Math.max(Number(optional(file)) || 0, ...this.list().map((t) => Number(t.id) || 0));
    return { file, max };
  }
  reset() {
    return locked(this.dir, () => {
      const { file, max } = this.high();
      atomic(file, String(max));
      for (const t of this.list()) unlinkSync(this.path(t.id));
    });
  }
  private syncLinks(t: Task, all: Task[]) {
    for (const [key, inverse] of [
      ["blocks", "blocked_by"],
      ["blocked_by", "blocks"],
    ] as const) {
      t[key] = [...new Set(t[key])].filter((id) => id !== t.id);
      for (const other of all) {
        if (other.id === t.id) continue;
        const include = t[key].includes(other.id);
        if (include !== other[inverse].includes(t.id)) {
          other[inverse] = include ? [...other[inverse], t.id] : other[inverse].filter((x) => x !== t.id);
          this.store(other);
        }
      }
    }
  }
  create(args: Input) {
    return locked(this.dir, () => {
      const { file, max } = this.high(),
        t = normalize(String(max + 1), args);
      atomic(file, t.id);
      this.syncLinks(t, this.list());
      this.store(t);
      return t;
    });
  }
  release(owners: string[]) {
    if (!owners.length || !existsSync(this.dir)) return Promise.resolve();
    return locked(this.dir, () => {
      for (const t of this.list()) {
        if (!t.owner || !owners.includes(t.owner) || t.status === "completed") continue;
        this.store({ ...t, status: "pending", owner: null });
      }
    });
  }
  claimNext() {
    return locked(this.dir, () => {
      const all = this.list();
      if (all.some((t) => t.owner === this.actor && t.status === "in_progress")) return;
      const task =
        all.find((t) => t.status === "pending" && t.owner === this.actor && !refusal(t, all, this.actor)) ??
        all.find((t) => t.status === "pending" && !refusal(t, all, this.actor, true));
      if (task) {
        task.owner = this.actor;
        task.status = "in_progress";
        this.store(task);
      }
      return task;
    });
  }
  update(a: Input) {
    return locked(this.dir, () => {
      const all = this.list(),
        t = all.find((t) => t.id === (a.id ?? a.task_id));
      if (!t) return { updated: false, reason: "not_found" };
      if (a.deleted || a.status === "deleted") {
        const { file, max } = this.high();
        atomic(file, String(max));
        this.syncLinks({ ...t, blocks: [], blocked_by: [] }, all);
        unlinkSync(this.path(t.id));
        return { updated: true, deleted: true };
      }
      if ("owner" in a || "assignee" in a) t.owner = (a.owner ?? a.assignee)?.trim() || null;
      else if (a.status === "in_progress") {
        const reason = refusal(t, all, this.actor);
        if (reason) return { updated: false, reason, owner: t.owner, blocked_by: t.blocked_by };
        t.owner = this.actor;
      }
      t.status = a.status ?? t.status;
      t.subject = a.subject ?? a.title ?? t.subject;
      t.active_form = a.active_form ?? t.active_form;
      t.description = a.description ?? t.description;
      t.blocks = [...(a.blocks ?? t.blocks), ...(a.addBlocks ?? [])];
      t.blocked_by = [...(a.blocked_by ?? t.blocked_by), ...(a.addBlockedBy ?? [])];
      t.metadata = Object.fromEntries(
        Object.entries({ ...t.metadata, ...a.metadata }).filter(([, v]) => v !== null),
      );
      this.syncLinks(t, all);
      this.store(t);
      return { updated: true, task: t };
    });
  }
  tools() {
    return [
      tool(
        "TaskCreate",
        "state",
        "Add a pending task with subject and optional dependencies.",
        fields,
        async (a) => {
          const task = await this.create(a);
          return { task_list_id: this.listId, task_id: task.id, task };
        },
      ),
      tool(
        "TaskUpdate",
        "state",
        "Update a task by id. Set in_progress to claim, completed when done.",
        patch,
        async (a) => ({ task_list_id: this.listId, task_id: a.id ?? a.task_id, ...(await this.update(a)) }),
      ),
      tool("TaskGet", "read", "Get a task by id.", byId, (a) => ({
        task_list_id: this.listId,
        task: this.list().find((t) => t.id === (a.id ?? a.task_id)) ?? null,
      })),
      tool(
        "TaskList",
        "read",
        "List tasks and available ids.",
        z.object({
          status: str.optional(),
          owner: str.optional(),
          assignee: str.optional(),
          available_only: z.boolean().optional(),
        }),
        (a) => {
          const all = this.list(),
            owner = a.owner ?? a.assignee;
          const available = all.filter(
            (t) => t.status === "pending" && !t.owner && !refusal(t, all, this.actor),
          );
          return {
            task_list_id: this.listId,
            tasks: (a.available_only ? available : all).filter(
              (t) => (!owner || t.owner === owner) && (!a.status || t.status === a.status),
            ),
            available_task_ids: available.map((t) => t.id),
          };
        },
      ),
    ];
  }
}
