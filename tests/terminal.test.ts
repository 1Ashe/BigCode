import { editorArgs } from "../apps/cli/src/editor.js";
import { expect, it } from "vitest";
import { fixture } from "./fixture.js";
import { complete, PromptHistory, safe } from "../apps/cli/src/terminal.js";
import { atomic, read } from "@bigcode/core";
import { join } from "node:path";
it("completes slash commands, arguments, and user skills", () => {
  const choices = (line: string) => complete(line, ["/plan [prompt]", "/permission [mode]"], ["repo-map"])[0];
  expect(choices("/pl")).toEqual(["/plan", "/plan open"]);
  expect(choices("/permission ac")).toEqual(["/permission acceptEdits"]);
  expect(choices("/skill info r")).toEqual(["/skill info repo-map"]);
  expect(choices("normal")).toEqual([]);
});
it("persists prompt history and omits secret-looking inputs", () => {
  const { config } = fixture();
  const path = join(config.state, "repl_history");
  atomic(path, "\n# 2025\n+older\n");
  const history = new PromptHistory(config.state);
  history.add("newer");
  history.add(" private");
  history.add("api_key=abc");
  expect(new PromptHistory(config.state).read()).toEqual(["newer", "older"]);
  expect(read(path)).not.toContain("abc");
});
it("strips terminal controls without erasing Unicode content", () => {
  expect(safe("\x1b[2J中文\r\n\x07")).toBe("[2J中文\n");
});
it("opens plan paths as literal arguments with a quoted editor", () => {
  const editor = String.raw`"C:\Program Files\Editor\app.exe" --wait`;
  expect(editorArgs(editor, "A & B.md")).toEqual([
    "C:\\Program Files\\Editor\\app.exe",
    "--wait",
    "A & B.md",
  ]);
});
