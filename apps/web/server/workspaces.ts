import { existsSync, realpathSync, statSync } from "node:fs";
import { basename, isAbsolute, join } from "node:path";
import { randomUUID } from "node:crypto";
import { locked, readJson, save } from "@bigcode/core";

export interface WorkspaceProject {
  id: string;
  name: string;
  path: string;
  createdAt: number;
}

export interface WorkspaceRegistry {
  version: 1;
  defaultProjectId: string;
  projects: WorkspaceProject[];
}

export class WorkspaceError extends Error {}

export class WorkspaceStore {
  private readonly file: string;

  constructor(
    private readonly home: string,
    private readonly fallback: string,
  ) {
    this.file = join(home, "workspaces.json");
  }

  private read(): WorkspaceRegistry {
    if (!existsSync(this.file)) {
      const path = realpathSync.native(this.fallback);
      return {
        version: 1,
        defaultProjectId: "default",
        projects: [{ id: "default", name: basename(path), path, createdAt: Date.now() }],
      };
    }
    const registry = readJson<WorkspaceRegistry>(this.file, {} as WorkspaceRegistry);
    if (
      registry.version !== 1 ||
      !Array.isArray(registry.projects) ||
      registry.projects.length === 0 ||
      !registry.projects.some((project) => project.id === registry.defaultProjectId)
    )
      throw new WorkspaceError(
        "Invalid workspaces.json: a version 1 registry with a default project is required",
      );
    return registry;
  }

  async list(): Promise<WorkspaceRegistry> {
    return this.read();
  }

  async get(id?: string): Promise<WorkspaceProject> {
    const registry = this.read();
    const selected = id ?? registry.defaultProjectId;
    const project = registry.projects.find((candidate) => candidate.id === selected);
    if (!project) throw new WorkspaceError("Unknown project " + selected);
    return project;
  }

  async create(input: { name?: string; path?: string }): Promise<WorkspaceRegistry> {
    if (!input.path || !isAbsolute(input.path))
      throw new WorkspaceError("Project path must be an absolute directory");
    let path: string;
    try {
      path = realpathSync.native(input.path);
      if (!statSync(path).isDirectory()) throw new WorkspaceError("Project path must be a directory");
    } catch (error) {
      if (error instanceof WorkspaceError) throw error;
      throw new WorkspaceError("Project directory does not exist: " + input.path);
    }
    return locked(join(this.home, ".workspaces-lock"), () => {
      const registry = this.read();
      const existing = registry.projects.find((project) => project.path === path);
      if (existing) {
        registry.defaultProjectId = existing.id;
      } else {
        const name = input.name?.trim() || basename(path);
        if (!name) throw new WorkspaceError("Project name is required");
        const project = {
          id: "project_" + randomUUID().replaceAll("-", ""),
          name,
          path,
          createdAt: Date.now(),
        };
        registry.projects.push(project);
        registry.defaultProjectId = project.id;
      }
      save(this.file, registry);
      return registry;
    });
  }

  async setDefault(id: string): Promise<WorkspaceRegistry> {
    return locked(join(this.home, ".workspaces-lock"), () => {
      const registry = this.read();
      if (!registry.projects.some((project) => project.id === id))
        throw new WorkspaceError("Unknown project " + id);
      registry.defaultProjectId = id;
      save(this.file, registry);
      return registry;
    });
  }
}
