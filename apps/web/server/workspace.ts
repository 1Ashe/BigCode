import { existsSync } from "node:fs";
import { dirname, join, resolve } from "node:path";

export function findWorkspaceRoot(): string {
  const configured = process.env.BIGCODE_WORKSPACE?.trim();
  if (configured) return resolve(configured);

  let directory = process.cwd();
  while (true) {
    if (existsSync(join(directory, "pnpm-workspace.yaml"))) return directory;
    const parent = dirname(directory);
    if (parent === directory) {
      throw new Error("Unable to find pnpm-workspace.yaml above " + process.cwd());
    }
    directory = parent;
  }
}
