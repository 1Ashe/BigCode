import { mkdtempSync, mkdirSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { afterEach, describe, expect, it } from "vitest";
import { WorkspaceError, WorkspaceStore } from "./workspaces.js";

const roots: string[] = [];
afterEach(() => {
  for (const root of roots.splice(0)) rmSync(root, { recursive: true, force: true });
});

describe("WorkspaceStore", () => {
  it("uses the fallback workspace and makes a new project the default", async () => {
    const root = mkdtempSync(join(tmpdir(), "bigcode-workspaces-"));
    roots.push(root);
    const home = join(root, "home");
    const first = join(root, "first");
    const second = join(root, "second");
    mkdirSync(first);
    mkdirSync(second);
    const store = new WorkspaceStore(home, first);

    expect((await store.get()).path).toBe(first);
    const created = await store.create({ name: "Second project", path: second });
    expect(created.projects).toHaveLength(2);
    expect(created.defaultProjectId).toBe(created.projects[1].id);
    expect((await store.get()).name).toBe("Second project");

    await store.setDefault("default");
    expect((await store.get()).path).toBe(first);
    expect((await store.list()).projects.map((project) => project.path)).toEqual([first, second]);
  });

  it("rejects missing and relative project directories", async () => {
    const root = mkdtempSync(join(tmpdir(), "bigcode-workspaces-"));
    roots.push(root);
    const store = new WorkspaceStore(join(root, "home"), root);
    await expect(store.create({ path: "relative/path" })).rejects.toThrow(WorkspaceError);
    await expect(store.create({ path: join(root, "missing") })).rejects.toThrow(WorkspaceError);
  });
});
