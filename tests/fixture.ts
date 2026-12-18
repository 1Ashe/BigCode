import { mkdtempSync, mkdirSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { afterEach, vi } from "vitest";
import { loadConfig } from "@bigcode/core";
import { save } from "@bigcode/core";
import { createServer, type Server } from "node:http";
import type { AddressInfo } from "node:net";

const roots: string[] = [];
// The OS can allocate ephemeral ports that Fetch intentionally blocks (for
// example 6000, 6667 and 10080). Keep test endpoints on Fetch-safe ports.
const blockedPorts = new Set([
  1, 7, 9, 11, 13, 15, 17, 19, 20, 21, 22, 23, 25, 37, 42, 43, 53, 69, 77, 79, 87, 95, 101, 102, 103, 104,
  109, 110, 111, 113, 115, 117, 119, 123, 135, 137, 139, 143, 161, 179, 389, 427, 465, 512, 513, 514, 515,
  526, 530, 531, 532, 540, 548, 554, 556, 563, 587, 601, 636, 989, 990, 993, 995, 1719, 1720, 1723, 2049,
  3659, 4045, 4190, 5060, 5061, 6000, 6566, 6665, 6666, 6667, 6668, 6669, 6679, 6697, 10080,
]);

export async function listenLocal(server: Server): Promise<string> {
  for (let attempt = 0; attempt < 20; attempt += 1) {
    await new Promise<void>((resolve, reject) => {
      server.once("error", reject);
      server.listen(0, "127.0.0.1", () => {
        server.off("error", reject);
        resolve();
      });
    });
    const port = (server.address() as AddressInfo).port;
    if (!blockedPorts.has(port)) return "http://127.0.0.1:" + port;
    await new Promise<void>((resolve, reject) =>
      server.close((error) => (error ? reject(error) : resolve())),
    );
  }
  throw new Error("Unable to allocate a Fetch-safe test port");
}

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
    input?: unknown[];
    stream_options?: { include_usage?: boolean };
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
    if (protocol === "openai-responses") {
      const id = `resp_${requests.length}`;
      const item = call
        ? {
            type: "function_call",
            id: `fc_${id}`,
            call_id: `call_${id}`,
            name: response.name,
            arguments: JSON.stringify(response.args),
          }
        : {
            type: "message",
            id: `msg_${id}`,
            role: "assistant",
            content: [{ type: "output_text", text: response }],
          };
      const emit = (type: string, payload: object) => send({ type, ...payload }, type);
      emit("response.created", { response: { id, status: "in_progress" } });
      emit("response.output_item.added", { output_index: 0, item: { ...item, content: [], arguments: "" } });
      if (!call) emit("response.output_text.delta", { output_index: 0, content_index: 0, delta: response });
      emit("response.output_item.done", { output_index: 0, item });
      emit("response.completed", {
        response: {
          id,
          status: "completed",
          output: [item],
          usage: {
            input_tokens: 100,
            input_tokens_details: { cached_tokens: 80 },
            output_tokens: 20,
            total_tokens: 120,
          },
        },
      });
    } else if (protocol === "openai") {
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
      send({
        id: "chatcmpl-1",
        model: "test",
        object: "chat.completion.chunk",
        choices: [],
        usage: {
          prompt_tokens: 100,
          completion_tokens: 20,
          total_tokens: 120,
          prompt_cache_hit_tokens: 80,
          prompt_cache_miss_tokens: 20,
        },
      });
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
  const url = await listenLocal(server);
  return {
    url,
    requests,
    close: () => {
      server.closeAllConnections();
      server.close();
    },
  };
}
