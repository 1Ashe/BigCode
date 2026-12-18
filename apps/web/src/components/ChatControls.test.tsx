// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { ModelPicker } from "./ModelPicker";
import { UsageBar } from "./UsageBar";
import { ChatMessage } from "./ChatMessage";
import type { ChatModel } from "../types";

afterEach(cleanup);
const models: ChatModel[] = [
  {
    ref: "a:one",
    provider: "a",
    id: "one",
    contextWindow: 1000000,
    thinking: true,
    thinkingLevel: "medium",
    thinkingLevels: ["high", "low", "max", "medium", "xhigh"],
  },
  { ref: "a:alternate", provider: "a", id: "alternate", contextWindow: 128000, thinking: false, thinkingLevels: [] },
  { ref: "b:two", provider: "b", id: "two", contextWindow: 128000, thinking: false, thinkingLevels: [] },
];

it("selects a model and one of its supported thinking levels from the composer picker", () => {
  const onChange = vi.fn();
  const view = render(
    <ModelPicker
      models={models}
      value="a:one"
      thinkingLevel="medium"
      onChange={onChange}
      onManage={vi.fn()}
    />,
  );
  expect(view.container.querySelector(".model-picker-trigger-level")?.textContent).toBe("Medium");
  fireEvent.click(screen.getByRole("button", { name: "选择模型：one" }));
  expect(view.container.querySelector(".model-picker-trigger svg")).toBeNull();
  expect(view.container.querySelector(".model-picker-trigger-label")?.textContent).toBe("选择模型");
  expect(view.container.querySelector(".model-picker-trigger-level")).toBeNull();
  expect(screen.queryByRole("textbox", { name: "搜索模型" })).toBeNull();
  expect(screen.queryByText("Ctrl+T")).toBeNull();
  expect(screen.queryByRole("button", { name: "管理模型" })).toBeNull();
  expect(view.container.querySelectorAll(".thinking-level-dots i")).toHaveLength(6);
  fireEvent.keyDown(screen.getByRole("button", { name: "one · a" }), { key: "ArrowDown" });
  expect(onChange).toHaveBeenCalledWith("a:alternate", "off");
  fireEvent.keyDown(screen.getByRole("slider", { name: "思考强度" }), { key: "ArrowUp" });
  expect(onChange).toHaveBeenCalledWith("a:one", "high");
  fireEvent.change(screen.getByRole("slider", { name: "思考强度" }), { target: { value: "5" } });
  expect(onChange).toHaveBeenCalledWith("a:one", "max");
  view.rerender(
    <ModelPicker models={models} value="a:one" thinkingLevel="max" onChange={onChange} onManage={vi.fn()} />,
  );
  expect(view.container.querySelector(".thinking-control.is-max")).toBeTruthy();
  expect(view.container.querySelector(".thinking-slider-thumb")).toBeTruthy();
  expect(view.container.querySelectorAll(".thinking-particles i").length).toBeGreaterThan(0);
  fireEvent.keyDown(document, { key: "Escape" });
  expect(view.container.querySelector(".model-picker-trigger-label")?.textContent).toBe("one");
  expect(view.container.querySelector(".model-picker-trigger-level")?.textContent).toBe("Max");
  fireEvent.click(screen.getByRole("button", { name: "选择模型：one" }));
  fireEvent.click(screen.getByRole("button", { name: "选择供应商：a" }));
  expect(screen.getByRole("button", { name: "管理模型" })).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "选择供应商 b" }));
  expect(screen.getByRole("group", { name: "b" })).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "two · b" }));
  expect(onChange).toHaveBeenCalledWith("b:two", "off");
  view.rerender(
    <ModelPicker models={models} value="b:two" thinkingLevel="off" onChange={onChange} onManage={vi.fn()} />,
  );
  expect(screen.queryByRole("slider", { name: "思考强度" })).toBeNull();
  fireEvent.keyDown(document, { key: "Escape" });
  expect(screen.queryByRole("dialog")).toBeNull();
  expect(view.container.querySelector(".model-picker-trigger-label")?.textContent).toBe("two");
  expect(view.container.querySelector(".model-picker-trigger-level")?.textContent).toBe("Off");
});

it("shows actual usage, explicitly estimated context structure, and unknown metrics honestly", () => {
  const view = render(<UsageBar sending={false} contextWindow={128000} />);
  expect(screen.getByText("TPS 待生成")).toBeTruthy();
  expect(screen.getByText("缓存命中 待生成")).toBeTruthy();
  expect(screen.getByRole("button", { name: /上下文 0 \/ 128,000/ })).toBeTruthy();
  view.rerender(<UsageBar sending hasMessages contextWindow={128000} />);
  expect(screen.getByText("TPS 统计中")).toBeTruthy();
  view.rerender(<UsageBar sending={false} hasMessages contextWindow={128000} />);
  expect(screen.getByText("缓存命中 未上报")).toBeTruthy();
  view.rerender(
    <UsageBar
      sending={false}
      metrics={{
        usage: { input: 20, output: 100, cacheRead: 80, cacheWrite: 0, totalTokens: 200 },
        tps: 53,
        cacheHitRate: 0.8,
        generationMs: 1886,
        requestCount: 2,
      }}
      context={{
        window: 1000,
        estimated: true,
        estimatedTokens: 250,
        breakdown: [
          { id: "messages", label: "消息", tokens: 200 },
          { id: "systemPrompt", label: "系统提示", tokens: 50 },
        ],
      }}
    />,
  );
  expect(screen.getByText("TPS 53.0")).toBeTruthy();
  expect(screen.getByText("缓存命中 80.0%")).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: /上下文 约 25.0%/ }));
  expect(screen.getByText("按消息大小估算，并非供应商精确计数")).toBeTruthy();
  expect(screen.getByText("消息")).toBeTruthy();
  expect(screen.getByText("200 · 80.0%")).toBeTruthy();
});

it("keeps real thinking and tool output collapsed vertically with copy and time in the footer", () => {
  const { container } = render(
    <ChatMessage
      message={{
        id: "assistant",
        role: "assistant",
        content: "完成",
        timestamp: 1700000000000,
        process: [
          { id: "think", kind: "thinking", text: "先检查", status: "done", durationMs: 1000 },
          { id: "tool", kind: "tool", name: "Read", text: "文件内容", status: "done", durationMs: 5 },
        ],
      }}
    />,
  );
  const rows = container.querySelectorAll(".message-process > details");
  expect(rows).toHaveLength(2);
  expect(rows[0].hasAttribute("open")).toBe(false);
  expect(container.querySelector(".message-footer button")?.getAttribute("aria-label")).toBe("复制回复");
  expect(container.querySelector(".message-footer time")?.getAttribute("datetime")).toBe(
    "2023-11-14T22:13:20.000Z",
  );
});

it("renders intermediate Markdown between process entries without repeating it at the bottom", () => {
  const { container } = render(
    <ChatMessage
      message={{
        id: "assistant-timeline",
        role: "assistant",
        content: "中间 **回复**\n\n最后回复",
        timestamp: 1,
        timeline: [
          { id: "think", kind: "thinking", text: "先检查", status: "done" },
          { id: "response:0", kind: "text", text: "中间 **回复**" },
          { id: "tool", kind: "tool", name: "Read", text: "文件内容", status: "done" },
          { id: "response:1", kind: "text", text: "最后回复" },
        ],
      }}
    />,
  );
  const items = container.querySelectorAll(".message-timeline > *");
  expect(items).toHaveLength(4);
  expect(items[0].tagName).toBe("DETAILS");
  expect(items[0].querySelector("summary")?.textContent).toContain("思考");
  expect(items[1].classList.contains("message-timeline-text")).toBe(true);
  expect(items[2].tagName).toBe("DETAILS");
  expect(items[3].classList.contains("message-timeline-text")).toBe(true);
  expect(
    Array.from(container.querySelectorAll(".message-timeline-text")).some((element) =>
      element.textContent?.includes("先检查"),
    ),
  ).toBe(false);
  expect(screen.getAllByText("最后回复")).toHaveLength(1);
  expect(container.querySelector(".message-timeline-text strong")?.textContent).toBe("回复");
});
