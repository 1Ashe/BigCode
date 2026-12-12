import { createHash, randomUUID } from "node:crypto";
import { dirname, join, relative, isAbsolute, resolve, sep } from "node:path";
import {
  existsSync,
  mkdirSync,
  readFileSync,
  realpathSync,
  renameSync,
  writeFileSync,
  lstatSync,
  statSync,
} from "node:fs";
import lockfile from "proper-lockfile";

export const hash = (s: string | Buffer) => createHash("sha256").update(s).digest("hex");
export const slug = (s: string, fallback = "default") =>
  s
    .trim()
    .replace(/[^a-zA-Z0-9_-]+/g, "-")
    .replace(/^-+|-+$/g, "")
    .slice(0, 128) || fallback;
export const errorText = (e: unknown) => (e instanceof Error ? e.message : String(e));
export const read = (path: string) => readFileSync(path, "utf8").replace(/^\uFEFF/, "");
export const optional = (path: string) => (existsSync(path) ? read(path) : "");
export function readJson<T>(path: string, fallback: T): T {
  if (!existsSync(path)) return fallback;
  try {
    return JSON.parse(read(path));
  } catch (e) {
    throw Error(path + " " + errorText(e));
  }
}
export function atomic(path: string, data: string) {
  mkdirSync(dirname(path), { recursive: true });
  const tmp = join(dirname(path), "." + randomUUID() + ".tmp");
  const mode = existsSync(path) ? statSync(path).mode & 0o777 : 0o600;
  writeFileSync(tmp, data, { flag: "wx", mode });
  renameSync(tmp, path);
}
export const save = (path: string, data: unknown) => atomic(path, JSON.stringify(data, null, 2) + "\n");
export async function locked<T>(dir: string, fn: () => T) {
  mkdirSync(dir, { recursive: true });
  const release = await lockfile.lock(dir, {
    lockfilePath: join(dir, ".ts-lock"),
    retries: { retries: 100, minTimeout: 10, maxTimeout: 80, randomize: true },
  });
  try {
    return await fn();
  } finally {
    await release();
  }
}
export function inside(root: string, path: string) {
  const rel = relative(root, path);
  return !isAbsolute(rel) && rel !== ".." && !rel.startsWith(".." + sep);
}
// Resolve the nearest existing ancestor, including directory junctions. Reject dangling links.
export function canonical(path: string): string {
  let parent = resolve(path);
  while (!lstatSync(parent, { throwIfNoEntry: false })) {
    const next = dirname(parent);
    if (next === parent) throw Error("Missing volume");
    parent = next;
  }
  return resolve(realpathSync.native(parent), relative(parent, path));
}
export function confined(root: string, name: string) {
  const path = canonical(resolve(root, name));
  if (!inside(canonical(root), path)) throw Error("Path escapes " + root);
  return path;
}
