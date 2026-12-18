import { execFileSync } from "node:child_process";
import { existsSync, mkdirSync, symlinkSync, realpathSync } from "node:fs";
import { join } from "node:path";
import { randomUUID } from "node:crypto";
import { z } from "zod";
import { confined, canonical } from "@bigcode/core";
import { str, tool, type Policy } from "@bigcode/core";

export class Worktrees {
  active?: string;
  constructor(readonly policy: Policy) {}
  private git(args: string[], cwd = this.policy.config.repo) {
    return execFileSync("git", args, {
      cwd,
      encoding: "utf8",
      windowsHide: true,
      timeout: 60000,
      stdio: "pipe",
    }).trim();
  }
  private path(name: string) {
    if (!/^[a-z0-9_][\w-]{0,79}$/i.test(name)) throw Error("Invalid worktree name");
    const dir = join(this.policy.config.state, "worktrees");
    const path = confined(dir, name);
    if (path !== join(canonical(dir), name)) throw Error("Unexpected worktree link");
    return path;
  }
  create(name: string, base = "HEAD") {
    const path = this.path(name);
    if (existsSync(path)) throw Error("Worktree already exists");
    const revision = this.git(["rev-parse", "--verify", "--end-of-options", base + "^{commit}"]);
    mkdirSync(join(this.policy.config.state, "worktrees"), { recursive: true });
    this.git(["worktree", "add", "-b", "worktree-" + name, path, revision]);
    for (const entry of this.policy.config.settings.worktree.symlink_directories) {
      const from = confined(this.policy.config.repo, entry),
        to = confined(path, entry);
      if (existsSync(from) && !existsSync(to))
        symlinkSync(from, to, process.platform === "win32" ? "junction" : "dir");
    }
    return path;
  }
  list() {
    return this.git(["worktree", "list", "--porcelain"]);
  }
  enter(name = "agent-" + randomUUID().slice(0, 10), create = true, base = "HEAD") {
    if (this.active) throw Error("Exit the current worktree first");
    const path = this.path(name);
    if (create && !existsSync(path)) this.create(name, base);
    if (
      !existsSync(join(path, ".git")) ||
      !this.list()
        .split(/\r?\n/)
        .some((line) => line.startsWith("worktree ") && canonical(line.slice(9)) === path)
    )
      throw Error("Unknown worktree");
    this.active = name;
    this.policy.cwd = realpathSync.native(path);
    return path;
  }
  status() {
    return this.git(["status", "--short", "--branch"], this.policy.cwd);
  }
  exit(remove = false, discard = false) {
    if (!this.active) throw Error("No active worktree");
    const path = this.path(this.active);
    if (remove) {
      const branch = "worktree-" + this.active;
      if (this.policy.cwd !== path || this.git(["branch", "--show-current"], path) !== branch)
        throw Error("Worktree branch changed");
      if (
        !discard &&
        (this.git(["status", "--porcelain", "--ignored"], path) || this.git(["rev-list", "HEAD.." + branch]))
      )
        throw Error("Worktree has changes or unmerged commits");
      this.git(["worktree", "remove", ...(discard ? ["--force"] : []), path]);
      this.active = undefined;
      this.policy.cwd = this.policy.config.cwd;
      this.git(["branch", discard ? "-D" : "-d", branch]);
    }
    this.active = undefined;
    this.policy.cwd = this.policy.config.cwd;
    return this.policy.cwd;
  }
  tools() {
    return [
      tool(
        "EnterWorktree",
        "agent",
        "Create or enter an isolated Git worktree.",
        z.object({ name: str.optional() }),
        (a) => this.enter(a.name),
      ),
      tool(
        "ExitWorktree",
        "agent",
        "Return to original workspace. Keep unless removal is explicitly requested.",
        z.object({ action: z.enum(["keep", "remove"]), discard_changes: z.boolean().optional() }),
        async (a, signal) => {
          if (
            a.discard_changes &&
            (await this.policy.ask?.("Discard worktree changes permanently? Type discard: ", signal)) !==
              "discard"
          )
            throw Error("Discard not confirmed");
          return this.exit(a.action === "remove", a.discard_changes);
        },
      ),
    ];
  }
}
