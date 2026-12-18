import { dirname, join, resolve } from "node:path";
import { existsSync, statSync } from "node:fs";
import { canonical, inside, read } from "@bigcode/core";
import type { Policy } from "@bigcode/core";

// Share one budget across the include graph. A nested file never changes its
// original trust boundary, even when it is inside another Git checkout.
export function instructions(p: Policy) {
  const { repo, home, cwd } = p.config;
  const workspace = p.cwd === cwd ? repo : p.cwd;
  const files = [
    join(workspace, "BIGCODE.md"),
    join(workspace, ".bigcode", "BIGCODE.md"),
    join(home, "BIGCODE.md"),
    join(p.cwd, "BIGCODE.md"),
  ];
  const output: string[] = [];
  let remaining = 40000,
    visits = 0;
  function push(line: string) {
    output.push(line.slice(0, remaining));
    remaining -= line.length + 1;
  }
  function expand(path: string, root: string, ancestors: Set<string>) {
    if (remaining <= 0 || ++visits > 128) return;
    if (!existsSync(path) || !statSync(path).isFile()) {
      if (ancestors.size) push("<!-- @include skipped: file not found -->");
      return;
    }
    const file = canonical(path);
    if (!inside(root, file) || !p.fileAllowed(file, "Read")) {
      push("<!-- @include blocked: restricted path -->");
      return;
    }
    if (ancestors.size > 5 || ancestors.has(file)) {
      push("<!-- @include skipped: cycle or depth limit -->");
      return;
    }
    if (statSync(file).size > 2_000_000) {
      push("<!-- @include skipped: file too large -->");
      return;
    }
    ancestors.add(file);
    for (const line of read(file).split(/\r?\n/)) {
      if (remaining <= 0) break;
      const match = /^@include\s+(.+)$/.exec(line.trim());
      if (match) expand(resolve(dirname(file), match[1]), root, ancestors);
      else push(line);
    }
    ancestors.delete(file);
  }
  for (const path of new Set(files))
    expand(path, canonical(path === join(home, "BIGCODE.md") ? home : workspace), new Set());
  return output.join("\n");
}
