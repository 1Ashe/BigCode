import { it, expect } from "vitest";
import { join } from "node:path";
import { writeFileSync } from "node:fs";
import { Session, type Event } from "../src/session.js";
import { endpoint, fixture } from "./fixture.js";
import { hasSandbox } from "../src/process.js";

it("discovers and invokes an MCP tool over stdio, then disconnects", async () => {
  const api = await endpoint("openai", (_, n) =>
    n === 0
      ? { name: "Tool_Search", args: { query: "select:mcp__test__echo" } }
      : n === 3 || n === 5
        ? { name: "WebSearch", args: { query: "search terms" } }
        : n > 1
          ? "done"
          : { name: "mcp__test__echo", args: { text: "ok" } },
  );
  try {
    const { config, dir } = fixture(api.url, "openai", {
      web_search: { mcp_tool: "mcp__test__echo", query_parameter: "text" },
      permissions: { allow: ["WebSearch", "mcp__test__echo"] },
    });
    const child = join(dir, "stub.cjs");
    writeFileSync(
      child,
      [
        'const input=require("readline").createInterface({input:process.stdin});',
        'input.on("line",line=>{',
        " const {id,method,params}=JSON.parse(line); if(id==null)return;",
        ' const replies={initialize:{protocolVersion:params.protocolVersion,capabilities:{tools:{},resources:{},prompts:{}},serverInfo:{name:"mock",version:"1.0.0"}},',
        ' "resources/list":{resources:[{name:"input",uri:"demo://input"}]},',
        ' "resources/read":{contents:[{uri:"demo://input",text:"resource result"}]},',
        ' "prompts/list":{prompts:[{name:"review"}]},',
        ' "prompts/get":{messages:[{role:"user",content:{type:"text",text:"prompt result"}}]},',
        ' "tools/list":{tools:[{name:"echo",inputSchema:{type:"object",properties:{text:{type:"string"}},required:["text"]}}]},',
        ' "tools/call":{content:[{type:"text",text:"echo "+params.arguments?.text}]}};',
        ' console.log(JSON.stringify({jsonrpc:"2.0",id,result:replies[method]}));',
        "});",
      ].join("\n"),
    );
    config.servers.test = { enabled: true, command: process.execPath, args: [child] };
    const s = new Session(config);
    try {
      await s.start();
      expect(s.mcp.errors).toEqual([]);
      expect(s.tools.map((t) => t.name)).toContain("mcp__test__echo");
      expect(s.mcp.resources[0].uri).toBe("demo://input");
      expect(s.mcp.prompts[0].name).toBe("review");
      const call = async (name: string, args: object) =>
        JSON.stringify(await s.mcp.tools.find((t) => t.name === "mcp__test__" + name)!.execute("test", args));
      expect(await call("read_resource", { uri: "demo://input" })).toContain("resource result");
      expect(await call("get_prompt", { name: "review" })).toContain("prompt result");
      await s.turn("echo");
      expect(JSON.stringify(api.requests[0].body.tools)).not.toContain("mcp__test__echo");
      expect(JSON.stringify(api.requests[1].body.tools)).toContain("mcp__test__echo");
      expect(JSON.stringify(api.requests[2].body.messages)).toContain("echo ok");
      await s.turn("search");
      expect(JSON.stringify(api.requests[4].body.messages.at(-1))).toContain("echo search terms");
      config.settings.permissions.deny.push("mcp__test__echo");
      await s.turn("search again");
      expect(JSON.stringify(api.requests[6].body.messages.at(-1))).toContain("Denied by permission rule");
    } finally {
      await s.close();
    }
    expect(s.mcp.clients).toHaveLength(0);
  } finally {
    api.close();
  }
}, 15000);
it.runIf(hasSandbox)("executes bash inside a Linux network namespace", async () => {
  const { config } = fixture(undefined, undefined, { sandbox: { enabled: true, fail_if_unavailable: true } });
  const s = new Session(config);
  const r = await s.tools
    .find((t) => t.name === "Bash")!
    .execute("id", { command: "printf inside; test -w .; test ! -w /usr" });
  expect(r.content).toEqual([{ type: "text", text: "inside" }]);
});
it("stops after three consecutive unknown tools", async () => {
  const api = await endpoint("openai", () => ({ name: "NotRegistered", args: {} }));
  try {
    const { config } = fixture(api.url);
    const events: Event[] = [];
    const s = new Session(config, { output: (e) => events.push(e) });
    await s.turn("bogus");
    expect(events.at(-1)).toMatchObject({ stop_reason: "unknown_tool_limit", tool_result_count: 3 });
    await s.close();
  } finally {
    api.close();
  }
});
it("handles cancellation of a live tool without starting another request", async () => {
  const api = await endpoint("openai", () => ({ name: "Bash", args: { command: "sleep 10" } }));
  try {
    const { config } = fixture(api.url, "openai", {
      permissions: { allow: ["Bash"] },
      sandbox: { enabled: false },
    });
    const events: Event[] = [];
    const s = new Session(config, {
      output: (e) => {
        events.push(e);
        if (e.event_type === "tool_started") setTimeout(() => s.abort(), 100);
      },
    });
    await s.turn("pause");
    expect(events.at(-1)).toMatchObject({ stop_reason: "cancelled" });
    expect(api.requests.length).toBe(1);
    await s.close();
  } finally {
    api.close();
  }
});
it("separates keys and provider aliases from the public model id", async () => {
  const api = await endpoint("openai", () => "ok");
  try {
    const { config } = fixture(api.url);
    const model = config.models.get("local:test")!;
    model.entry.id = "actual";
    model.provider.api_key_env = "BIGCODE_UNIT_KEY";
    const s = new Session(config);
    await expect(s.start()).rejects.toThrow("BIGCODE_UNIT_KEY");
    process.env.BIGCODE_UNIT_KEY = "fixture-token";
    await s.start();
    await s.turn("go");
    await s.close();
    expect(api.requests[0].body.model).toBe("actual");
    expect(api.requests[0].key).toBe("Bearer fixture-token");
  } finally {
    delete process.env.BIGCODE_UNIT_KEY;
    api.close();
  }
});
