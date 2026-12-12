#!/usr/bin/env node
import { Command, Option } from "commander";
import { createInterface } from "node:readline/promises";
import { stdin, stdout, stderr } from "node:process";
import { loadConfig, modes, selectModel, type Config, type Mode } from "./config.js";
import { connect } from "./model.js";
import { sessions } from "./history.js";
import { memory } from "./context.js";
import { errorText } from "./files.js";
import { Extensions } from "./extensions.js";
import { Mcp } from "./mcp.js";
import { Session, type Event } from "./session.js";
import { hasSandbox } from "./process.js";
import { Terminal, StatusLine, safe } from "./terminal.js";

const cli = new Command("bigcode")
  .description("Interactive BigCode coding agent")
  .version("0.2.0")
  .argument("[command]", "repl | run | resume | doctor", "repl")
  .argument("[arg]", "prompt or session id")
  .option("--cwd <dir>", "workspace", ".")
  .option("--model <ref>", "provider:model")
  .option("--non-interactive", "deny permission prompts")
  .addOption(new Option("--event-stream <format>", "run output").choices(["off", "jsonl"]).default("off"))
  .option("--no-probe", "skip model and MCP connectivity checks")
  .option("--timeout <seconds>", "doctor timeout", Number, 10)
  .parse();
const opts = cli.opts(),
  [command = "repl", arg] = cli.args;
const json = opts.eventStream === "jsonl";
const help = [
  "/help [command]",
  "/exit",
  "/clear",
  "/doctor [--no-probe] [--timeout seconds]",
  "/status",
  "/plan [prompt]",
  "/compact",
  "/session",
  "/mcp [discover]",
  "/skill [list|info <name>|reload|active|clear]",
  "/permission [mode]",
  "/memory",
  "/worktree <create|list|enter|exit|status>",
];
const aliases: Record<string, string> = {
  quit: "exit",
  q: "exit",
  h: "help",
  "?": "help",
  cls: "clear",
  diag: "doctor",
  s: "status",
  p: "plan",
  c: "compact",
  sess: "session",
  skills: "skill",
  perm: "permission",
  mem: "memory",
  wt: "worktree",
};
const statusLine = new StatusLine();
let reported = false;
function render(e: Event) {
  if (e.event_type === "error") reported = true;
  if (json) {
    stdout.write(JSON.stringify(e) + "\n");
    return;
  }
  statusLine.update(e);
  if (e.event_type === "stream") stdout.write(safe(String(e.text)));
  if (e.event_type === "tool_started" && !stderr.isTTY)
    stderr.write("\n• " + safe(String(e.tool_name)) + "\n");
  if (e.event_type === "tool_completed" && e.is_error)
    stderr.write("  " + safe(String(e.tool_name)) + " failed\n");
  else if (e.event_type === "tool_completed" && stderr.isTTY)
    stderr.write("  ✓ " + safe(String(e.tool_name)) + " · " + e.duration_ms + " ms\n");
  if (e.event_type === "error") stderr.write(safe(String(e.message)) + "\n");
  if (e.event_type === "turn_completed") {
    stdout.write("\n");
    if (e.stop_reason !== "end_turn") stderr.write("Stopped: " + String(e.stop_reason) + "\n");
  }
  if (
    e.event_type === "status" &&
    ["agent_completed", "agent_failed", "mcp_error"].includes(String(e.status))
  )
    stderr.write(safe(JSON.stringify(e.metadata)) + "\n");
}
async function doctor(config: Config, ref: string | undefined, probe: boolean, timeout: number) {
  if (!(timeout > 0 && timeout < 3600)) throw Error("Invalid timeout");
  const ext = new Extensions(config);
  console.log(
    "BigCode 0.2.0 · Node " + process.version + "\nWorkspace " + config.cwd + "\nHome " + config.home,
  );
  console.log(
    "Skills " +
      ext.skills.size +
      " · Agents " +
      ext.agents.size +
      " · Hooks " +
      ext.hooks.length +
      " · MCP " +
      Object.keys(ext.servers).length,
  );
  console.log(
    "Bash sandbox " +
      (config.settings.sandbox.enabled ? (hasSandbox ? "available" : "unavailable") : "disabled"),
  );
  const errors: string[] = [];
  try {
    const selected = selectModel(config, ref),
      connection = connect(selected);
    console.log("Model " + selected.ref + " · " + connection.model.api);
    connection.key();
    if (probe) await connection.complete("Reply OK.", AbortSignal.timeout(timeout * 1000), 16);
  } catch (e) {
    errors.push(errorText(e));
  }
  if (probe) {
    const mcp = new Mcp(ext);
    try {
      await mcp.discover(timeout * 1000);
      errors.push(...mcp.errors);
    } finally {
      await mcp.close();
    }
  }
  if (
    config.settings.sandbox.enabled &&
    !hasSandbox &&
    (config.settings.sandbox.fail_if_unavailable || !config.settings.sandbox.allow_unsandboxed_commands)
  )
    errors.push("Required sandbox unavailable");
  if (errors.length) throw Error(errors.join("\n"));
  console.log(probe ? "Checks passed" : "Configuration OK (probes skipped)");
}
async function slash(s: Session, line: string) {
  const [token, ...args] = line.slice(1).trim().split(/\s+/);
  const [action, name, base] = args;
  const key = Object.hasOwn(aliases, token) ? aliases[token] : token;
  const print = (value: unknown) =>
    console.log(safe(typeof value === "string" ? value : JSON.stringify(value, null, 2)));
  await s.hooks.fire("command_execute", "", {}, line);
  switch (key) {
    case "help":
      print(
        [
          ...help,
          ...[...s.ext.skills.values()]
            .filter((d) => d["user-invocable"] !== false)
            .map((d) => "/" + d.name + " " + d.description),
        ]
          .filter((x) => !action || x.startsWith("/" + action))
          .join("\n"),
      );
      break;
    case "exit":
      return true;
    case "clear":
      console.clear();
      break;
    case "session":
      print({
        session_id: s.id,
        transcript: s.history.file,
        task_list_id: s.tasks.listId,
        messages: s.agent.state.messages.length,
      });
      break;
    case "status":
      print({
        model: s.ref,
        cwd: s.policy.cwd,
        permissions: s.policy.mode,
        tools: s.tools.map((t) => t.name),
        team: s.supervisor.team?.name,
        members: s.supervisor.members,
        active_agents: s.supervisor.active,
        usage: s.usage,
      });
      break;
    case "doctor":
      await doctor(
        s.config,
        s.ref,
        !args.includes("--no-probe"),
        args.includes("--timeout") ? Number(args[args.indexOf("--timeout") + 1]) : 10,
      );
      break;
    case "plan": {
      print(s.planning.enter());
      if (action && action !== "open") await s.turn(args.join(" "));
      else print(s.planning.show());
      break;
    }
    case "compact":
      print((await s.compact()) ? "Compacted" : "No earlier history to compact");
      break;
    case "memory":
      print(memory(s.policy) || "No memory yet");
      break;
    case "permission":
      if (action) {
        if (!modes.includes(action as Mode)) throw Error("Modes: " + modes.join(", "));
        if (action === "plan") s.planning.enter();
        else s.policy.mode = action as Mode;
      }
      print(s.policy.mode);
      break;
    case "mcp":
      if (action === "discover") await s.discover();
      print({
        tools: s.mcp.tools.map((t) => t.name),
        resources: s.mcp.resources,
        prompts: s.mcp.prompts,
        errors: s.mcp.errors,
      });
      break;
    case "skill":
      if (action === "reload") {
        s.ext.reload();
        await s.discover();
      }
      if (action === "clear") s.ext.clear();
      print(
        action === "info"
          ? (s.ext.skills.get(name) ?? "Unknown skill")
          : action === "active"
            ? [...s.ext.active]
            : [...s.ext.skills.keys()],
      );
      break;
    case "worktree":
      if (action === "create" && name) print(s.trees.enter(name, true, base));
      else if (action === "enter" && name) print(s.trees.enter(name, false));
      else if (action === "list") print(s.trees.list());
      else if (action === "status") print(s.trees.status());
      else if (action === "exit") print(s.trees.exit(args.includes("--remove"), args.includes("--discard")));
      else print(help.at(-1));
      break;
    default: {
      const answer = await s.skill(token, args.join(" "));
      if (answer) print(answer);
    }
  }
  return false;
}
async function main() {
  if (!["repl", "run", "resume", "doctor"].includes(command)) throw Error("Unknown command " + command);
  if (json && command !== "run") throw Error("--event-stream requires run");
  const config = loadConfig(opts.cwd);
  if (command === "doctor") return doctor(config, opts.model, opts.probe, opts.timeout);
  if (command === "resume" && !arg) {
    const rows = sessions(config.state);
    console.log(rows.length ? "id\tupdated_at\tmodel\tmessages\tcwd" : "No resumable sessions.");
    for (const row of rows)
      console.log(
        [
          row.session_id,
          new Date(row.updated_at * 1000).toLocaleString(),
          row.model,
          row.message_count,
          row.cwd,
        ].join("\t"),
      );
    return;
  }
  if (command === "run" && !arg?.trim()) throw Error("bigcode run requires a prompt argument");
  let session: Session | undefined;
  let terminal: Terminal | undefined;
  const cancel = () => {
    if (session?.agent.state.isStreaming || session?.supervisor.active) session.abort();
    else terminal?.close();
  };
  process.on("SIGINT", cancel);
  const piped =
    !stdin.isTTY && command !== "run" ? createInterface({ input: stdin, terminal: false }) : undefined;
  const lines = piped?.[Symbol.asyncIterator]();
  try {
    if (stdin.isTTY && (command !== "run" || (!opts.nonInteractive && !json)))
      terminal = new Terminal(config.state, help, statusLine, cancel);
    const s = (session = new Session(config, {
      model: opts.model,
      resume: command === "resume" ? arg : undefined,
      ask: terminal && !opts.nonInteractive && !json ? terminal.ask.bind(terminal) : undefined,
      output: render,
    }));
    terminal?.bind(s);
    await s.start();
    if (command === "run") {
      await s.turn(arg);
      await s.supervisor.wait();
      return;
    }
    if (terminal) console.log("BigCode · " + s.ref + " · " + s.id + " · /help");

    while (true) {
      let line: string;
      if (lines) {
        const next = await lines.next();
        if (next.done) break;
        line = next.value;
      } else {
        const next = await terminal!.next(s);
        if (next === undefined) break;
        line = next;
      }
      line = line.trim();
      if (!line) continue;
      reported = false;
      try {
        if (line.startsWith("/")) {
          if (await slash(s, line)) break;
        } else await s.turn(line);
      } catch (e) {
        if (!reported) stderr.write(safe(errorText(e)) + "\n");
      }
    }
  } finally {
    process.off("SIGINT", cancel);
    piped?.close();
    terminal?.close();
    await session?.close();
  }
}
main().catch((e) => {
  if (!reported) {
    if (json)
      console.log(
        JSON.stringify({
          schema_version: 1,
          event_type: "error",
          session_id: "",
          message: errorText(e),
          timestamp: Date.now() / 1000,
          metadata: {},
        }),
      );
    else stderr.write(safe(errorText(e)) + "\n");
  }
  process.exitCode = 1;
});
