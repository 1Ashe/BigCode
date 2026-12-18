import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { StdioClientTransport } from "@modelcontextprotocol/sdk/client/stdio.js";
import { StreamableHTTPClientTransport } from "@modelcontextprotocol/sdk/client/streamableHttp.js";
import { SSEClientTransport } from "@modelcontextprotocol/sdk/client/sse.js";
import { errorText } from "@bigcode/core";
import type { Extensions } from "./extensions.js";
import { z } from "zod";
import { result, type Tool, tool, str } from "@bigcode/core";

const clean = (s: string) => s.replace(/[^a-zA-Z0-9_-]/g, "_");
export class Mcp {
  clients: Client[] = [];
  tools: Tool[] = [];
  errors: string[] = [];
  resources: { server: string; name: string; uri: string }[] = [];
  prompts: { server: string; name: string }[] = [];
  constructor(readonly ext: Extensions) {}
  async discover(limit?: number, parentSignal?: AbortSignal) {
    await this.close();
    parentSignal?.throwIfAborted();
    this.errors = [];
    if (!this.ext.config.mcpEnabled) return;
    await Promise.all(
      Object.entries(this.ext.servers).map(async ([name, s]) => {
        if (!s.enabled) return;
        const client = new Client({ name: "bigcode", version: "0.2.0" });
        let closeTransport: (() => Promise<void>) | undefined;
        try {
          const timeout = limit ?? Math.ceil((s.timeout ?? 10) * 1000);
          const timeoutSignal = AbortSignal.timeout(timeout);
          const signal = parentSignal ? AbortSignal.any([timeoutSignal, parentSignal]) : timeoutSignal;
          const options = { requestInit: { headers: s.headers } };
          const transport = s.command
            ? new StdioClientTransport({
                command: s.command,
                args: s.args,
                env: s.env,
                cwd: this.ext.config.cwd,
                stderr: "pipe",
              })
            : (s.type ?? s.transport) === "sse"
              ? new SSEClientTransport(new URL(s.url!), options)
              : new StreamableHTTPClientTransport(new URL(s.url!), options);
          if (transport instanceof StdioClientTransport) transport.stderr?.on("data", () => {});
          // Client.connect may start close() without awaiting it on initialization
          // failure. Keep one shared completion promise so cleanup really waits
          // for the child, rather than a second close seeing an empty process.
          const originalClose = transport.close.bind(transport);
          let closing: Promise<void> | undefined;
          closeTransport = () => (closing ??= originalClose());
          transport.close = closeTransport;
          await client.connect(transport, { timeout, signal });
          let cursor: string | undefined;
          const tools: Tool[] = [];
          const caps = client.getServerCapabilities();
          if (caps?.tools)
            do {
              const page = await client.listTools({ cursor }, { timeout, signal });
              for (const spec of page.tools) {
                const id = "mcp__" + clean(name) + "__" + clean(spec.name);
                if ([...tools, ...this.tools].some((t) => t.name === id))
                  throw Error("Duplicate MCP tool " + id);
                tools.push({
                  kind: "mcp",
                  name: id,
                  label: id,
                  description: spec.description ?? id,
                  parameters: spec.inputSchema,
                  execute: async (_, args, signal) => {
                    const r = await client.callTool(
                      { name: spec.name, arguments: args as Record<string, unknown> },
                      undefined,
                      { signal, timeout },
                    );
                    return { ...result(r.content ?? r), isError: !!r.isError };
                  },
                });
              }
              cursor = page.nextCursor;
            } while (cursor);
          const resources: typeof this.resources = [],
            prompts: typeof this.prompts = [];
          if (caps?.resources) {
            do {
              const page = await client.listResources({ cursor }, { signal, timeout });
              for (const r of page.resources) resources.push({ server: name, name: r.name, uri: r.uri });
              cursor = page.nextCursor;
            } while (cursor);
            tools.push(
              tool(
                "mcp__" + clean(name) + "__read_resource",
                "mcp",
                "Read a listed resource. " +
                  resources
                    .map((r) => r.uri)
                    .join(", ")
                    .slice(0, 1500),
                z.object({ uri: str }),
                ({ uri }, signal) => {
                  if (!resources.some((r) => r.uri === uri)) throw Error("Unknown resource");
                  return client.readResource({ uri }, { signal, timeout });
                },
              ),
            );
          }
          if (caps?.prompts) {
            do {
              const page = await client.listPrompts({ cursor }, { signal, timeout });
              for (const p of page.prompts) prompts.push({ server: name, name: p.name });
              cursor = page.nextCursor;
            } while (cursor);
            tools.push(
              tool(
                "mcp__" + clean(name) + "__get_prompt",
                "mcp",
                "Get a listed prompt. " +
                  prompts
                    .map((p) => p.name)
                    .join(", ")
                    .slice(0, 1500),
                z.object({ name: str, arguments: z.record(str, z.string()).optional() }),
                (args, signal) => {
                  if (!prompts.some((p) => p.name === args.name)) throw Error("Unknown prompt");
                  return client.getPrompt(args, { signal, timeout });
                },
              ),
            );
          }
          const seen = new Set(this.tools.map((t) => t.name));
          for (const t of tools) {
            if (seen.has(t.name)) throw Error("Duplicate MCP tool " + t.name);
            seen.add(t.name);
          }
          this.resources.push(...resources);
          this.prompts.push(...prompts);
          this.clients.push(client);
          this.tools.push(...tools);
        } catch (e) {
          this.errors.push(name + " " + errorText(e));
          await client.close().catch(() => {});
          await closeTransport?.().catch(() => {});
        }
      }),
    );
  }
  async close() {
    await Promise.allSettled(this.clients.splice(0).map((c) => c.close()));
    this.tools = [];
    this.resources = [];
    this.prompts = [];
  }
}
