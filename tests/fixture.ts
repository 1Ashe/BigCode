import { mkdtempSync, mkdirSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { afterEach, vi } from "vitest";
import { loadConfig } from "../src/config.js";
import { save } from "../src/files.js";
import { createServer } from "node:http";
import type { AddressInfo } from "node:net";

const roots: string[] = [];
afterEach(() => {
  vi.unstubAllEnvs();
  for (const root of roots.splice(0)) rmSync(root, { recursive: true, force: true, maxRetries: 3 });
});
export function fixture(url = "http://127.0.0.1:1", protocol = "openai", settings: object = {}) {
  const root = mkdtempSync(join(tmpdir(), "bigcode-test-"));
  roots.push(root);
  const home = join(root, "home"),
    dir = join(root, "repo");
  mkdirSync(dir);
  vi.stubEnv("BIGCODE_MODEL", "");
  vi.stubEnv("BIGCODE_TASK_LIST_ID", "");
  save(join(home, "settings.json"), { memory: { auto_extract: false }, ...settings });
  save(join(home, "models.json"), {
    default_model: "local:test",
    providers: { local: { base_url: url, protocol, models: { test: { context_window: 64000 } } } },
  });
  return { root, dir, home, config: loadConfig(dir, home) };
}
export interface Request {
  url: string;
  key: string;
  body: {
    messages: { role: string; content: unknown }[];
    tools?: { name?: string; function?: { name: string } }[];
    model: string;
    system?: unknown;
  };
}
export type Reply = string | { name: string; args: object } | number;
export async function endpoint(protocol: string, reply: (r: Request, index: number) => Reply) {
  const requests: Request[] = [];
  const server = createServer(async (req, res) => {
    let data = "";
    for await (const piece of req) data += piece;
    const request = {
      url: req.url!,
      body: JSON.parse(data),
      key: String(req.headers.authorization ?? req.headers["x-api-key"]),
    };
    const response = reply(request, requests.length);
    requests.push(request);
    if (typeof response === "number") {
      res.writeHead(response, { "content-type": "application/json" });
      res.end(JSON.stringify({ error: { message: "fake failure" } }));
      return;
    }
    const call = typeof response !== "string";
    res.writeHead(200, { "Content-Type": "text/event-stream", Connection: "close" });
    const send = (obj: object, event?: string) =>
      res.write((event ? "event: " + event + "\n" : "") + "data: " + JSON.stringify(obj) + "\n\n");
    if (protocol === "openai") {
      const chunk = (delta: object, finish_reason: string | null = null) =>
        send({
          id: "chatcmpl-1",
          model: "test",
          created: 1,
          object: "chat.completion.chunk",
          choices: [{ index: 0, delta, finish_reason }],
        });
      chunk({
        role: "assistant",
        ...(call
          ? {
              tool_calls: [
                {
                  index: 0,
                  id: "tool_" + requests.length,
                  type: "function",
                  function: { name: response.name, arguments: JSON.stringify(response.args) },
                },
              ],
            }
          : { content: response }),
      });
      chunk({}, call ? "tool_calls" : "stop");
      res.write("data: [DONE]\n\n");
    } else {
      const event = (type: string, data: object) => send({ type, ...data }, type);
      event("message_start", {
        message: {
          id: "msg_1",
          type: "message",
          role: "assistant",
          model: "test",
          content: [],
          stop_reason: null,
          usage: { input_tokens: 5, output_tokens: 1 },
        },
      });
      event("content_block_start", {
        index: 0,
        content_block: call
          ? { type: "tool_use", id: "tool_" + requests.length, name: response.name, input: {} }
          : { type: "text", text: "" },
      });
      event("content_block_delta", {
        index: 0,
        delta: call
          ? { type: "input_json_delta", partial_json: JSON.stringify(response.args) }
          : { type: "text_delta", text: response },
      });
      event("content_block_stop", { index: 0 });
      event("message_delta", {
        delta: { stop_reason: call ? "tool_use" : "end_turn" },
        usage: { output_tokens: 5 },
      });
      event("message_stop", {});
    }
    res.end();
  });
  await new Promise<void>((ok) => server.listen(0, "127.0.0.1", ok));
  return {
    url: "http://127.0.0.1:" + (server.address() as AddressInfo).port,
    requests,
    close: () => {
      server.closeAllConnections();
      server.close();
    },
  };
}
