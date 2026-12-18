import { spawn, spawnSync } from "node:child_process";
import { existsSync, statSync } from "node:fs";
import { join } from "node:path";
import { matches, type Policy } from "./tools.js";
const windows = process.platform === "win32";
const gitBash = join(process.env.ProgramFiles ?? "C:\\Program Files", "Git", "bin", "bash.exe");
const bash = windows && existsSync(gitBash) ? gitBash : "bash";
export const hasSandbox =
  process.platform === "linux" &&
  spawnSync("bwrap", ["--ro-bind", "/", "/", "--unshare-net", "--", "true"], { timeout: 3000 }).status === 0;

export function shellCommand(p: Policy, command: string, disable = false) {
  const s = p.config.settings.sandbox;
  const args = ["-c", command];
  const excluded = s.excluded_commands.some((x) => matches(x, command));
  if (s.enabled && (disable || excluded || !hasSandbox)) {
    if (!s.allow_unsandboxed_commands || (s.fail_if_unavailable && !hasSandbox))
      throw Error("Required sandbox unavailable or disabled");
  }
  if (!s.enabled || !hasSandbox || disable || excluded) return [bash, ...args];
  const mounts = ["--ro-bind", "/", "/", "--dev", "/dev", "--proc", "/proc", "--tmpfs", "/tmp"];
  for (const path of [p.cwd, ...s.filesystem.allow_write.map((x) => p.path(x))])
    mounts.push("--bind", path, path);
  for (const path of s.filesystem.deny_write.map((x) => p.path(x))) mounts.push("--ro-bind", path, path);
  for (const path of s.filesystem.deny_read.map((x) => p.path(x)))
    if (existsSync(path))
      mounts.push(...(statSync(path).isDirectory() ? ["--tmpfs", path] : ["--ro-bind", "/dev/null", path]));
  return [
    "bwrap",
    "--die-with-parent",
    "--unshare-net",
    "--unshare-pid",
    ...mounts,
    "--chdir",
    p.cwd,
    "--",
    bash,
    ...args,
  ];
}
export function runProcess(
  argv: string[],
  cwd: string,
  seconds: number,
  signal?: AbortSignal,
  progress?: (s: string) => void,
  env = process.env,
) {
  signal?.throwIfAborted();
  return new Promise<string>((ok, fail) => {
    const child = spawn(argv[0], argv.slice(1), {
      cwd,
      env,
      detached: !windows,
      windowsHide: true,
      stdio: ["ignore", "pipe", "pipe"],
    });
    let output = "",
      reason = "";
    const stop = (why: string) => {
      reason = why;
      if (!child.pid) return;
      if (windows)
        spawnSync("taskkill", ["/pid", String(child.pid), "/T", "/F"], { windowsHide: true, timeout: 3000 });
      else
        try {
          process.kill(-child.pid, "SIGKILL");
        } catch {
          child.kill("SIGKILL");
        }
    };
    const abort = () => stop("Cancelled");
    const timer = setTimeout(() => stop("Command timed out"), seconds * 1000);
    signal?.addEventListener("abort", abort, { once: true });
    for (const stream of [child.stdout, child.stderr]) {
      stream.setEncoding("utf8");
      stream.on("data", (chunk: string) => {
        if (reason) return;
        output += chunk;
        progress?.(chunk.slice(-4096));
        if (output.length > 8_000_000) stop("Output exceeds 8 MB");
      });
    }
    child.once("error", fail);
    child.once("close", (code) => {
      clearTimeout(timer);
      signal?.removeEventListener("abort", abort);
      if (reason || code !== 0) fail(Error((reason || "Exit " + code) + "\n" + output.slice(-8000)));
      else ok(output);
    });
  });
}
