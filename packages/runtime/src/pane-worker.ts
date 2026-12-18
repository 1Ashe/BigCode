import { connect } from "node:net";
import { createInterface } from "node:readline";
import { loadConfig } from "@bigcode/core";
import { errorText } from "@bigcode/core";
import { Session } from "./session.js";
import { Team } from "./team.js";
import { Extensions } from "./extensions.js";
import type { PaneRequest, PaneResponse } from "./pane.js";

const socket = connect(process.argv[2]);
const lines = createInterface({ input: socket });
let session: Session | undefined;
let stopped = false;
let running = Promise.resolve();
function send(value: PaneResponse) {
  if (socket.writable) socket.write(JSON.stringify(value) + "\n");
}
function stop() {
  if (stopped) return;
  stopped = true;
  session?.abort();
  lines.close();
  void running.finally(async () => {
    try {
      await session?.close();
    } finally {
      socket.end();
    }
  });
}
async function handle(message: PaneRequest) {
  if (stopped) return;
  if (message.action === "init" && !session) {
    const a = message.config;
    const config = loadConfig(a.root, a.home);
    const child = new Extensions(config).agents.get(a.type);
    if (!child || config.state !== a.state) throw Error("Teammate configuration changed");
    session = new Session(
      {
        ...config,
        cwd: a.cwd,
        repo: a.cwd === config.cwd ? config.repo : a.cwd,
        workspace: a.cwd === config.cwd ? config.workspace : [],
      },
      {
        workerId: message.id,
        model: a.model,
        list: a.list,
        member: a.name,
        team: new Team(config.state, a.team),
        child,
        output: (e) => {
          if (e.event_type === "stream")
            process.stdout.write(String(e.text).replace(/[\x00-\x09\x0b-\x1f\x7f-\x9f]/g, ""));
          if (e.event_type === "tool_started")
            console.log("\n• " + String(e.tool_name).replace(/[^\w.-]/g, ""));
          if (e.event_type === "turn_completed") console.log();
        },
      },
    );
    session.policy.mode = a.mode;
    session.hooks.prompts.add(
      "You are " +
        a.name +
        " on team " +
        a.team +
        ". Claim tasks with TaskUpdate, mark completed work, and send results to lead.",
    );
    await session.start();
    console.log("BigCode · " + a.name);
    send({ answer: "ready" });
  } else if (message.action === "prompt" && session) {
    send({ answer: await session.turn(message.text) });
  } else throw Error("Expected an initialized teammate");
}
lines.on("line", (line) => {
  let message: PaneRequest;
  try {
    message = JSON.parse(line);
  } catch {
    stop();
    return;
  }
  if (message.action === "abort") session?.abort();
  else if (message.action === "close") stop();
  else running = running.then(() => handle(message)).catch((e) => send({ error: errorText(e) }));
});
lines.on("error", stop);
socket.on("error", stop);
socket.on("close", stop);
process.on("SIGINT", stop);
process.on("SIGTERM", stop);
