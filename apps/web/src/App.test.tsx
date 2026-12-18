import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, describe, expect, it, vi } from "vitest";
import App from "./App";
import { streamChat } from "./api";
import { ChatMessage } from "./components/ChatMessage";
import { SettingsDialog } from "./components/SettingsDialog";
import { Sidebar } from "./components/Sidebar";
import { friendlyError } from "./errors";
import { RequestGeneration } from "./request-generation";
import type { ChatMessage as Message } from "./types";

afterEach(() => vi.unstubAllGlobals());

describe("BigCode Web", () => {
  it("renders a focused chat welcome without an IDE workbench", () => {
    const html = renderToStaticMarkup(<App />);
    expect(html).toContain("开始一个新对话");
    expect(html).toContain("新建会话");
    expect(html).toContain("新建项目");
    expect(html).toContain("模型与设置");
    expect(html).toContain("给 BigCode 发送消息");
    expect(html).not.toContain("文件树");
    expect(html).not.toContain("终端面板");
  });

  it("renders project workspaces and the settings entry", () => {
    const html = renderToStaticMarkup(
      <Sidebar
        open
        sessions={[]}
        projects={[{ id: "default", name: "默认项目", path: "G:\\BigCode", createdAt: 1 }]}
        currentProjectId="default"
        onClose={() => undefined}
        onNew={() => undefined}
        onSelect={() => undefined}
        onSelectProject={() => undefined}
        onNewProject={() => undefined}
        onOpenSettings={() => undefined}
      />,
    );
    expect(html).toContain("默认项目");
    expect(html).toContain("G:\\BigCode");
    expect(html).toContain("模型与设置");
  });

  it("renders the model settings workflow without exposing secrets", () => {
    const html = renderToStaticMarkup(
      <SettingsDialog open onClose={() => undefined} onSaved={() => undefined} />,
    );
    expect(html).toContain("模型设置");
    expect(html).toContain("添加供应商");
    expect(html).toContain("配置仅保存在本地");
    expect(html).not.toContain("api_key");
  });

  it("turns TLS and credential failures into actionable Chinese messages", () => {
    expect(
      friendlyError(
        "Connection error: self-signed certificate in certificate chain (SELF_SIGNED_CERT_IN_CHAIN)",
      ),
    ).toContain("HTTPS 证书");
    expect(friendlyError("Missing environment variable DEEPSEEK_API_KEY")).toContain("模型 API Key");
    expect(friendlyError("Request failed with HTTP 401")).toContain("拒绝了凭据");
    expect(friendlyError("some internal detail")).toBe("some internal detail");
  });

  it("renders assistant markdown and lightweight tool status", () => {
    const message: Message = {
      id: "assistant-test",
      role: "assistant",
      content: "**检查完成**\n\n```sh\npnpm test\n```",
      timestamp: Date.now(),
      tools: [{ id: "tool-1", name: "Bash", status: "done", durationMs: 125 }],
    };
    const html = renderToStaticMarkup(<ChatMessage message={message} />);
    expect(html).toContain("<strong>检查完成</strong>");
    expect(html).toContain("pnpm test");
    expect(html).toContain("Bash");
    expect(html).toContain("125 ms");
  });

  it("accepts only the newest history request", () => {
    const generation = new RequestGeneration();
    const first = generation.next();
    const second = generation.next();
    expect(generation.isCurrent(first)).toBe(false);
    expect(generation.isCurrent(second)).toBe(true);
    generation.next();
    expect(generation.isCurrent(second)).toBe(false);
  });

  it("requires a terminal SSE frame instead of accepting a truncated answer", async () => {
    vi.stubGlobal(
      "fetch",
      vi
        .fn()
        .mockResolvedValue(
          new Response('data: {"type":"session","sessionId":"session_a","model":"local:test"}\n\n'),
        ),
    );
    await expect(
      streamChat({
        message: "test",
        signal: new AbortController().signal,
        onSession: vi.fn(),
        onEvent: vi.fn(),
      }),
    ).rejects.toThrow("连接在回复完成前中断");
  });

  it("completes SSE normally and surfaces server errors", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response('data: {"type":"done"}\n\n')));
    await expect(
      streamChat({
        message: "test",
        signal: new AbortController().signal,
        onSession: vi.fn(),
        onEvent: vi.fn(),
      }),
    ).resolves.toBeUndefined();

    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(new Response('data: {"type":"error","message":"model failed"}\n\n')),
    );
    await expect(
      streamChat({
        message: "test",
        signal: new AbortController().signal,
        onSession: vi.fn(),
        onEvent: vi.fn(),
      }),
    ).rejects.toThrow("model failed");
  });
});
