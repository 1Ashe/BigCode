import { search } from "../src/search.js";
import { it, expect, vi } from "vitest";
import { execFileSync } from "node:child_process";
import { existsSync, readFileSync, symlinkSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { fixture, endpoint } from "./fixture.js";
import { Session } from "../src/session.js";
import { atomic, save } from "../src/files.js";
import { publicAddress } from "../src/web.js";
import { type Ask } from "../src/tools.js";
import { shellCommand } from "../src/process.js";
import { loadConfig } from "../src/config.js";
import { memory } from "../src/context.js";

function setup(settings: object = {}, ask?: Ask) {
  const f = fixture(undefined, undefined, settings);
  const s = new Session(f.config, { ask });
  const run = async (name: string, args: Record<string, unknown>, signal?: AbortSignal) => {
    const t = s.tools.find((t) => t.name === name)!;
    await s.policy.authorize(t, "id", args, signal);
    const result = await t.execute("id", args, signal);
    return (result.content[0] as { text: string }).text;
  };
  return { ...f, s, run };
}
it("requires complete fresh reads and preserves CRLF and literal replacements", async () => {
  const { dir, run } = setup({ permissions: { mode: "acceptEdits" } });
  const file_path = join(dir, "text");
  await run("Write", { file_path, content: "one" });
  writeFileSync(file_path, "A\r\nB\r\nA");
  const edit = { file_path, old_string: "A", new_string: "$&" };
  await expect(run("Edit", edit)).rejects.toThrow("changed");
  await run("Read", { file_path, limit: 1 });
  await expect(run("Edit", edit)).rejects.toThrow("unread");
  await run("Read", { file_path });
  await expect(run("Edit", edit)).rejects.toThrow("Ambiguous");
  await run("Edit", { ...edit, replace_all: true });
  expect(readFileSync(file_path, "utf8")).toBe("$&\r\nB\r\n$&");
  await run("Edit", { ...edit, old_string: "B\n$&", new_string: "B\nC" });
  expect(readFileSync(file_path, "utf8")).toBe("$&\r\nB\r\nC");
});
it("keeps secrets and denied files out of read, glob and grep results", async () => {
  const { dir, run } = setup({ permissions: { mode: "auto", deny: ["Read(hidden.txt)"] } });
  for (const name of ["allowed.txt", "hidden.txt", ".env", "priv.pem"])
    writeFileSync(join(dir, name), "SECRET");
  expect(JSON.parse(await run("Glob", { pattern: "**/*" }))).toEqual(["allowed.txt"]);
  expect(JSON.parse(await run("Grep", { pattern: "SECRET" }))).toEqual(["allowed.txt:1:SECRET"]);
  await expect(run("Read", { file_path: ".env" })).rejects.toThrow("Restricted");
  await expect(run("Read", { file_path: "hidden.txt" })).rejects.toThrow("Denied");
  await expect(run("Glob", { pattern: "../*" })).rejects.toThrow("relative");
});
it("blocks writing via escaping symlinks and outside paths", async () => {
  const { home, dir, run } = setup({ permissions: { mode: "acceptEdits" } });
  symlinkSync(home, join(dir, "outside"), "junction");
  await expect(run("Write", { file_path: "outside/foo", content: "oops" })).rejects.toThrow(
    "Permission denied",
  );
  expect(existsSync(join(home, "foo"))).toBe(false);
});
it("plan mode restricts changes to its own file and leaves without approval only when the user changes mode", async () => {
  const { s, run } = setup();
  const plan = await run("EnterPlanMode", {});
  await expect(run("Write", { file_path: "test.txt", content: "x" })).rejects.toThrow("Plan mode");
  await expect(run("Bash", { command: "echo x" })).rejects.toThrow("Plan mode");
  await run("Write", { file_path: plan, content: "task plan" });
  expect(JSON.parse(await run("ExitPlanMode", {}))).toMatchObject({ requires_approval: true });
  expect(s.policy.mode).toBe("plan");
});
it("restores the previous mode after plan approval", async () => {
  const { s, run } = setup({ permissions: { mode: "acceptEdits" } }, async () => "y");
  await run("EnterPlanMode", {});
  await run("Write", { file_path: s.policy.plan, content: "Do work" });
  await run("ExitPlanMode", {});
  expect(s.policy.mode).toBe("acceptEdits");
});
it("bash runs in the workspace and handles cancellation and nonzero exits", async () => {
  const { run } = setup({ permissions: { allow: ["Bash"] }, sandbox: { enabled: false } });
  expect(await run("Bash", { command: "printf ok" })).toBe("ok");
  await expect(run("Bash", { command: "exit 9" })).rejects.toThrow("Exit 9");
  await expect(run("Bash", { command: "sleep 10" }, AbortSignal.timeout(250))).rejects.toThrow(
    /Cancelled|aborted/,
  );
});
it("never silently disables required isolation", () => {
  const { s } = setup({ sandbox: { enabled: true, allow_unsandboxed_commands: false } });
  expect(() => shellCommand(s.policy, "echo hello", true)).toThrow("Required sandbox");
});
it.each(["::1", "127.0.0.1", "192.168.0.1", "::ffff:169.254.169.254", "10.20.30.40", "fe80::1"])(
  "rejects nonpublic %s",
  (ip) => expect(publicAddress(ip)).toBe(false),
);
it("creates and exits a real worktree without discarding changed files", () => {
  const { s, dir } = setup();
  const git = (...args: string[]) => execFileSync("git", args, { cwd: dir, stdio: "pipe" });
  git("init", "-b", "main");
  git("-c", "user.name=Test", "-c", "user.email=test@example.com", "commit", "--allow-empty", "-m", "init");
  const path = s.trees.enter("test");
  expect(s.policy.cwd).toBe(path);
  writeFileSync(join(path, "keep"), "important");
  expect(() => s.trees.exit(true)).toThrow("changes");
  expect(s.trees.exit()).toBe(s.config.cwd);
  expect(existsSync(join(path, "keep"))).toBe(true);
  s.trees.enter("test", false);
  s.trees.exit(true, true);
  expect(existsSync(path)).toBe(false);
});
it("loads layered overrides, environment refs and plugin documents", async () => {
  const { dir, home } = fixture();
  const root = join(dir, ".bigcode"),
    plugin = join(root, "plugin", "extra");
  save(join(root, "settings.json"), {
    permissions: { mode: "plan" },
    subagents: { enable_verification_agent: true },
  });
  save(join(root, "settings.local.json"), { permissions: { mode: "dontAsk" } });
  save(join(plugin, ".bigcode-plugin", "plugin.json"), {
    skills: [{ path: "a/SKILL.md", name: "new" }],
    agents: [{ path: "doc.md" }],
  });
  atomic(join(plugin, "a", "SKILL.md"), "---\nname: original\n---\nSkill text");
  atomic(join(plugin, "a", "doc.txt"), "docs");
  atomic(join(plugin, "doc.md"), "---\nname: custom\n---\nagent text");
  vi.stubEnv("BIGCODE_MODEL", "local:test");
  const s = new Session(loadConfig(dir, home));
  expect(s.policy.mode).toBe("dontAsk");
  expect(s.ext.agents.has("custom")).toBe(true);
  expect(s.ext.agents.has("Verification")).toBe(true);
  expect(s.ext.activate("new")).toBe("Skill text");
  const t = s.tools.find((t) => t.name === "SkillResourceRead")!;
  await expect(t.execute("id", { name: "new", resource_path: "../doc.md" })).rejects.toThrow("escapes");
  expect(JSON.stringify(await t.execute("id", { name: "new", resource_path: "doc.txt" }))).toContain("docs");
});
it("rejecting hook blocks a real call before side effects", async () => {
  const api = await endpoint("openai", (_, n) =>
    n ? "ok" : { name: "Write", args: { file_path: "foo", content: "x" } },
  );
  try {
    const { config, dir } = fixture(api.url, "openai", {
      permissions: { mode: "auto" },
      hooks: [
        {
          event: "pre_tool_use",
          if: 'tool == "Write" && args.file_path ~= "fo*"',
          action: { type: "prompt", message: "blocked!" },
          reject: true,
        },
      ],
    });
    const s = new Session(config);
    await s.turn("write");
    expect(existsSync(join(dir, "foo"))).toBe(false);
    expect(JSON.stringify(api.requests[1].body)).toContain("blocked!");
    await s.close();
  } finally {
    api.close();
  }
});
it("manual compaction summarizes older history while retaining recent user content", async () => {
  const api = await endpoint("openai", () => "summary");
  try {
    const { config } = fixture(api.url);
    const s = new Session(config);
    await s.turn("first");
    await s.turn("second");
    expect(await s.compact()).toBe(true);
    expect(JSON.stringify(s.agent.state.messages)).toContain("Earlier conversation summary");
    expect(JSON.stringify(s.agent.state.messages)).toContain("second");
    expect(JSON.stringify(s.agent.state.messages)).not.toContain("first");
    await s.close();
  } finally {
    api.close();
  }
});
it("writes indexed long-term memory without duplicating entries", async () => {
  const api = await endpoint("openai", (_, n) => (n % 2 ? '[{"type":"project","text":"Use pnpm"}]' : "ok"));
  try {
    const { config } = fixture(api.url, "openai", { memory: { auto_extract: true } });
    const s = new Session(config);
    await s.turn("Remember pnpm");
    await s.close();
    expect(memory(s.policy)).toContain("Use pnpm");
  } finally {
    api.close();
  }
});
it("archives long results and leaves a readable reference", () => {
  const { s } = setup();
  const preview = s.history.budget("../id", "a".repeat(100000));
  const path = preview.match(/Full output: ([^\]]+)/)![1];
  expect(readFileSync(path, "utf8")).toHaveLength(100000);
});
it("requires all lines of a truncated read, even when read in overlapping chunks", async () => {
  const { dir, run } = setup({ permissions: { mode: "acceptEdits" } });
  const file_path = join(dir, "large");
  writeFileSync(file_path, Array.from({ length: 3000 }, (_, n) => "line " + n).join("\n"));
  await run("Read", { file_path });
  const overwrite = () => run("Write", { file_path, content: "done" });
  await expect(overwrite()).rejects.toThrow("unread");
  await run("Read", { file_path, offset: 1501 });
  await run("Read", { file_path, offset: 0, limit: 1500 });
  await expect(overwrite()).rejects.toThrow("unread");
  await run("Read", { file_path, offset: 1490, limit: 20 });
  await overwrite();
  expect(readFileSync(file_path, "utf8")).toBe("done");
});
it("only one competing writer can use the same read snapshot", async () => {
  const { config, dir } = fixture();
  const file_path = join(dir, "shared");
  writeFileSync(file_path, "base");
  const workers = [new Session(config), new Session(config)];
  for (const s of workers) await s.tools.find((t) => t.name === "Read")!.execute("read", { file_path });
  const writes = await Promise.allSettled(
    workers.map((s, n) =>
      s.tools.find((t) => t.name === "Write")!.execute("write", { file_path, content: String(n) }),
    ),
  );
  expect(writes.filter((r) => r.status === "fulfilled")).toHaveLength(1);
});
it("cancels and times out expensive searches without losing subsequent results", async () => {
  const { dir, run } = setup();
  const path = join(dir, "large.txt");
  writeFileSync(path, "a".repeat(300) + "!\r\nliteral[");
  const pattern = "^(a+)+$";
  await expect(run("Grep", { path, pattern }, AbortSignal.timeout(180))).rejects.toThrow(/Cancelled|aborted/);
  await expect(search({ paths: [path], cwd: dir, pattern }, undefined, 150)).rejects.toThrow("timed out");
  await expect(run("Grep", { path, pattern: "[" })).rejects.toThrow(/regular expression/i);
  expect(JSON.parse(await run("Grep", { path, pattern: "[", regex: false }))).toEqual([
    "large.txt:2:literal[",
  ]);
});
