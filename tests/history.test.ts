import { expect, it } from "vitest";
import { join } from "node:path";
import { endpoint, fixture } from "./fixture.js";
import { atomic, read, save } from "@bigcode/core";
import { Session } from "@bigcode/runtime";
import { replay } from "@bigcode/runtime";
import { textOf } from "@bigcode/core";

it("preserves an append-only history when compacting automatically", async () => {
  const api = await endpoint("openai", (r) =>
    JSON.stringify(r.body.messages).includes("Summarize earlier work") ? "summary" : "answer",
  );
  try {
    const { config } = fixture(api.url, "openai", {
      compact: { fast_trigger_ratio: 0.1, auto_keep_tokens: 20 },
    });
    const s = new Session(config);
    await s.turn("unique old prompt " + "x".repeat(15000));
    await s.turn("latest");
    expect(read(s.history.file)).toContain("unique old prompt");
    const history = replay(config.state, s.id).map(textOf);
    expect(history[0]).toContain("summary");
    expect(history).toContain("latest");
    expect(history.at(-1)).toBe("answer");
    await s.close();
  } finally {
    api.close();
  }
});
it("loads a JavaScript skill tool between two model requests", async () => {
  const api = await endpoint("openai", (_, n) =>
    n === 0
      ? { name: "SkillLoad", args: { name: "demo" } }
      : n === 1
        ? { name: "Double", args: { value: 6 } }
        : "answer",
  );
  try {
    const { config, home } = fixture(api.url, "openai", { permissions: { allow: ["Double"] } });
    const root = join(home, "skills", "demo");
    atomic(join(root, "SKILL.md"), "---\nname: demo\n---\nRun Double");
    save(join(root, "tool.json"), {
      name: "Double",
      parameters: { type: "object", properties: { value: { type: "number" } }, required: ["value"] },
    });
    atomic(join(root, "references", "Double.mjs"), "export function execute({value}) {return value*2}");
    const s = new Session(config);
    await s.turn("run");
    expect(JSON.stringify(api.requests[0].body.tools)).not.toContain('"Double"');
    expect(JSON.stringify(api.requests[1].body.tools)).toContain('"Double"');
    expect(JSON.stringify(api.requests[2].body.messages)).toContain("12");
    await s.close();
  } finally {
    api.close();
  }
});
it("runs a fork skill without inheriting private conversation history", async () => {
  const api = await endpoint("openai", () => "result");
  try {
    const { config, home } = fixture(api.url);
    atomic(
      join(home, "skills", "fork", "SKILL.md"),
      "---\nname: fork\nmode: fork\ncontext: none\nallowedTools: [Read]\n---\nRead only.",
    );
    const s = new Session(config);
    await s.turn("parent history");
    expect(await s.skill("fork", "search")).toBe("result");
    expect(JSON.stringify(api.requests[1].body.messages)).not.toContain("parent history");
    expect(api.requests[1].body.tools).toHaveLength(1);
    await s.close();
  } finally {
    api.close();
  }
});
it("resumes a torn TS log twice without hiding newer messages", async () => {
  const api = await endpoint("openai", () => "ok");
  try {
    const { config } = fixture(api.url);
    const path = join(config.state, "transcripts", "session_partial.jsonl");
    const rows = [
      { role: "user", content: "hello", timestamp: 1 },
      {
        role: "assistant",
        content: [{ type: "toolCall", id: "x", name: "Read", arguments: {} }],
        timestamp: 2,
      },
    ];
    atomic(path, rows.map((message) => JSON.stringify({ message })).join("\n") + '\n{"message":');
    const s = new Session(config, { resume: "session_partial" });
    expect(s.id).toBe("session_partial");
    await s.turn("next");
    await s.close();
    expect(replay(config.state, s.id).map(textOf)).toEqual(["hello", "next", "ok"]);
  } finally {
    api.close();
  }
});
