// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { SettingsDialog } from "./SettingsDialog";
import type { ModelEditor, ModelRegistryView } from "../types";

const api = vi.hoisted(() => ({
  getModelConfig: vi.fn(),
  saveModelConfig: vi.fn(),
  discoverModels: vi.fn(),
  getModelDefaults: vi.fn(),
}));
vi.mock("../api", () => api);

const model: ModelEditor = {
  key: "gpt-test",
  id: "gpt-test",
  contextWindow: 1000000,
  maxOutputTokens: 128000,
  autoConfig: true,
  input: ["text", "image"],
  thinking: true,
  thinkingLevel: "medium",
  thinkingLevels: ["low", "medium", "high", "xhigh", "max"],
  capabilities: { supports_tools: true, supports_images: true },
};

function config(): ModelRegistryView {
  return {
    revision: "revision-test",
    defaultModel: "example:gpt-test",
    providers: [
      {
        name: "example",
        baseUrl: "https://example.invalid/v1",
        protocol: "openai",
        hasApiKey: true,
        models: [{ ...model }],
      },
    ],
  };
}

beforeEach(() => {
  vi.clearAllMocks();
  api.getModelConfig.mockImplementation(async () => config());
  api.saveModelConfig.mockImplementation(async (value: ModelRegistryView) => value);
});
afterEach(cleanup);

describe("model settings interactions", () => {
  it("shows the three API paths and saves Responses as a separate protocol", async () => {
    render(<SettingsDialog open onSaved={vi.fn()} onClose={vi.fn()} />);
    const format = (await screen.findByRole("combobox", { name: "API 格式" })) as HTMLSelectElement;
    expect(Array.from(format.options, (option) => option.text)).toEqual([
      "Anthropic Messages (/v1/messages)",
      "Chat Completions (/chat/completions)",
      "Responses (/responses)",
    ]);
    fireEvent.change(format, { target: { value: "openai-responses" } });
    fireEvent.click(screen.getByRole("button", { name: "保存更改" }));
    await waitFor(() =>
      expect(api.saveModelConfig.mock.calls[0][0].providers[0].protocol).toBe("openai-responses"),
    );
  });
  it("saves an edited supplier and returns to chat without returning stored credentials", async () => {
    const onSaved = vi.fn();
    const onClose = vi.fn();
    render(<SettingsDialog open onSaved={onSaved} onClose={onClose} />);
    const name = await screen.findByLabelText("供应商名称");
    expect(screen.getByRole("button", { name: "保存更改" }).hasAttribute("disabled")).toBe(true);
    expect((screen.getByLabelText(/API Key/) as HTMLInputElement).value).toBe("");
    fireEvent.change(name, { target: { value: "renamed" } });
    fireEvent.click(screen.getByRole("button", { name: "保存更改" }));
    await waitFor(() => expect(onSaved).toHaveBeenCalledWith("renamed:gpt-test"));
    expect(api.saveModelConfig).toHaveBeenCalledWith(
      expect.objectContaining({
        revision: "revision-test",
        providers: [expect.objectContaining({ name: "renamed", originalName: "example" })],
      }),
    );
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it("warns before discarding edits and allows continuing to edit", async () => {
    const onClose = vi.fn();
    render(<SettingsDialog open onSaved={vi.fn()} onClose={onClose} />);
    fireEvent.change(await screen.findByLabelText("供应商名称"), { target: { value: "changed" } });
    fireEvent.click(screen.getByRole("button", { name: /返回对话/ }));
    expect(screen.getByRole("alertdialog").textContent).toContain("放弃未保存的修改");
    expect(document.activeElement).toBe(screen.getByRole("button", { name: "继续编辑" }));
    expect(onClose).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "继续编辑" }));
    expect(screen.queryByRole("alertdialog")).toBeNull();
    expect((screen.getByLabelText("供应商名称") as HTMLInputElement).value).toBe("changed");
  });

  it("does not merge discovery results from a previously closed settings page", async () => {
    let resolveDiscovery!: (models: ModelEditor[]) => void;
    api.discoverModels.mockImplementation(
      () =>
        new Promise<ModelEditor[]>((resolve) => {
          resolveDiscovery = resolve;
        }),
    );
    const props = { onSaved: vi.fn(), onClose: vi.fn() };
    const view = render(<SettingsDialog open {...props} />);
    await screen.findByLabelText("供应商名称");
    fireEvent.click(screen.getByRole("button", { name: "获取模型" }));
    expect((screen.getByLabelText("Base URL") as HTMLInputElement).disabled).toBe(true);
    view.rerender(<SettingsDialog open={false} {...props} />);
    view.rerender(<SettingsDialog open {...props} />);
    await screen.findByLabelText("供应商名称");
    await act(async () => resolveDiscovery([{ ...model, key: "stale-model", id: "stale-model" }]));
    expect(screen.queryByText("stale-model")).toBeNull();
    expect(screen.getByRole("button", { name: "获取模型" }).hasAttribute("disabled")).toBe(false);
  });

  it("uses the latest model ID when default inference requests resolve out of order", async () => {
    const resolvers = new Map<string, (model: ModelEditor) => void>();
    api.getModelDefaults.mockImplementation(
      (id: string) => new Promise<ModelEditor>((resolve) => resolvers.set(id, resolve)),
    );
    render(<SettingsDialog open onSaved={vi.fn()} onClose={vi.fn()} />);
    fireEvent.click(await screen.findByRole("button", { name: /gpt-test.*上下文/ }));
    const id = screen.getByLabelText("模型 ID");
    fireEvent.change(id, { target: { value: "model-a" } });
    fireEvent.blur(id);
    fireEvent.change(id, { target: { value: "model-b" } });
    fireEvent.blur(id);
    await act(async () => resolvers.get("model-b")!({ ...model, id: "model-b", contextWindow: 222000 }));
    await act(async () => resolvers.get("model-a")!({ ...model, id: "model-a", contextWindow: 111000 }));
    expect((screen.getByLabelText(/上下文窗口/) as HTMLInputElement).value).toBe("222000");
  });
});
