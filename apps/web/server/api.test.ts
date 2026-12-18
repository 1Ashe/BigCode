import { createServer, request as httpRequest, type Server } from "node:http";
import { execFileSync } from "node:child_process";
import { existsSync, mkdirSync, readdirSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { save, textOf } from "@bigcode/core";
import { Session, type Event } from "@bigcode/runtime";
import { describe, expect, it, vi } from "vitest";
import { endpoint, fixture, listenLocal } from "../../../tests/fixture.js";
import { createApiMiddleware, type HistoryMessage, type SessionSummary } from "./api.js";

type ChatFrame =
  | { type: "session"; sessionId: string; model: string }
  | { type: "event"; event: Event }
  | { type: "done" }
  | { type: "error"; message: string };

function parseEvents(body: string): ChatFrame[] {
  return body
    .split(/\r?\n/)
    .filter((line) => line.startsWith("data: "))
    .map((line) => JSON.parse(line.slice(6)) as ChatFrame);
}

async function listen(server: Server): Promise<string> {
  return listenLocal(server);
}

async function close(server: Server): Promise<void> {
  await new Promise<void>((resolve, reject) => {
    server.close((error) => (error ? reject(error) : resolve()));
    server.closeAllConnections();
  });
}

function localApi(workspace: string): Server {
  const middleware = createApiMiddleware({ workspace });
  return createServer((req, res) => {
    void middleware(req, res, () => {
      res.statusCode = 200;
      res.end("non-api");
    }).catch((error: unknown) => {
      res.statusCode = 500;
      res.end(String(error));
    });
  });
}

function requestWithHost(url: string, host: string): Promise<number> {
  return new Promise((resolve, reject) => {
    const request = httpRequest(url, { agent: false, headers: { Host: host } }, (response) => {
      response.resume();
      response.on("end", () => resolve(response.statusCode ?? 0));
    });
    request.on("error", reject);
    request.end();
  });
}

describe("local Agent API", () => {
  it("streams a real runtime turn and reads the shared CLI transcript", async () => {
    const model = await endpoint("openai", () => "Hello from the fake local model");
    const { config, dir, home } = fixture(model.url);
    vi.stubEnv("BIGCODE_HOME", home);
    const server = localApi(dir);
    const base = await listen(server);
    try {
      const response = await fetch(base + "/api/chat", {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          Origin: base,
          "Sec-Fetch-Site": "same-origin",
        },
        body: JSON.stringify({ message: "Hello from Web" }),
      });
      expect(response.status).toBe(200);
      expect(response.headers.get("content-type")).toContain("text/event-stream");
      const frames = parseEvents(await response.text());
      expect(frames[0]).toMatchObject({ type: "session", model: "local:test" });
      const started = frames[0] as Extract<ChatFrame, { type: "session" }>;
      expect(started.sessionId).toMatch(/^session_[a-f0-9]+$/);
      expect(frames.at(-1)).toEqual({ type: "done" });
      expect(frames.some((frame) => frame.type === "error")).toBe(false);
      const completed = frames.find(
        (frame): frame is Extract<ChatFrame, { type: "event" }> =>
          frame.type === "event" && frame.event.event_type === "turn_completed",
      );
      expect(completed?.event).toMatchObject({
        assistant_text: "Hello from the fake local model",
        stop_reason: "end_turn",
      });
      expect(frames.some((frame) => frame.type === "event" && frame.event.event_type === "context")).toBe(
        true,
      );
      expect(frames.some((frame) => frame.type === "event" && frame.event.event_type === "metrics")).toBe(
        true,
      );

      const listResponse = await fetch(base + "/api/sessions");
      expect(listResponse.status).toBe(200);
      const list = (await listResponse.json()) as { sessions: SessionSummary[] };
      expect(list.sessions).toHaveLength(1);
      expect(list.sessions[0]).toMatchObject({
        id: started.sessionId,
        title: "Hello from Web",
        model: "local:test",
        cwd: config.cwd,
        messageCount: 2,
      });
      expect(list.sessions[0].updatedAt).toBeGreaterThan(1_000_000_000_000);

      const historyResponse = await fetch(base + "/api/sessions/" + started.sessionId);
      expect(historyResponse.status).toBe(200);
      const history = (await historyResponse.json()) as {
        session: SessionSummary;
        messages: HistoryMessage[];
      };
      expect(history.session).toEqual(list.sessions[0]);
      expect(history.messages.map(({ role, content }) => ({ role, content }))).toEqual([
        { role: "user", content: "Hello from Web" },
        { role: "assistant", content: "Hello from the fake local model" },
      ]);
      expect(new Set(history.messages.map((message) => message.id)).size).toBe(2);
      for (const message of history.messages) expect(message.timestamp).toBeGreaterThan(0);

      const resumed = new Session(config, { resume: started.sessionId });
      try {
        await resumed.start();
        expect(resumed.id).toBe(started.sessionId);
        expect(resumed.agent.state.messages.map((message) => textOf(message))).toEqual(
          expect.arrayContaining(["Hello from Web", "Hello from the fake local model"]),
        );
      } finally {
        await resumed.close();
      }
      expect(model.requests).toHaveLength(1);
    } finally {
      await close(server);
      model.close();
    }
  }, 15000);

  it("selects a configured chat model and persists its thinking strength without changing the default", async () => {
    const model = await endpoint("openai", () => "selected model response");
    const { config, dir, home } = fixture(model.url);
    vi.stubEnv("BIGCODE_HOME", home);
    save(join(home, "models.json"), {
      default_model: "local:test",
      providers: {
        local: {
          base_url: model.url,
          protocol: "openai",
          models: {
            test: { context_window: 64000 },
            alternate: {
              id: "alternate-model",
              context_window: 128000,
              thinking: true,
              thinking_levels: ["low", "high"],
            },
          },
        },
      },
    });
    const server = localApi(dir);
    const base = await listen(server);
    try {
      const list = await (await fetch(base + "/api/chat-models")).json();
      expect(list.defaultModel).toBe("local:test");
      expect(list.models).toEqual(
        expect.arrayContaining([
          expect.objectContaining({ ref: "local:alternate", thinkingLevels: ["low", "high"] }),
        ]),
      );
      expect(JSON.stringify(list)).not.toContain("api_key");
      const response = await fetch(base + "/api/chat", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ message: "use alternate", model: "local:alternate", thinkingLevel: "high" }),
      });
      const frames = parseEvents(await response.text());
      const started = frames[0] as Extract<ChatFrame, { type: "session" }>;
      expect(started).toMatchObject({ type: "session", model: "local:alternate" });
      expect(model.requests[0].body.model).toBe("alternate-model");
      const history = await (await fetch(base + "/api/sessions/" + started.sessionId)).json();
      expect(history.thinkingLevel).toBe("high");
      expect(history.metrics.context.window).toBe(128000);
      expect((await (await fetch(base + "/api/status")).json()).model).toBe("local:test");
      const resumed = new Session(config, { resume: started.sessionId, model: "local:test" });
      expect(resumed.ref).toBe("local:test");
      await resumed.close();
      const invalid = await fetch(base + "/api/chat", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ message: "bad level", model: "local:alternate", thinkingLevel: "max" }),
      });
      expect(invalid.status).toBe(400);
    } finally {
      await close(server);
      model.close();
    }
  }, 15000);

  it("handles only API routes and validates local requests", async () => {
    const { dir, home } = fixture();
    vi.stubEnv("BIGCODE_HOME", home);
    const server = localApi(dir);
    const base = await listen(server);
    try {
      const outside = await fetch(base + "/apiary");
      expect(await outside.text()).toBe("non-api");

      const status = await fetch(base + "/api/status");
      expect(await status.json()).toMatchObject({
        model: "local:test",
        workspace: dir,
        version: "0.2.0",
      });
      const empty = await fetch(base + "/api/sessions");
      expect(await empty.json()).toEqual({ sessions: [] });

      const defaults = await fetch(base + "/api/models/defaults", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ id: "gpt-6.3-astra", protocol: "openai" }),
      });
      expect(defaults.status).toBe(200);
      expect(await defaults.json()).toMatchObject({
        contextWindow: 1_000_000,
        maxOutputTokens: 128_000,
        input: ["text", "image"],
        thinkingLevel: "medium",
        thinkingLevels: ["low", "medium", "high", "xhigh", "max"],
      });

      const editing = (await (await fetch(base + "/api/model-config")).json()) as { revision: string };
      const configured = await fetch(base + "/api/model-config", {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          ...editing,
          defaultModel: "demo:gpt-6.3-astra",
          providers: [
            {
              name: "demo",
              baseUrl: "http://127.0.0.1:1",
              protocol: "openai",
              hasApiKey: true,
              apiKey: "test-secret",
              models: [
                {
                  key: "gpt-6.3-astra",
                  id: "gpt-6.3-astra",
                  contextWindow: 1_000_000,
                  maxOutputTokens: 128_000,
                  autoConfig: true,
                  input: ["text", "image"],
                  thinking: true,
                  thinkingLevel: "medium",
                  thinkingLevels: ["low", "medium", "high", "xhigh", "max"],
                  capabilities: { supports_images: true, supports_thinking: true, supports_tools: true },
                },
              ],
            },
          ],
        }),
      });
      expect(configured.status).toBe(200);
      expect(JSON.stringify(await configured.json())).not.toContain("test-secret");
      expect((await (await fetch(base + "/api/status")).json()).model).toBe("demo:gpt-6.3-astra");

      const savedConfig = (await (await fetch(base + "/api/model-config")).json()) as {
        revision: string;
        providers: { models: Record<string, unknown>[] }[];
      };
      const invalidDefault = await fetch(base + "/api/model-config", {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ ...savedConfig, defaultModel: "missing:model" }),
      });
      expect(invalidDefault.status).toBe(400);

      const invalidType = await fetch(base + "/api/model-config", {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          ...savedConfig,
          providers: savedConfig.providers.map((provider, index) =>
            index === 0
              ? {
                  ...provider,
                  models: provider.models.map((model, modelIndex) =>
                    modelIndex === 0 ? { ...model, temperature: "hot" } : model,
                  ),
                }
              : provider,
          ),
        }),
      });
      expect(invalidType.status).toBe(400);

      const invalid = await fetch(base + "/api/chat", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ message: " " }),
      });
      expect(invalid.status).toBe(400);

      const oversized = await fetch(base + "/api/chat", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ message: "x".repeat(1024 * 1024) }),
      });
      expect(oversized.status).toBe(413);

      const abort = await fetch(base + "/api/abort", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ sessionId: "session_not_active" }),
      });
      expect(abort.status).toBe(200);
      expect(await abort.json()).toEqual({ ok: true });

      const noContentType = await fetch(base + "/api/chat", {
        method: "POST",
        body: JSON.stringify({ message: "must not execute" }),
      });
      expect(noContentType.status).toBe(415);

      const crossOrigin = await fetch(base + "/api/chat", {
        method: "POST",
        headers: { "Content-Type": "application/json", Origin: "https://attacker.example" },
        body: JSON.stringify({ message: "must not execute" }),
      });
      expect(crossOrigin.status).toBe(403);

      const crossSite = await fetch(base + "/api/chat", {
        method: "POST",
        headers: { "Content-Type": "application/json", "Sec-Fetch-Site": "cross-site" },
        body: JSON.stringify({ message: "must not execute" }),
      });
      expect(crossSite.status).toBe(403);

      expect(await requestWithHost(base + "/api/sessions", "attacker.example")).toBe(403);
    } finally {
      await close(server);
    }
  });

  it("does not start a model turn after a disconnect during startup", async () => {
    const model = await endpoint("openai", () => "must not be returned");
    const { dir, home, config } = fixture(model.url);
    vi.stubEnv("BIGCODE_HOME", home);
    const child = join(dir, "slow-mcp.cjs");
    writeFileSync(
      child,
      [
        'const input=require("readline").createInterface({input:process.stdin});',
        'input.on("line",line=>{',
        " const {id,method,params}=JSON.parse(line); if(id==null)return;",
        ' const result=method==="initialize"?{protocolVersion:params.protocolVersion,capabilities:{tools:{},resources:{},prompts:{}},serverInfo:{name:"slow",version:"1"}}:method==="tools/list"?{tools:[]}:method==="resources/list"?{resources:[]}:method==="prompts/list"?{prompts:[]}:{};',
        ' setTimeout(()=>console.log(JSON.stringify({jsonrpc:"2.0",id,result})),method==="initialize"?350:0);',
        "});",
      ].join("\n"),
    );
    save(join(home, "mcp.json"), {
      mcpServers: { slow: { enabled: true, command: process.execPath, args: [child] } },
    });
    const server = localApi(dir);
    const base = await listen(server);
    const controller = new AbortController();
    try {
      const response = await fetch(base + "/api/chat", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ message: "must not reach the model" }),
        signal: controller.signal,
      });
      expect(response.status).toBe(200);
      const body = response.text().catch(() => "");
      const transcriptDir = join(config.state, "transcripts");
      await expect
        .poll(
          () =>
            existsSync(transcriptDir) && readdirSync(transcriptDir).some((name) => name.endsWith(".lock")),
          { timeout: 5000 },
        )
        .toBe(true);
      controller.abort();
      await body;
      await expect
        .poll(() => readdirSync(transcriptDir).filter((name) => name.endsWith(".lock")), { timeout: 10000 })
        .toEqual([]);
      expect(model.requests).toHaveLength(0);
    } finally {
      controller.abort();
      await close(server);
      model.close();
    }
  }, 15000);

  it("creates projects and keeps their sessions in separate workspaces", async () => {
    const model = await endpoint("openai", () => "project response");
    const { dir, home } = fixture(model.url);
    vi.stubEnv("BIGCODE_HOME", home);
    execFileSync("git", ["init"], { cwd: dir, stdio: "ignore" });
    const second = join(dir, "second");
    mkdirSync(second);
    const server = localApi(dir);
    const base = await listen(server);
    try {
      const createdResponse = await fetch(base + "/api/projects", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ name: "Second project", path: second }),
      });
      expect(createdResponse.status).toBe(200);
      const created = (await createdResponse.json()) as {
        defaultProjectId: string;
        projects: { id: string; name: string; path: string }[];
      };
      const projectId = created.defaultProjectId;
      expect(created.projects[1]).toMatchObject({ name: "Second project", path: second });

      const status = await fetch(base + "/api/status?projectId=" + projectId);
      expect(await status.json()).toMatchObject({
        workspace: second,
        project: { id: projectId, name: "Second project", path: second },
      });
      const chat = await fetch(base + "/api/chat", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ message: "hello project", projectId }),
      });
      expect(chat.status).toBe(200);
      const frames = parseEvents(await chat.text());
      const started = frames[0] as Extract<ChatFrame, { type: "session" }>;
      expect(started.type).toBe("session");

      const projectSessions = await fetch(base + "/api/sessions?projectId=" + projectId);
      expect((await projectSessions.json()).sessions).toHaveLength(1);
      const defaultSessions = await fetch(base + "/api/sessions?projectId=default");
      expect((await defaultSessions.json()).sessions).toHaveLength(0);
      const history = await fetch(base + "/api/sessions/" + started.sessionId + "?projectId=" + projectId);
      expect((await history.json()).messages).toHaveLength(2);
      expect(model.requests).toHaveLength(1);
    } finally {
      await close(server);
      model.close();
    }
  }, 15000);
});
