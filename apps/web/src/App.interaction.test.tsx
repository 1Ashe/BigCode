// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import App from "./App";

const api = vi.hoisted(() => ({
  getProjects: vi.fn(),
  getStatus: vi.fn(),
  getSessions: vi.fn(),
  getSession: vi.fn(),
  getChatModels: vi.fn(),
  setDefaultProject: vi.fn(),
  abortChat: vi.fn(),
  streamChat: vi.fn(),
}));
vi.mock("./api", async (original) => ({
  ...(await original<typeof import("./api")>()),
  ...api,
}));

beforeEach(() => {
  vi.clearAllMocks();
  const project = { id: "default", name: "Test project", path: "/test", createdAt: 1 };
  api.getProjects.mockResolvedValue({ version: 1, defaultProjectId: "default", projects: [project] });
  api.getStatus.mockResolvedValue({ model: "local:test", workspace: "/test", version: "0.2.0", project });
  api.getSessions.mockResolvedValue([]);
  api.getChatModels.mockResolvedValue({
    defaultModel: "local:test",
    models: [
      {
        ref: "local:test",
        provider: "local",
        id: "test",
        contextWindow: 64000,
        thinking: false,
        thinkingLevels: [],
      },
      {
        ref: "local:reasoner",
        provider: "local",
        id: "reasoner",
        contextWindow: 1000000,
        thinking: true,
        thinkingLevel: "medium",
        thinkingLevels: ["low", "medium", "high"],
      },
    ],
  });
  HTMLElement.prototype.scrollIntoView = vi.fn();
});
afterEach(cleanup);

it("renders one actionable connection failure even when the server emits and throws the same error", async () => {
  const raw = "Connection error: self-signed certificate in certificate chain (SELF_SIGNED_CERT_IN_CHAIN)";
  api.streamChat.mockImplementation(async (options) => {
    options.onEvent({ event_type: "error", message: raw });
    throw new Error(raw);
  });
  render(<App />);
  await screen.findByText("local:test", { selector: "strong" });
  fireEvent.change(screen.getByRole("textbox", { name: "给 BigCode 发送消息" }), {
    target: { value: "你好" },
  });
  fireEvent.click(screen.getByRole("button", { name: "发送消息" }));
  await waitFor(() => expect(screen.getAllByText(/无法安全连接到模型服务/)).toHaveLength(1));
  expect(screen.queryByRole("alert")).toBeNull();
  expect(screen.queryByText(/SELF_SIGNED_CERT_IN_CHAIN/)).toBeNull();
});

it("shows the resumed session model instead of pretending it uses the new-chat default", async () => {
  api.getSessions.mockResolvedValue([
    { id: "session_old", title: "旧对话", model: "other:session-model", updatedAt: 1, messageCount: 1 },
  ]);
  api.getSession.mockResolvedValue({
    session: { id: "session_old", model: "other:session-model" },
    messages: [{ id: "user-old", role: "user", content: "旧对话内容", timestamp: 1 }],
  });
  render(<App />);
  fireEvent.click(await screen.findByRole("button", { name: /旧对话/ }));
  await screen.findByText("旧对话内容", { selector: ".message-content" });
  expect(screen.getByText("other:session-model", { selector: ".header-model" })).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "新建会话" }));
  expect(screen.getByText("local:test", { selector: ".header-model" })).toBeTruthy();
});

it("sends the composer model and strength, and presents ordered process plus reported metrics", async () => {
  api.streamChat.mockImplementation(async (options) => {
    options.onSession({ sessionId: "session_test", model: options.model });
    options.onEvent({ event_type: "thinking_start", thinking_id: "1" });
    options.onEvent({ event_type: "thinking_delta", thinking_id: "1", text: "先检查文件" });
    options.onEvent({ event_type: "thinking_end", thinking_id: "1", duration_ms: 1000 });
    options.onEvent({
      event_type: "tool_started",
      tool_use_id: "t",
      tool_name: "Read",
      args: { path: "test.ts" },
    });
    options.onEvent({
      event_type: "tool_completed",
      tool_use_id: "t",
      tool_name: "Read",
      output: "文件内容",
      duration_ms: 2,
    });
    options.onEvent({ event_type: "stream", text: "完成检查" });
    options.onEvent({
      event_type: "metrics",
      metrics: {
        usage: { input: 20, cacheRead: 80, cacheWrite: 0, output: 100, totalTokens: 200 },
        tps: 50,
        cacheHitRate: 0.8,
        generationMs: 2000,
        requestCount: 1,
        context: {
          estimated: true,
          window: 1000000,
          estimatedTokens: 2000,
          breakdown: [{ id: "messages", label: "消息", tokens: 2000 }],
        },
      },
    });
    options.onEvent({ event_type: "turn_completed", assistant_text: "完成检查" });
  });
  const { container } = render(<App />);
  fireEvent.click(await screen.findByRole("button", { name: "选择模型：test" }));
  fireEvent.click(screen.getByRole("button", { name: "reasoner · local" }));
  fireEvent.change(screen.getByRole("slider", { name: "思考强度" }), { target: { value: "3" } });
  fireEvent.keyDown(document, { key: "Escape" });
  fireEvent.change(screen.getByRole("textbox", { name: "给 BigCode 发送消息" }), {
    target: { value: "检查文件" },
  });
  fireEvent.click(screen.getByRole("button", { name: "发送消息" }));
  await screen.findByText("完成检查", { selector: ".message-content p" });
  expect(api.streamChat).toHaveBeenCalledWith(
    expect.objectContaining({ model: "local:reasoner", thinkingLevel: "high" }),
  );
  expect(container.querySelectorAll(".message-process > details")).toHaveLength(2);
  expect(screen.getByText("TPS 50.0")).toBeTruthy();
  expect(screen.getByText("缓存命中 80.0%")).toBeTruthy();
  expect(screen.getByRole("button", { name: "复制回复" }).closest("footer")).toBeTruthy();
  expect(container.querySelector(".assistant-message .message-footer time")).toBeTruthy();
});

it("explains an outdated backend instead of silently showing an empty model picker", async () => {
  api.getChatModels.mockRejectedValue(
    new Error(
      "当前 Web 服务版本过旧，无法切换模型或获取用量。请停止旧服务，执行 pnpm build && pnpm start:web 后刷新。",
    ),
  );
  render(<App />);
  await screen.findByRole("alert");
  expect(screen.getByRole("alert").textContent).toContain("Web 服务版本过旧");
  expect(screen.getByRole("button", { name: "发送消息" }).hasAttribute("disabled")).toBe(true);
  fireEvent.click(screen.getByRole("button", { name: "重试" }));
  await waitFor(() => expect(api.getChatModels).toHaveBeenCalledTimes(2));
});
