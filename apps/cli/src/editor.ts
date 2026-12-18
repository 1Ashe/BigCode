import { spawnSync } from "node:child_process";
import { existsSync, mkdirSync } from "node:fs";
import { dirname } from "node:path";
import { stdin } from "node:process";
import { canonical } from "@bigcode/core";

// Respect quoted editor paths and options without passing the file through a shell.
export function editorArgs(command: string, path: string) {
  const parts = existsSync(command)
    ? [command]
    : Array.from(command.matchAll(/"([^"]*)"|'([^']*)'|([^\s"']+)/g), (m) => m[1] ?? m[2] ?? m[3]);
  if (!parts[0]) throw Error("Missing editor executable");
  return [...parts, path];
}
export function openPlan(path: string) {
  const editor = process.env.VISUAL || process.env.EDITOR;
  if (!editor || !stdin.isTTY) return "Plan file " + path;
  if (canonical(path) !== path) throw Error("Unexpected plan file link");
  mkdirSync(dirname(path), { recursive: true });
  const [program, ...args] = editorArgs(editor, path);
  const raw = stdin.isRaw;
  if (raw) stdin.setRawMode(false);
  try {
    const proc = spawnSync(program, args, { stdio: "inherit" });
    if (proc.error) throw proc.error;
    if (proc.status !== 0) throw Error("Editor exited with status " + proc.status);
    return "Opened " + path;
  } finally {
    if (raw) stdin.setRawMode(true);
  }
}
