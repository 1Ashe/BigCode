import { readFileSync, realpathSync, statSync } from "node:fs";
import { relative } from "node:path";
import { Worker, parentPort, workerData } from "node:worker_threads";

export function readTextFile(path: string) {
  const stats = statSync(path);
  if (!stats.isFile() || stats.size > 16 * 1024 * 1024) throw Error("Expected a text file up to 16 MiB");
  const data = readFileSync(path);
  if (data.includes(0)) throw Error("Binary file");
  return new TextDecoder("utf-8", { fatal: true, ignoreBOM: true }).decode(data);
}

interface Query {
  paths: string[];
  cwd: string;
  pattern: string;
  regex?: boolean;
}

function scan({ paths, cwd, pattern, regex }: Query) {
  const re = regex === false ? null : new RegExp(pattern, "u");
  const hits: string[] = [];
  for (const path of paths) {
    let text: string;
    try {
      // A path approved by the parent may have been replaced since enumeration.
      if (realpathSync.native(path) !== path) continue;
      text = readTextFile(path);
    } catch {
      continue;
    }
    let start = 0,
      n = 1;
    while (start <= text.length) {
      const end = text.indexOf("\n", start);
      const line = text.slice(start, end < 0 ? undefined : end).replace(/\r$/, "");
      if (re ? re.test(line) : line.includes(pattern))
        hits.push(relative(cwd, path) + ":" + n + ":" + line.slice(0, 1000));
      if (hits.length === 500) return hits;
      if (end < 0) break;
      start = end + 1;
      n++;
    }
  }
  return hits;
}

// A single regex can monopolize a thread. Keep the terminal responsive even
// when cancellation happens in the middle of matching a single line.
if (parentPort && workerData?.kind === "bigcode-grep") parentPort.postMessage(scan(workerData.query));

export async function search(query: Query, signal?: AbortSignal, timeout = 30000) {
  signal?.throwIfAborted();
  const worker = new Worker(new URL(import.meta.url), {
    workerData: { kind: "bigcode-grep", query },
    execArgv: [],
  });
  const deadline = AbortSignal.timeout(timeout);
  const stop = signal ? AbortSignal.any([signal, deadline]) : deadline;
  let cancel: () => void = () => {};
  try {
    return await new Promise<string[]>((resolve, reject) => {
      cancel = () =>
        reject(
          Error(deadline.aborted ? "Grep timed out. Narrow the search or use regex=false." : "Cancelled"),
        );
      stop.addEventListener("abort", cancel, { once: true });
      worker.once("message", resolve);
      worker.once("error", reject);
      worker.once("exit", (code) => reject(Error("Grep worker exited early (" + code + ")")));
    });
  } finally {
    stop.removeEventListener("abort", cancel);
    await worker.terminate();
  }
}
