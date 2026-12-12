import { it, expect, vi } from "vitest";
import { fixture } from "./fixture.js";
import { Session, type Event } from "../src/session.js";
import type { Message } from "@earendil-works/pi-ai";
import { read } from "../src/files.js";
import { textOf } from "../src/model.js";

const user = (content: string): Message => ({ role: "user", content, timestamp: Date.now() });
it("archives aggregate output, reuses artifacts, and leaves the transcript intact", async () => {
  const { config } = fixture(undefined, undefined, { compact: { auto_compact_enabled: false } });
  const s = new Session(config);
  const large = "log ".repeat(5000);
  const input = Array.from({ length: 10 }, (_, n): Message => ({
    role: "toolResult",
    toolCallId: "tool" + n,
    toolName: "Bash",
    timestamp: Date.now(),
    isError: false,
    content: [{ type: "text", text: large }],
  }));
  const prepare = () => s.context.prepare(input, [], []);
  const first = await prepare();
  const second = await prepare();
  const preview = textOf(first.messages[1]);
  expect(preview).toBe(textOf(second.messages[1]));
  expect(read(preview.match(/Full output: ([^\]]+)/)![1])).toBe(large);
  expect(textOf(input[0])).toBe(large);
  expect(textOf(first.messages.at(-1)!)).toBe(large);
});
it("bounds retries after failed summaries and lets a manual retry recover", async () => {
  const { config } = fixture(undefined, undefined, {
    compact: { fast_trigger_ratio: 0.01, auto_max_failures: 1, auto_keep_tokens: 30 },
  });
  const s = new Session(config);
  const messages = [user("long ".repeat(1000)), user("current")];
  const complete = vi
    .spyOn(s.connection, "complete")
    .mockRejectedValueOnce(Error("failed"))
    .mockResolvedValue("summary");
  for (let n = 0; n < 2; n++) expect((await s.context.prepare(messages, [], [])).changed).toBe(false);
  expect(complete).toHaveBeenCalledTimes(1);
  expect((await s.context.prepare(messages, [], [], true)).changed).toBe(true);
  expect(s.context.failures).toBe(0);
});
it("reports a blocked request before submitting an oversized prompt", async () => {
  const { config } = fixture();
  const events: Event[] = [];
  const s = new Session(config, { output: (e) => events.push(e) });
  await expect(s.context.prepare([user("x".repeat(300000))], [], [])).rejects.toThrow("budget");
  expect(events.at(-1)?.status).toBe("context_compaction_blocked");
});
