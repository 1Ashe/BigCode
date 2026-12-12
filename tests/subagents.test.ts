import { it, expect } from "vitest";
import { Session, childMode } from "../src/session.js";
import { atomic } from "../src/files.js";
import { join } from "node:path";
import { fixture, endpoint } from "./fixture.js";
import { execFileSync } from "node:child_process";
it("forks only completed exchanges and disables recursive delegation", async () => {
  const api = await endpoint("openai", (_, n) =>
    n === 1 ? { name: "Agent", args: { description: "do it", prompt: "child task" } } : "done",
  );
  try {
    const { config } = fixture(api.url, "openai", { fork_enabled: true, permissions: { allow: ["Agent"] } });
    const s = new Session(config);
    await s.turn("parent context");
    await s.turn("delegate");
    const req = api.requests[2].body;
    expect(JSON.stringify(req.messages)).toContain("parent context");
    expect(JSON.stringify(req.messages)).toContain("child task");
    expect(JSON.stringify(req.messages)).not.toContain('"tool_calls"');
    const tools = req.tools?.map((t) => t.function?.name);
    expect(tools).not.toContain("Agent");
    expect(tools).not.toContain("AskUserQuestion");
    expect(api.requests).toHaveLength(4);
    await s.close();
  } finally {
    api.close();
  }
});
it("honors isolation, tools and mode from the agent definition", async () => {
  const api = await endpoint("openai", () => "done");
  try {
    const { config, home, dir } = fixture(api.url);
    const git = (...args: string[]) => execFileSync("git", args, { cwd: dir, stdio: "pipe" });
    git("init", "-b", "main");
    git("-c", "user.name=Test", "-c", "user.email=test@example.com", "commit", "--allow-empty", "-m", "init");
    atomic(
      join(home, "agents", "review.md"),
      "---\nname: review\nisolation: worktree\npermissionMode: plan\ntools: [Read, Grep]\n---\ninspect",
    );
    const s = new Session(config);
    const output = await s.tools
      .find((t) => t.name === "Agent")!
      .execute("test", { name: "review", subagent_type: "review", description: "inspect", prompt: "check" });
    const cwd = JSON.parse((output.content[0] as { text: string }).text).cwd;
    expect(cwd).not.toBe(dir);
    expect(s.policy.cwd).toBe(config.cwd);
    const req = api.requests[0].body;
    expect(JSON.stringify(req.messages)).toContain("Permission mode plan");
    expect(req.tools?.map((t) => t.function?.name).sort()).toEqual(["Grep", "Read"]);
    await s.close();
  } finally {
    api.close();
  }
});
it("cannot loosen parent permissions through frontmatter", () => {
  expect(childMode("default", "auto")).toBe("default");
  expect(childMode("plan", "acceptEdits")).toBe("plan");
  expect(childMode("acceptEdits", "bypassPermissions")).toBe("acceptEdits");
  expect(childMode("auto", "dontAsk")).toBe("dontAsk");
});
