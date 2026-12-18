import { it, expect } from "vitest";
import { join } from "node:path";
import { existsSync } from "node:fs";
import { Tasks } from "@bigcode/runtime";
import { read, save } from "@bigcode/core";
import { fixture, endpoint } from "./fixture.js";
import { Session } from "@bigcode/runtime";
import { Team } from "@bigcode/runtime";
function setup() {
  const { config } = fixture();
  return { a: new Tasks(config.state, "shared", "a"), b: new Tasks(config.state, "shared", "b") };
}
it("retains a high watermark through delete and reset", async () => {
  const { a } = setup();
  expect((await a.create({ subject: "one" })).id).toBe("1");
  expect(existsSync(join(a.dir, "1.json"))).toBe(true);
  await a.update({ id: "1", deleted: true });
  expect((await a.create({ subject: "two" })).id).toBe("2");
  await a.reset();
  expect((await a.create({ subject: "three" })).id).toBe("3");
});
it("serializes concurrent writers and competing claims", async () => {
  const { a, b } = setup();
  await Promise.all(Array.from({ length: 20 }, (_, i) => (i % 2 ? a : b).create({ subject: String(i) })));
  expect(a.list().map((t) => Number(t.id))).toEqual(Array.from({ length: 20 }, (_, i) => i + 1));
  const results = await Promise.all([a, b].map((t) => t.update({ id: "1", status: "in_progress" })));
  expect(results.filter((r) => r.updated)).toHaveLength(1);
  expect(results.find((r) => !r.updated)?.reason).toBe("already_claimed");
});
it("handles blockers, resolved tasks, busy agents and deletion", async () => {
  const { a, b } = setup();
  await a.create({ subject: "x" });
  await a.create({ subject: "y", blocked_by: ["1"] });
  expect(a.list()[0].blocks).toEqual(["2"]);
  expect((await a.update({ id: "2", status: "in_progress" })).reason).toBe("blocked");
  expect((await a.claimNext())?.id).toBe("1");
  await a.update({ id: "1", status: "completed" });
  expect((await a.update({ id: "1", status: "in_progress" })).reason).toBe("already_resolved");
  await a.create({ subject: "z", owner: "a" });
  expect((await a.claimNext())?.id).toBe("3");
  expect(await a.claimNext()).toBeUndefined();
  expect((await b.claimNext())?.id).toBe("2");
  await a.update({ id: "2", status: "deleted" });
  expect(a.list()[0].blocks).toEqual([]);
  expect(read(join(a.dir, ".highwatermark"))).toBe("3");
});
it("merges metadata, supports title and assignee aliases and explicit owner override", async () => {
  const { a } = setup();
  save(join(a.dir, "7.json"), { id: "7", title: "old", assignee: "b", metadata: { a: 1, b: 2 } });
  expect(a.list()[0]).toMatchObject({ subject: "old", owner: "b" });
  expect((await a.update({ id: "7", status: "in_progress" })).reason).toBe("already_claimed");
  await a.update({ task_id: "7", metadata: { b: null, c: 3 }, owner: "a" });
  expect((await a.update({ id: "7", status: "in_progress" })).task).toMatchObject({
    owner: "a",
    status: "in_progress",
    metadata: { a: 1, c: 3 },
  });
  expect(await a.update({ id: "missing" })).toMatchObject({ updated: false, reason: "not_found" });
});
it("only one teammate gets the available task", async () => {
  const { a, b } = setup();
  await a.create({ subject: "only task" });
  expect((await Promise.all([a.claimNext(), b.claimNext()])).filter(Boolean)).toHaveLength(1);
});
it("persists and consumes mailbox messages once", async () => {
  const { config } = fixture();
  const team = new Team(config.state, "test");
  await team.create("id", "");
  await team.register("worker", "b");
  await team.send({
    to_agent: "worker",
    from_agent: "lead",
    content: "hello",
    summary: "",
    message_type: "text",
  });
  expect(team.consume("worker")[0].content).toBe("hello");
  expect(team.consume("worker")).toEqual([]);
});
it("uses all task tools, team slug and teammate claim prompts", async () => {
  const api = await endpoint("openai", () => "done");
  try {
    const { config } = fixture(api.url);
    const s = new Session(config);
    async function call(name: string, args: object) {
      const res = await s.tools.find((t) => t.name === name)!.execute("id", args);
      return JSON.parse((res.content[0] as { text: string }).text);
    }
    expect((await call("TeamCreate", { team_name: "Story Writers" })).task_list_id).toBe("story-writers");
    expect((await call("TaskCreate", { subject: "draft" })).task_id).toBe("1");
    expect((await call("TaskList", {})).available_task_ids).toEqual(["1"]);
    await call("Agent", {
      description: "worker",
      name: "alice",
      prompt: "hello",
      team_name: "story-writers",
    });
    await expect.poll(() => api.requests.length, { timeout: 5000 }).toBeGreaterThanOrEqual(2);
    expect(JSON.stringify(api.requests[1].body.messages)).toContain("TaskUpdate");
    expect((await call("TaskGet", { id: "1" })).task.owner).toBe("alice");
    expect((await call("TaskUpdate", { id: "1", status: "completed" })).updated).toBe(true);
    await call("TeamDelete", { team_name: "story-writers" });
    expect(s.tasks.listId).toBe(s.id);
    await s.close();
  } finally {
    api.close();
  }
});
it("starts a separate restricted Pi agent and returns its result", async () => {
  const api = await endpoint("openai", () => "child answer");
  try {
    const { config } = fixture(api.url);
    const s = new Session(config);
    const answer = await s.tools
      .find((t) => t.name === "Agent")!
      .execute("id", { description: "inspect", prompt: "inspect repo", subagent_type: "Explore" });
    expect(JSON.stringify(answer)).toContain("child answer");
    expect(JSON.stringify(api.requests[0].body.tools)).not.toContain('"name":"Write"');
    expect(s.agent.state.messages.some((m) => m.role === "user")).toBe(false);
    await s.close();
  } finally {
    api.close();
  }
});
it("releases interrupted work while keeping completed assignments", async () => {
  const { a, b } = setup();
  await a.create({ subject: "open", owner: "a" });
  await a.create({ subject: "done", owner: "a" });
  await a.update({ id: "2", status: "completed" });
  await a.claimNext();
  await a.release(["a"]);
  expect((await b.claimNext())?.id).toBe("1");
  expect(a.list()[1]).toMatchObject({ owner: "a", status: "completed" });
});
it("restores lead ownership and prevents simultaneous resume", async () => {
  const api = await endpoint("openai", () => "ok");
  try {
    const { config } = fixture(api.url);
    const initial = new Session(config);
    await initial.tools.find((t) => t.name === "TeamCreate")!.execute("id", { team_name: "editors" });
    await initial.supervisor.team!.register("stale", "id");
    await initial.tasks.create({ subject: "leftover", owner: "stale" });
    await initial.turn("go");
    await initial.close();
    const lead = new Session(config, { resume: initial.id });
    await lead.start();
    try {
      expect(lead.policy.teamLead).toBe(true);
      expect(lead.supervisor.members).toEqual({});
      expect(lead.tasks.list()[0].owner).toBe(null);
      const duplicate = new Session(config, { resume: initial.id });
      await expect(duplicate.start()).rejects.toThrow("already open");
      await lead.tools.find((t) => t.name === "TeamDelete")!.execute("id", { team_name: "editors" });
      expect(lead.tasks.listId).toBe(initial.id);
    } finally {
      await lead.close();
    }
  } finally {
    api.close();
  }
});
