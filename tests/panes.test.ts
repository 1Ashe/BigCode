import { execFileSync, spawnSync } from "node:child_process";
import { it, expect, vi } from "vitest";
import { fixture, endpoint } from "./fixture.js";
import { Session } from "@bigcode/runtime";
import { paneArgs } from "@bigcode/runtime";
import { join } from "node:path";

it("passes only argv and a socket path to pane launchers", () => {
  expect(paneArgs("tmux", "/tmp/a b").at(-1)).toBe("/tmp/a b");
  expect(paneArgs("iterm2", "/tmp/a'b").at(-1)).toContain("'/tmp/a'\\''b'");
});
const available = process.platform !== "win32" && spawnSync("tmux", ["-V"]).status === 0;
it.runIf(available)(
  "starts a real tmux worker and sends two turns over its private channel",
  async () => {
    const api = await endpoint("openai", (_, n) => "reply " + n);
    const { root, config } = fixture(api.url, "openai", { teammate_mode: "tmux" });
    const path = join(root, "tmux.sock");
    const tmux = (...args: string[]) =>
      execFileSync("tmux", ["-S", path, ...args], { encoding: "utf8", stdio: "pipe" }).trim();
    const session = new Session(config);
    try {
      const pid = tmux(
        "-f",
        "/dev/null",
        "new-session",
        "-d",
        "-P",
        "-F",
        "#{pid}",
        "-s",
        "test",
        "sleep 60",
      );
      vi.stubEnv("TMUX", path + "," + pid + ",0");
      vi.stubEnv("TMUX_PANE", "%0");
      const call = (name: string, args: object) =>
        session.tools.find((t) => t.name === name)!.execute("test", args);
      await call("TeamCreate", { team_name: "review" });
      await call("Agent", { team_name: "review", name: "reader", description: "inspect", prompt: "first" });
      await session.supervisor.wait();
      expect(session.supervisor.poll().join(" ")).toContain("reply 0");
      expect(tmux("list-panes", "-F", "#{pane_id}").split("\n")).toHaveLength(2);
      await call("SendMessage", { to: "reader", message: "second" });
      await expect.poll(() => api.requests.length, { timeout: 5000 }).toBe(2);
      await session.supervisor.wait();
      expect(session.supervisor.poll().join(" ")).toContain("reply 1");
      expect(JSON.stringify(api.requests[1].body.messages)).toContain("first");
      await call("TeamDelete", { team_name: "review" });
      await expect.poll(() => tmux("list-panes", "-F", "#{pane_id}").split("\n").length).toBe(1);
    } finally {
      await session.close();
      api.close();
      spawnSync("tmux", ["-S", path, "kill-server"]);
    }
  },
  30000,
);
