import { it, expect, vi } from "vitest";
import { existsSync, writeFileSync, readFileSync } from "node:fs";
import { join } from "node:path";
import { spawn } from "node:child_process";
import { fixture, endpoint } from "./fixture.js";
import { Session, type Event } from "../src/session.js";
import { sessions, replay } from "../src/history.js";
import { save, atomic } from "../src/files.js";

it.each(["openai", "anthropic"])(
  "Pi %s streams real tool results and restores a session",
  async (protocol) => {
    const api = await endpoint(protocol, (_, n) =>
      n === 0 ? { name: "Read", args: { file_path: "input.txt" } } : "答复",
    );
    try {
      const { config, dir } = fixture(api.url, protocol);
      writeFileSync(join(dir, "input.txt"), "file contents");
      const events: Event[] = [];
      const s = new Session(config, { output: (e) => events.push(e) });
      await s.start();
      expect(await s.turn("read")).toBe("答复");
      await s.close();
      expect(api.requests).toHaveLength(2);
      expect(api.requests[0].url).toContain(protocol === "openai" ? "/chat/completions" : "/v1/messages");
      expect(
        api.requests[0].body.tools?.map((t) => (protocol === "openai" ? t.function?.name : t.name)),
      ).toContain("Read");
      expect(JSON.stringify(api.requests[1].body.messages)).toContain("file contents");
      expect(events.find((e) => e.event_type === "tool_completed")).toMatchObject({ is_error: false });
      expect(events.filter((e) => e.event_type === "status").map((e) => e.status)).toEqual(
        expect.arrayContaining([
          "model_request_started",
          "model_response_completed",
          "model_tool_call_started",
          "turn_completed",
        ]),
      );
      expect(events.at(-1)).toMatchObject({
        event_type: "turn_completed",
        assistant_text: "答复",
        tool_result_count: 1,
      });
      expect(sessions(config.state)[0].session_id).toBe(s.id);
      const restored = new Session(config, { resume: s.id });
      expect(restored.agent.state.messages.filter((m) => m.role !== "system").map((m) => m.role)).toEqual([
        "user",
        "assistant",
        "toolResult",
        "assistant",
      ]);
      await restored.turn("next");
      expect(JSON.stringify(api.requests[2].body)).toContain("file contents");
      await restored.close();
    } finally {
      api.close();
    }
  },
  20000,
);
it("blocks writes without approval even when a model requests them", async () => {
  const api = await endpoint("openai", (_, n) =>
    n ? "ok" : { name: "Write", args: { file_path: "bad", content: "test" } },
  );
  try {
    const { config, dir } = fixture(api.url);
    const events: Event[] = [];
    const s = new Session(config, { output: (e) => events.push(e) });
    await s.turn("write");
    expect(existsSync(join(dir, "bad"))).toBe(false);
    expect(events.find((e) => e.event_type === "permission_resolved")).toMatchObject({ approved: false });
    expect(JSON.stringify(api.requests[1].body.messages)).toContain("Permission denied");
    await s.close();
  } finally {
    api.close();
  }
});
it("actually writes after approval and executes lifecycle hooks", async () => {
  const api = await endpoint("openai", (_, n) =>
    n ? "done" : { name: "Write", args: { file_path: "good", content: "yes" } },
  );
  try {
    const { config, dir } = fixture(api.url, "openai", {
      hooks: [{ event: "pre_send", once: true, action: { type: "prompt", message: "test attachment" } }],
    });
    const ask = vi.fn(async () => "yes");
    const s = new Session(config, { ask });
    await s.turn("write");
    expect(ask).toHaveBeenCalledTimes(1);
    expect(readFileSync(join(dir, "good"), "utf8")).toBe("yes");
    expect(JSON.stringify(api.requests[0].body)).toContain("test attachment");
    await s.close();
  } finally {
    api.close();
  }
});
it("legacy transcripts import into a new session without modifying originals", async () => {
  const { config } = fixture();
  const file = join(config.state, "transcripts", "session_000001.jsonl");
  const rows = [
    { message_class: "UserMessage", content: [{ type: "text", text: "old" }] },
    {
      message_class: "AssistantMessage",
      content: [{ type: "tool_use", id: "t", name: "Read", input: { file_path: "a" } }],
    },
    { message_class: "UserMessage", content: [{ type: "tool_result", tool_use_id: "t", content: "ok" }] },
  ]
    .map((x) => JSON.stringify(x))
    .join("\n");
  atomic(file, rows);
  save(join(config.state, "sessions", "session_000001.json"), {
    version: 2,
    session_id: "session_000001",
    task_list_id: "oldlist",
    permission_mode: "auto",
  });
  const s = new Session(config, { resume: "session_000001" });
  expect(s.id).not.toBe("session_000001");
  expect(s.policy.mode).toBe("default");
  expect(s.tasks.listId).toBe("oldlist");
  expect(replay(config.state, s.id, s.connection)).toHaveLength(3);
  expect(readFileSync(file, "utf8")).toBe(rows);
});
function run(home: string, dir: string, args: string[], input = "") {
  const child = spawn(process.execPath, ["--import", "tsx", "src/cli.ts", "--cwd", dir, ...args], {
    env: { ...process.env, BIGCODE_HOME: home },
    windowsHide: true,
  });
  let out = "",
    err = "";
  child.stdout.on("data", (d) => (out += d));
  child.stderr.on("data", (d) => (err += d));
  child.stdin.end(input);
  return new Promise<{ out: string; err: string; code: number | null }>((ok) =>
    child.on("close", (code) => ok({ out, err, code })),
  );
}
it("CLI emits clean JSONL, lists history, checks configuration offline and returns failure", async () => {
  const api = await endpoint("openai", (_, n) => (n === 0 ? "hello" : 401));
  try {
    const { home, dir } = fixture(api.url);
    const check = await run(home, dir, ["doctor", "--no-probe"]);
    expect(check.code, check.err).toBe(0);
    expect(api.requests).toHaveLength(0);
    const args = ["run", "hi", "--event-stream", "jsonl", "--non-interactive"];
    const result = await run(home, dir, args);
    expect(result.code, result.err + result.out).toBe(0);
    const rows = result.out
      .trim()
      .split("\n")
      .map((s) => JSON.parse(s));
    expect(rows.at(-1)).toMatchObject({ schema_version: 1, assistant_text: "hello" });
    expect((await run(home, dir, ["resume"])).out).toContain(rows[0].session_id);
    const failed = await run(home, dir, args);
    expect(failed.code).toBe(1);
    expect(failed.out).toContain('"event_type":"error"');
    expect((await run(home, dir, ["repl"], "/help\n/q\n")).out).toContain("/permission");
  } finally {
    api.close();
  }
}, 45000);
