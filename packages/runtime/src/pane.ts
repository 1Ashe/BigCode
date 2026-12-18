import { execFileSync } from "node:child_process";
import { randomUUID } from "node:crypto";
import { mkdtempSync, rmdirSync } from "node:fs";
import { createServer, type Socket } from "node:net";
import { join } from "node:path";
import { createInterface } from "node:readline";
import { fileURLToPath } from "node:url";
import { once } from "node:events";
import type { Mode } from "@bigcode/core";
import type { Worker } from "./team.js";
import { Tasks } from "./tasks.js";

export interface PaneInit {
  root: string;
  home: string;
  cwd: string;
  state: string;
  team: string;
  name: string;
  type: string;
  model: string;
  list: string;
  mode: Mode;
}
export type PaneRequest =
  | { action: "init"; config: PaneInit; id: string }
  | { action: "prompt"; text: string }
  | { action: "abort" }
  | { action: "close" };
export type PaneResponse = { answer: string } | { error: string };
type Backend = "tmux" | "iterm2";

export function paneArgs(backend: Backend, path: string) {
  const dev = import.meta.url.endsWith(".ts");
  const entry = fileURLToPath(new URL(dev ? "./pane-worker.ts" : "./pane-worker.js", import.meta.url));
  const argv = [process.execPath, ...(dev ? ["--import", import.meta.resolve("tsx")] : []), entry, path];
  if (backend === "tmux") return ["tmux", "split-window", "-d", "-h", ...argv];
  const quote = (s: string) => "'" + s.replaceAll("'", "'\\''") + "'";
  return ["it2", "split-pane", "--command", argv.map(quote).join(" ")];
}

// The pane gets only a private Unix socket path on its command line. Prompts and
// answers stay off terminal command histories. Parent disconnect stops the worker.
export class PaneWorker implements Worker {
  readonly id = "session_" + randomUUID().replaceAll("-", "");
  readonly tasks: Tasks;
  private socket?: Socket;
  private pending?: { resolve: (text: string) => void; reject: (error: Error) => void };
  private disconnected?: Error;
  get closed() {
    return !!this.disconnected;
  }
  constructor(
    readonly backend: Backend,
    readonly init: PaneInit,
  ) {
    this.tasks = new Tasks(init.state, init.list, init.name);
  }
  private request(message: PaneRequest) {
    return new Promise<string>((resolve, reject) => {
      if (!this.socket || this.disconnected) throw this.disconnected ?? Error("Pane not ready");
      if (this.pending) throw Error("Pane is busy");
      this.pending = { resolve, reject };
      this.socket.write(JSON.stringify(message) + "\n");
    });
  }
  async start() {
    if (process.platform === "win32") throw Error("Use in-process on Windows or run inside WSL tmux");
    const dir = mkdtempSync("/tmp/bigcode-");
    const path = join(dir, "worker.sock");
    const server = createServer();
    try {
      server.listen(path);
      await once(server, "listening");
      const [binary, ...args] = paneArgs(this.backend, path);
      execFileSync(binary, args, { stdio: "pipe", timeout: 10000 });
      const [client] = await once(server, "connection", { signal: AbortSignal.timeout(15000) });
      const socket: Socket = (this.socket = client);
      const disconnect = (error: Error) => {
        if (this.disconnected) return;
        this.disconnected = error;
        this.pending?.reject(error);
        this.pending = undefined;
      };
      socket.on("error", disconnect);
      socket.on("close", () => disconnect(Error("Teammate pane closed")));
      const lines = createInterface({ input: socket });
      lines.on("error", disconnect);
      lines.on("line", (line) => {
        try {
          const reply: PaneResponse = JSON.parse(line);
          if ("error" in reply) this.pending?.reject(Error(reply.error));
          else this.pending?.resolve(reply.answer);
          this.pending = undefined;
        } catch {
          socket.destroy(Error("Invalid pane response"));
        }
      });
    } finally {
      server.close();
      rmdirSync(dir);
    }
    const timeout = setTimeout(() => this.socket?.destroy(Error("Pane startup timed out")), 30000);
    try {
      await this.request({ action: "init", config: this.init, id: this.id });
    } finally {
      clearTimeout(timeout);
    }
  }
  async turn(text: string) {
    return this.request({ action: "prompt", text });
  }
  abort() {
    if (this.socket?.writable) this.socket.write(JSON.stringify({ action: "abort" }) + "\n");
  }
  async close() {
    const socket = this.socket;
    if (!socket?.writable) return;
    const closed = once(socket, "close", { signal: AbortSignal.timeout(3000) }).catch(() => {});
    socket.end(JSON.stringify({ action: "close" }) + "\n");
    await closed;
    socket.destroy();
  }
}
