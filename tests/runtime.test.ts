import { it, expect, vi } from "vitest";
import { existsSync, writeFileSync, readFileSync } from "node:fs";
import { join } from "node:path";
import { spawn } from "node:child_process";
import { fixture, endpoint } from "./fixture.js";
import { Session, type Event } from "@bigcode/runtime";
import { sessions } from "@bigcode/runtime";

it.each(["openai", "anthropic", "openai-responses"])(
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
      const path =
        protocol === "openai"
          ? "/chat/completions"
          : protocol === "anthropic"
            ? "/v1/messages"
            : "/responses";
      expect(api.requests[0].url.split("?")[0]).toBe(path);
      if (protocol === "openai") expect(api.requests[0].body.stream_options?.include_usage).toBe(true);
      if (protocol !== "anthropic") {
        expect(events.find((e) => e.event_type === "metrics")?.metrics).toMatchObject({
          tps: expect.any(Number),
          cacheHitRate: 0.8,
          usage: { input: 20, output: 20, cacheRead: 80 },
        });
      }
      expect(
        api.requests[0].body.tools?.map((t) => (protocol === "openai" ? t.function?.name : t.name)),
      ).toContain("Read");
      expect(JSON.stringify(api.requests[1].body.messages ?? api.requests[1].body.input)).toContain(
        "file contents",
      );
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
function run(home: string, dir: string, args: string[], input = "") {
  const child = spawn(process.execPath, ["apps/cli/dist/cli.js", "--cwd", dir, ...args], {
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
