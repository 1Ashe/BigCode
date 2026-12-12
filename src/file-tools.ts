import { existsSync, readFileSync, statSync, writeFileSync, mkdirSync } from "node:fs";
import { dirname, relative, resolve, join } from "node:path";
import glob from "fast-glob";
import { z } from "zod";
import { atomic, canonical, hash, inside, locked } from "./files.js";
import { str, result, tool, type Policy } from "./tools.js";
import { runProcess, shellCommand } from "./process.js";

function file(path: string) {
  const stats = statSync(path);
  if (!stats.isFile() || stats.size > 16 * 1024 * 1024) throw Error("Expected a text file up to 16 MiB");
  const data = readFileSync(path);
  if (data.includes(0)) throw Error("Binary file");
  return new TextDecoder("utf-8", { fatal: true, ignoreBOM: true }).decode(data);
}
export function fileTools(p: Policy) {
  const snapshots = new Map<string, string>();
  // Serialize the read/compare/replace sequence across in-process and pane workers.
  function mutate<T>(name: string, signal: AbortSignal | undefined, fn: (path: string) => T) {
    const path = p.path(name);
    const key = hash(process.platform === "win32" ? path.toLowerCase() : path);
    return locked(join(p.config.state, "file-locks", key), () => {
      signal?.throwIfAborted();
      if (p.path(name) !== path) throw Error("File target changed while waiting for lock");
      return fn(path);
    });
  }
  const ranges = new Map<string, { digest: string; spans: [number, number][] }>();
  function record(path: string, text: string, offset: number, end: number, total: number, visible: boolean) {
    const digest = hash(text);
    const prior = ranges.get(path);
    if (snapshots.get(path) === digest && visible) return;
    snapshots.delete(path);
    const spans = prior?.digest === digest ? prior.spans : [];
    if (visible && end > offset) spans.push([offset, end]);
    spans.sort((a, b) => a[0] - b[0]);
    let cursor = 0;
    for (const [first, last] of spans) {
      if (first > cursor) break;
      cursor = Math.max(last, cursor);
    }
    if (cursor >= total) {
      snapshots.set(path, digest);
      ranges.delete(path);
    } else ranges.set(path, { digest, spans });
  }
  function current(path: string) {
    const text = file(path);
    if (hash(text) !== snapshots.get(path))
      throw Error("Read the current file before editing. It is unread or changed.");
    return text;
  }
  function store(path: string, text: string, create = false) {
    if (create) {
      mkdirSync(dirname(path), { recursive: true });
      writeFileSync(path, text, { flag: "wx" });
    } else atomic(path, text);
    ranges.delete(path);
    snapshots.set(path, hash(text));
    return { path, bytes: Buffer.byteLength(text) };
  }
  async function candidates(root: string, pattern: string, signal?: AbortSignal) {
    if (/^[!/\\]|^[a-z]:|(^|[\\/])\.\.([\\/]|$)/i.test(pattern))
      throw Error("Use a relative glob under path");
    if (statSync(root).isFile()) return [root];
    const files: string[] = [];
    for await (const entry of glob.stream(pattern, {
      cwd: root,
      onlyFiles: true,
      dot: true,
      followSymbolicLinks: false,
      ignore: ["**/.git/**", "**/node_modules/**"],
      absolute: true,
    })) {
      signal?.throwIfAborted();
      const path = canonical(String(entry));
      if (inside(root, path) && p.fileAllowed(path, "Read")) files.push(path);
      if (files.length >= 10000) break;
    }
    return files.sort();
  }
  return [
    tool(
      "Read",
      "read",
      "Read UTF-8 with zero-based offset and optional line limit. Read all lines in smaller ranges if truncated before editing.",
      z.object({
        file_path: str,
        offset: z.int().nonnegative().optional(),
        limit: z.int().positive().optional(),
      }),
      ({ file_path, offset, limit }) => {
        const path = p.path(file_path),
          text = file(path);
        const lines = text.split(/\r?\n/);
        const start = offset ?? 0;
        const end = Math.min(lines.length, start + (limit ?? lines.length));
        const output = lines
          .slice(start, end)
          .map((s, i) => String(start + i + 1) + "\t" + s)
          .join("\n");
        record(path, text, start, end, lines.length, output.length <= 24000);
        return output;
      },
    ),
    tool(
      "Write",
      "write",
      "Create a file or overwrite one you have read.",
      z.object({ file_path: str, content: z.string() }),
      (a, signal) =>
        mutate(a.file_path, signal, (path) => {
          const create = !existsSync(path);
          if (!create) current(path);
          return store(path, a.content, create);
        }),
    ),
    tool(
      "Edit",
      "write",
      "Replace an exact unique string in a previously read file.",
      z.object({
        file_path: str,
        old_string: str,
        new_string: z.string(),
        replace_all: z.boolean().optional(),
      }),
      (a, signal) =>
        mutate(a.file_path, signal, (path) => {
          const text = current(path);
          const adapt = (s: string) => (text.includes("\r\n") ? s.replace(/\r?\n/g, "\r\n") : s);
          const parts = text.split(adapt(a.old_string));
          if (parts.length < 2) throw Error("No exact match");
          if (parts.length > 2 && !a.replace_all)
            throw Error("Ambiguous match. Supply more context or replace_all");
          return { ...store(path, parts.join(adapt(a.new_string))), replacements: parts.length - 1 };
        }),
    ),
    tool(
      "Glob",
      "read",
      "List matching files relative to a directory.",
      z.object({ pattern: str, path: str.optional() }),
      async (a, signal) =>
        (await candidates(p.path(a.path ?? "."), a.pattern, signal))
          .filter((path) => p.fileAllowed(path, "Glob"))
          .map((path) => relative(p.cwd, path)),
    ),
    tool(
      "Grep",
      "read",
      "Search text files. Use regex=false for literal search.",
      z.object({ pattern: str, path: str.optional(), glob: str.optional(), regex: z.boolean().optional() }),
      async (a, signal) => {
        const paths = await candidates(p.path(a.path ?? "."), a.glob ?? "**/*", signal);
        const re = a.regex === false ? null : new RegExp(a.pattern, "u");
        const hits: string[] = [];
        for (const path of paths) {
          signal?.throwIfAborted();
          if (!p.fileAllowed(path, "Grep") || !p.fileAllowed(path, "Read")) continue;
          let lines: string[];
          try {
            lines = file(resolve(path)).split(/\r?\n/);
          } catch {
            continue;
          }
          for (const [n, s] of lines.entries()) {
            if (re ? re.test(s) : s.includes(a.pattern))
              hits.push(relative(p.cwd, path) + ":" + (n + 1) + ":" + s.slice(0, 1000));
            if (hits.length === 500) return hits;
          }
        }
        return hits;
      },
    ),
    tool(
      "Bash",
      "bash",
      "Run a Bash command in the workspace. Timeout is in seconds.",
      z.object({
        command: str,
        timeout: z.int().min(1).max(600).optional(),
        dangerously_disable_sandbox: z.boolean().optional(),
      }),
      (a, signal, update) =>
        runProcess(
          shellCommand(p, a.command, a.dangerously_disable_sandbox),
          p.cwd,
          a.timeout ?? 30,
          signal,
          (s) => update?.(result(s)),
        ),
    ),
  ];
}
