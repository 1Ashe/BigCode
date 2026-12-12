import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { StdioClientTransport } from "@modelcontextprotocol/sdk/client/stdio.js";
import { StreamableHTTPClientTransport } from "@modelcontextprotocol/sdk/client/streamableHttp.js";
import { SSEClientTransport } from "@modelcontextprotocol/sdk/client/sse.js";
import { errorText } from "./files.js";
import type { Extensions } from "./extensions.js";
import { result, type Tool } from "./tools.js";

const clean = (s: string) => s.replace(/[^a-zA-Z0-9_-]/g, "_");
export class Mcp {
  clients: Client[] = [];
  tools: Tool[] = [];
  errors: string[] = [];
  constructor(readonly ext: Extensions) {}
  async discover(timeout = 10000) {
    await this.close();
    this.errors = [];
    if (!this.ext.config.mcpEnabled) return;
    await Promise.all(
      Object.entries(this.ext.servers).map(async ([name, s]) => {
        if (!s.enabled) return;
        const client = new Client({ name: "bigcode", version: "0.2.0" });
        try {
          const signal = AbortSignal.timeout(timeout);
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
          await client.connect(transport, { timeout, signal });
          let cursor: string | undefined;
          const tools: Tool[] = [];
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
                    { signal },
                  );
                  return { ...result(r.content ?? r), isError: !!r.isError };
                },
              });
            }
            cursor = page.nextCursor;
          } while (cursor);
          this.clients.push(client);
          this.tools.push(...tools);
        } catch (e) {
          this.errors.push(name + " " + errorText(e));
          await client.close().catch(() => {});
        }
      }),
    );
  }
  async close() {
    await Promise.allSettled(this.clients.splice(0).map((c) => c.close()));
    this.tools = [];
  }
}
