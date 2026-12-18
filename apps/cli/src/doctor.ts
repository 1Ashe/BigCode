import { accessSync, constants, existsSync } from "node:fs";
import { dirname } from "node:path";
import { selectModel, type Config } from "@bigcode/core";
import { errorText } from "@bigcode/core";
import { Extensions } from "@bigcode/runtime";
import { Mcp } from "@bigcode/runtime";
import { connect } from "@bigcode/core";
import { hasSandbox } from "@bigcode/core";
import { safe } from "./terminal.js";

export async function doctor(config: Config, ref: string | undefined, probe: boolean, timeout: number) {
  if (!(timeout > 0 && timeout < 3600)) throw Error("Invalid timeout");
  const milliseconds = Math.ceil(timeout * 1000);
  const errors: string[] = [];
  const info = (message: string) => console.log(safe(message));
  const problem = (name: string, e: unknown) => errors.push(name + " · " + errorText(e));
  const ext = new Extensions(config);
  info("BigCode 0.2.0 · Node " + process.version + "\nWorkspace " + config.cwd + "\nHome " + config.home);
  info(
    "Repository " + config.repo + "\nConfiguration " + config.roots.filter((d) => existsSync(d)).join(", "),
  );
  try {
    accessSync(config.cwd, constants.R_OK);
    let state = config.state;
    while (!existsSync(state) && dirname(state) !== state) state = dirname(state);
    accessSync(state, constants.W_OK);
  } catch (e) {
    problem("Workspace or session storage", e);
  }
  info(
    "Skills " +
      ext.skills.size +
      " · Agents " +
      ext.agents.size +
      " · Plugins " +
      ext.plugins.length +
      " · Hooks " +
      ext.hooks.length,
  );
  info(
    "Permissions " +
      config.settings.permissions.mode +
      " · Bash sandbox " +
      (config.settings.sandbox.enabled ? (hasSandbox ? "available" : "unavailable") : "disabled"),
  );
  const sandbox = config.settings.sandbox;
  if (sandbox.enabled && !hasSandbox && (sandbox.fail_if_unavailable || !sandbox.allow_unsandboxed_commands))
    errors.push("Required sandbox unavailable");
  try {
    const model = selectModel(config, ref),
      connection = connect(model);
    info("Model " + model.ref + " · " + connection.model.api + " · " + new URL(model.provider.base_url).host);
    info(
      "Context " +
        connection.model.contextWindow +
        " · Output " +
        connection.model.maxTokens +
        " · Tools " +
        connection.tools +
        " · Thinking " +
        !!connection.thinking,
    );
    connection.key();
    if (probe) await connection.complete("Reply OK.", AbortSignal.timeout(milliseconds), 16);
  } catch (e) {
    problem("Model", e);
  }
  const servers = Object.entries(ext.servers).filter(([, s]) => s.enabled);
  info("MCP " + (config.mcpEnabled ? servers.length + " enabled" : "disabled"));
  if (config.mcpEnabled) {
    for (const [name, s] of servers) {
      if (!s.command && !s.url) errors.push("MCP " + name + " needs a command or URL");
      if (s.url && !URL.canParse(s.url)) errors.push("MCP " + name + " has an invalid URL");
    }
  }
  if (probe && config.mcpEnabled) {
    const mcp = new Mcp(ext);
    try {
      await mcp.discover(milliseconds);
      info(
        "MCP tools " +
          mcp.tools.length +
          " · Resources " +
          mcp.resources.length +
          " · Prompts " +
          mcp.prompts.length,
      );
      errors.push(...mcp.errors);
      const search = config.settings.web_search;
      if (search && !mcp.tools.some((t) => t.name === search.mcp_tool))
        errors.push("Missing search tool " + search.mcp_tool);
    } finally {
      await mcp.close();
    }
  }
  if (errors.length) throw Error(safe(errors.join("\n")));
  info(probe ? "Checks passed" : "Configuration OK (probes skipped)");
}
