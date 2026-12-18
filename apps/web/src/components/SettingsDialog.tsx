import {
  AlertCircle,
  Bot,
  Box,
  Check,
  ChevronDown,
  ChevronRight,
  CloudDownload,
  Info,
  KeyRound,
  LoaderCircle,
  Plus,
  Save,
  Settings2,
  ShieldCheck,
  SlidersHorizontal,
  Sparkles,
  Trash2,
  X,
} from "lucide-react";
import { useEffect, useId, useMemo, useRef, useState } from "react";
import type { KeyboardEvent, ReactNode } from "react";
import { discoverModels, getModelConfig, getModelDefaults, saveModelConfig } from "../api";
import type { ModelEditor, ProviderEditor, ReasoningLevel } from "../types";
import "./SettingsDialog.css";

interface SettingsDialogProps {
  open: boolean;
  onClose: () => void;
  onSaved: (defaultModel?: string) => void;
}

const formats = {
  anthropic: "Anthropic Messages (/v1/messages)",
  openai: "Chat Completions (/chat/completions)",
  "openai-responses": "Responses (/responses)",
} satisfies Record<ProviderEditor["protocol"], string>;

const reasoningLabels: Record<ReasoningLevel, string> = {
  minimal: "Minimal · 极简",
  low: "Low · 低",
  medium: "Medium · 中",
  high: "High · 高",
  xhigh: "XHigh · 超高",
  max: "Max · 最大",
};

const reasoningLevels = Object.keys(reasoningLabels) as ReasoningLevel[];
const selectableThinkingLevels: ReasoningLevel[] = ["low", "medium", "high", "xhigh", "max"];
const capabilityFields = [
  { key: "supports_tools", label: "工具调用", description: "允许模型调用工具" },
  { key: "supports_structured_output", label: "结构化输出", description: "支持 JSON 等结构化结果" },
  { key: "supports_web_search", label: "网页搜索", description: "支持内置网页搜索能力" },
  { key: "supports_system_messages", label: "系统消息", description: "支持 System Message" },
] as const;

function modelStateKey(providerIndex: number, modelKey: string) {
  return `${providerIndex}/${modelKey}`;
}

function errorMessage(error: unknown, fallback: string, secrets: Array<string | undefined> = []) {
  let message = error instanceof Error && error.message ? error.message : fallback;
  for (const secret of secrets) {
    if (secret) message = message.split(secret).join("[已隐藏]");
  }
  return message;
}

function cloneModel(model: ModelEditor): ModelEditor {
  return {
    ...model,
    input: [...model.input],
    thinkingLevels: [...model.thinkingLevels],
    capabilities: { ...model.capabilities },
  };
}

function Toggle({
  checked,
  onChange,
  label,
  description,
  disabled,
}: {
  checked: boolean;
  onChange: (checked: boolean) => void;
  label: string;
  description?: string;
  disabled?: boolean;
}) {
  return (
    <div className={`settings-toggle-row ${disabled ? "is-disabled" : ""}`}>
      <span className="settings-toggle-copy">
        <span>{label}</span>
        {description && <small>{description}</small>}
      </span>
      <button
        type="button"
        className={`settings-switch ${checked ? "is-on" : ""}`}
        role="switch"
        aria-checked={checked}
        aria-label={label}
        disabled={disabled}
        onClick={() => onChange(!checked)}
      >
        <span />
      </button>
    </div>
  );
}

function Field({ label, hint, children }: { label: string; hint?: string; children: ReactNode }) {
  return (
    <label className="settings-field">
      <span className="settings-field-label">
        {label}
        {hint && <small>{hint}</small>}
      </span>
      {children}
    </label>
  );
}

export function SettingsDialog({ open, onClose, onSaved }: SettingsDialogProps) {
  const dialogRef = useRef<HTMLDivElement>(null);
  const closeButtonRef = useRef<HTMLButtonElement>(null);
  const leaveCardRef = useRef<HTMLElement>(null);
  const previousFocusRef = useRef<HTMLElement | null>(null);
  const loadSequenceRef = useRef(0);
  const modelSequenceRef = useRef(0);
  const manualFieldsRef = useRef(new Map<string, Set<keyof ModelEditor>>());
  const pendingDefaultsRef = useRef(new Map<string, number>());
  const defaultsSequenceRef = useRef(0);
  const initialFormRef = useRef("");
  const instanceId = useId();

  const [providers, setProviders] = useState<ProviderEditor[]>([]);
  const [revision, setRevision] = useState("");
  const [defaultModel, setDefaultModel] = useState("");
  const [selectedProvider, setSelectedProvider] = useState(0);
  const [expandedModels, setExpandedModels] = useState<Set<string>>(new Set());
  const [loading, setLoading] = useState(false);
  const [saving, setSaving] = useState(false);
  const [discovering, setDiscovering] = useState(false);
  const [loadingDefaults, setLoadingDefaults] = useState<Set<string>>(new Set());
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [reloadToken, setReloadToken] = useState(0);
  const [confirmLeave, setConfirmLeave] = useState(false);

  useEffect(() => {
    if (!open) return;
    const sequence = ++loadSequenceRef.current;
    setLoading(true);
    setConfirmLeave(false);
    initialFormRef.current = "";
    setError("");
    setNotice("");
    setProviders([]);
    setDefaultModel("");
    setRevision("");
    setSelectedProvider(0);
    setExpandedModels(new Set());
    setLoadingDefaults(new Set());
    setDiscovering(false);
    manualFieldsRef.current.clear();
    pendingDefaultsRef.current.clear();

    getModelConfig()
      .then((config) => {
        if (sequence !== loadSequenceRef.current) return;
        const loadedProviders = config.providers.map((item) => ({ ...item, originalName: item.name }));
        setProviders(loadedProviders);
        initialFormRef.current = JSON.stringify({
          providers: loadedProviders,
          defaultModel: config.defaultModel ?? "",
        });
        setRevision(config.revision);
        setDefaultModel(config.defaultModel ?? "");
      })
      .catch((loadError: unknown) => {
        if (sequence === loadSequenceRef.current)
          setError(errorMessage(loadError, "无法读取模型配置，请稍后重试。"));
      })
      .finally(() => {
        if (sequence === loadSequenceRef.current) setLoading(false);
      });

    return () => {
      loadSequenceRef.current += 1;
    };
  }, [open, reloadToken]);

  useEffect(() => {
    if (!open) return;
    previousFocusRef.current = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    const frame = window.requestAnimationFrame(() => closeButtonRef.current?.focus());
    return () => {
      window.cancelAnimationFrame(frame);
      previousFocusRef.current?.focus();
    };
  }, [open]);

  useEffect(() => {
    if (!open) return;
    const previousOverflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    return () => {
      document.body.style.overflow = previousOverflow;
    };
  }, [open]);

  useEffect(() => {
    if (confirmLeave) leaveCardRef.current?.querySelector<HTMLButtonElement>("button")?.focus();
  }, [confirmLeave]);

  const provider = providers[selectedProvider];
  const busy = saving || discovering;
  const defaultOptions = useMemo(
    () =>
      providers.flatMap((item) =>
        item.models.map((model) => ({
          value: `${item.name}:${model.key}`,
          label: `${item.name} / ${model.id || model.key}`,
        })),
      ),
    [providers],
  );
  const hasCurrentDefault = !defaultModel || defaultOptions.some((option) => option.value === defaultModel);
  const dirty =
    !!initialFormRef.current && initialFormRef.current !== JSON.stringify({ providers, defaultModel });

  function requestClose() {
    if (saving) return;
    if (dirty) setConfirmLeave(true);
    else onClose();
  }

  function handleDialogKeyDown(event: KeyboardEvent<HTMLDivElement>) {
    if (event.key === "Escape") {
      event.preventDefault();
      event.stopPropagation();
      if (confirmLeave) setConfirmLeave(false);
      else requestClose();
      return;
    }
    if (event.key !== "Tab" || !dialogRef.current) return;
    const focusRoot = confirmLeave && leaveCardRef.current ? leaveCardRef.current : dialogRef.current;
    const focusable = Array.from(
      focusRoot.querySelectorAll<HTMLElement>(
        'button:not([disabled]), input:not([disabled]), select:not([disabled]), summary, [tabindex]:not([tabindex="-1"])',
      ),
    ).filter((element) => element.offsetParent !== null);
    if (focusable.length === 0) return;
    const first = focusable[0];
    const last = focusable[focusable.length - 1];
    const active = document.activeElement;
    if (event.shiftKey && (active === first || !focusRoot.contains(active))) {
      event.preventDefault();
      last.focus();
    } else if (!event.shiftKey && active === last) {
      event.preventDefault();
      first.focus();
    }
  }

  function updateProvider(index: number, patch: Partial<ProviderEditor>) {
    setProviders((current) =>
      current.map((item, itemIndex) => (itemIndex === index ? { ...item, ...patch } : item)),
    );
  }

  function renameProvider(index: number, name: string) {
    const previousName = providers[index]?.name;
    updateProvider(index, { name, originalName: providers[index]?.originalName ?? previousName });
    if (previousName && defaultModel.startsWith(`${previousName}:`))
      setDefaultModel(`${name}:${defaultModel.slice(previousName.length + 1)}`);
  }

  function addProvider() {
    let suffix = providers.length + 1;
    while (providers.some((item) => item.name === `provider-${suffix}`)) suffix += 1;
    setProviders((current) => [
      ...current,
      { name: `provider-${suffix}`, baseUrl: "", protocol: "openai", hasApiKey: false, models: [] },
    ]);
    setSelectedProvider(providers.length);
    setError("");
    setNotice("");
  }

  function removeProvider(index: number) {
    const removed = providers[index];
    if (!removed) return;
    setProviders((current) => current.filter((_, itemIndex) => itemIndex !== index));
    setSelectedProvider((current) => {
      if (current === index) return Math.max(0, index - 1);
      return current > index ? current - 1 : current;
    });
    if (defaultModel.startsWith(`${removed.name}:`)) setDefaultModel("");
    setExpandedModels(new Set());
    manualFieldsRef.current.clear();
    setError("");
    setNotice("已从编辑列表移除供应商，保存后生效。");
  }

  function updateModel(
    providerIndex: number,
    modelIndex: number,
    patch: Partial<ModelEditor>,
    manual = true,
  ) {
    const item = providers[providerIndex]?.models[modelIndex];
    if (item && manual) {
      const key = modelStateKey(providerIndex, item.key);
      const fields = manualFieldsRef.current.get(key) ?? new Set<keyof ModelEditor>();
      for (const field of Object.keys(patch) as Array<keyof ModelEditor>) {
        if (field !== "id" && field !== "key" && field !== "autoConfig") fields.add(field);
      }
      manualFieldsRef.current.set(key, fields);
    }
    setProviders((current) =>
      current.map((item, itemIndex) =>
        itemIndex === providerIndex
          ? {
              ...item,
              models: item.models.map((model, index) =>
                index === modelIndex ? { ...model, ...patch } : model,
              ),
            }
          : item,
      ),
    );
  }

  function uniqueModelKey(candidate: string, models: ModelEditor[]) {
    const base = candidate.trim() || `model-${Date.now().toString(36)}`;
    let key = base;
    let suffix = 2;
    while (models.some((model) => model.key === key)) key = `${base}-${suffix++}`;
    return key;
  }

  function addModel() {
    if (!provider) return;
    modelSequenceRef.current += 1;
    const key = uniqueModelKey(
      `model-${Date.now().toString(36)}-${modelSequenceRef.current}`,
      provider.models,
    );
    const model: ModelEditor = {
      key,
      id: "",
      contextWindow: 128000,
      maxOutputTokens: 8192,
      autoConfig: true,
      input: ["text"],
      thinking: false,
      thinkingLevels: [],
      capabilities: {
        supports_tools: true,
        supports_structured_output: false,
        supports_web_search: false,
        supports_system_messages: true,
      },
    };
    updateProvider(selectedProvider, { models: [...provider.models, model] });
    setExpandedModels((current) => new Set(current).add(modelStateKey(selectedProvider, key)));
    setError("");
    setNotice("");
  }

  function removeModel(modelIndex: number) {
    if (!provider) return;
    const model = provider.models[modelIndex];
    const reference = `${provider.name}:${model.key}`;
    updateProvider(selectedProvider, { models: provider.models.filter((_, index) => index !== modelIndex) });
    if (defaultModel === reference) setDefaultModel("");
    manualFieldsRef.current.delete(modelStateKey(selectedProvider, model.key));
    setError("");
  }

  function toggleModel(modelKey: string) {
    const key = modelStateKey(selectedProvider, modelKey);
    setExpandedModels((current) => {
      const next = new Set(current);
      if (next.has(key)) next.delete(key);
      else next.add(key);
      return next;
    });
  }

  async function handleDiscover() {
    if (!provider || discovering || saving) return;
    if (!provider.name.trim() || !provider.baseUrl.trim()) {
      setError("获取模型前，请先填写供应商名称和 Base URL。");
      return;
    }
    const generation = loadSequenceRef.current;
    setDiscovering(true);
    setError("");
    setNotice("");
    try {
      const discovered = await discoverModels({
        name: provider.originalName ?? provider.name.trim(),
        baseUrl: provider.baseUrl.trim(),
        protocol: provider.protocol,
        ...(provider.apiKey ? { apiKey: provider.apiKey } : {}),
      });
      if (generation !== loadSequenceRef.current) return;
      setProviders((current) =>
        current.map((item, itemIndex) => {
          if (itemIndex !== selectedProvider) return item;
          const merged = item.models.map(cloneModel);
          for (const candidate of discovered) {
            const exists = merged.some(
              (model) => model.key === candidate.key || (Boolean(model.id) && model.id === candidate.id),
            );
            if (exists) continue;
            merged.push(
              cloneModel({ ...candidate, key: uniqueModelKey(candidate.key || candidate.id, merged) }),
            );
          }
          return { ...item, models: merged };
        }),
      );
      setNotice(`已获取 ${discovered.length} 个模型，新模型已加入列表；已有模型保留当前编辑。`);
    } catch (discoverError: unknown) {
      if (generation === loadSequenceRef.current)
        setError(errorMessage(discoverError, "获取模型失败，请检查地址和密钥后重试。", [provider.apiKey]));
    } finally {
      if (generation === loadSequenceRef.current) setDiscovering(false);
    }
  }

  async function fillModelDefaults(providerIndex: number, modelIndex: number) {
    const targetProvider = providers[providerIndex];
    const model = targetProvider?.models[modelIndex];
    if (!targetProvider || !model?.autoConfig || !model.id.trim()) return;
    const stateKey = modelStateKey(providerIndex, model.key);
    const generation = loadSequenceRef.current;
    const ticket = ++defaultsSequenceRef.current;
    pendingDefaultsRef.current.set(stateKey, ticket);
    setLoadingDefaults((current) => new Set(current).add(stateKey));
    setError("");
    const requestedId = model.id.trim();
    try {
      const defaults = await getModelDefaults(requestedId, targetProvider.protocol);
      if (generation !== loadSequenceRef.current || pendingDefaultsRef.current.get(stateKey) !== ticket)
        return;
      setProviders((current) =>
        current.map((item, itemIndex) =>
          itemIndex === providerIndex
            ? {
                ...item,
                models: item.models.map((currentModel) => {
                  if (
                    currentModel.key !== model.key ||
                    currentModel.id.trim() !== requestedId ||
                    !currentModel.autoConfig
                  )
                    return currentModel;
                  const manualFields = manualFieldsRef.current.get(stateKey) ?? new Set<keyof ModelEditor>();
                  const next = { ...currentModel };
                  if (!manualFields.has("contextWindow")) next.contextWindow = defaults.contextWindow;
                  if (!manualFields.has("maxOutputTokens")) next.maxOutputTokens = defaults.maxOutputTokens;
                  if (!manualFields.has("input")) next.input = [...defaults.input];
                  if (!manualFields.has("thinking")) next.thinking = defaults.thinking;
                  if (!manualFields.has("thinkingLevel")) {
                    if (defaults.thinkingLevel === undefined) delete next.thinkingLevel;
                    else next.thinkingLevel = defaults.thinkingLevel;
                  }
                  if (!manualFields.has("thinkingLevels")) next.thinkingLevels = [...defaults.thinkingLevels];
                  if (!manualFields.has("capabilities")) next.capabilities = { ...defaults.capabilities };
                  if (!manualFields.has("temperature")) {
                    if (defaults.temperature === undefined) delete next.temperature;
                    else next.temperature = defaults.temperature;
                  }
                  return next;
                }),
              }
            : item,
        ),
      );
      setNotice("已按模型名称填入默认值，请核对后再保存。");
    } catch (defaultsError: unknown) {
      if (generation === loadSequenceRef.current && pendingDefaultsRef.current.get(stateKey) === ticket)
        setError(errorMessage(defaultsError, "无法获取模型默认值，请手动填写。"));
    } finally {
      if (generation !== loadSequenceRef.current || pendingDefaultsRef.current.get(stateKey) !== ticket)
        return;
      pendingDefaultsRef.current.delete(stateKey);
      setLoadingDefaults((current) => {
        const next = new Set(current);
        next.delete(stateKey);
        return next;
      });
    }
  }

  async function handleSave() {
    if (saving || discovering || loadingDefaults.size > 0) return;
    const names = new Set<string>();
    for (let providerIndex = 0; providerIndex < providers.length; providerIndex += 1) {
      const item = providers[providerIndex];
      if (!item.name.trim() || !item.baseUrl.trim()) {
        setSelectedProvider(providerIndex);
        setError(`请完整填写第 ${providerIndex + 1} 个供应商的名称和 Base URL。`);
        return;
      }
      if (names.has(item.name.trim())) {
        setSelectedProvider(providerIndex);
        setError(`供应商名称“${item.name.trim()}”重复，请使用唯一名称。`);
        return;
      }
      names.add(item.name.trim());
      for (let modelIndex = 0; modelIndex < item.models.length; modelIndex += 1) {
        const model = item.models[modelIndex];
        if (!model.id.trim()) {
          setSelectedProvider(providerIndex);
          setExpandedModels((current) => new Set(current).add(modelStateKey(providerIndex, model.key)));
          setError(`供应商“${item.name}”中有一个模型尚未填写模型 ID。`);
          return;
        }
        if (
          !Number.isFinite(model.contextWindow) ||
          model.contextWindow <= 0 ||
          !Number.isFinite(model.maxOutputTokens) ||
          model.maxOutputTokens <= 0
        ) {
          setSelectedProvider(providerIndex);
          setExpandedModels((current) => new Set(current).add(modelStateKey(providerIndex, model.key)));
          setError(`模型“${model.id}”的上下文窗口和最大输出 Token 必须大于 0。`);
          return;
        }
      }
    }

    setSaving(true);
    setError("");
    setNotice("");
    try {
      const saved = await saveModelConfig({
        revision,
        defaultModel: defaultModel || undefined,
        providers: providers.map((item) => ({
          ...item,
          name: item.name.trim(),
          baseUrl: item.baseUrl.trim(),
          models: item.models.map((model) => ({
            ...cloneModel(model),
            id: model.id.trim(),
          })),
        })),
      });
      onSaved(saved.defaultModel);
      onClose();
    } catch (saveError: unknown) {
      setError(
        errorMessage(
          saveError,
          "保存模型配置失败，请稍后重试。",
          providers.map((item) => item.apiKey),
        ),
      );
    } finally {
      setSaving(false);
    }
  }

  if (!open) return null;

  return (
    <div
      className="settings-overlay"
      onMouseDown={(event) => {
        if (event.target === event.currentTarget) requestClose();
      }}
    >
      <div
        ref={dialogRef}
        className="settings-dialog"
        role="dialog"
        aria-modal="true"
        aria-labelledby={`${instanceId}-title`}
        aria-describedby={`${instanceId}-description`}
        onKeyDown={handleDialogKeyDown}
      >
        <form
          className="settings-form"
          noValidate
          onSubmit={(event) => {
            event.preventDefault();
            void handleSave();
          }}
        >
          <header className="settings-header">
            <div className="settings-heading-icon">
              <Settings2 size={21} />
            </div>
            <div className="settings-heading-copy">
              <h2 id={`${instanceId}-title`}>模型设置</h2>
              <p id={`${instanceId}-description`}>管理供应商、模型能力与默认推理方式</p>
            </div>
            <button
              ref={closeButtonRef}
              type="button"
              className="settings-return-button"
              aria-label="关闭模型设置并返回对话"
              disabled={saving}
              onClick={requestClose}
            >
              <X size={17} />
              <span>关闭</span>
            </button>
          </header>

          <div className="settings-layout">
            <aside className="settings-providers" aria-label="模型供应商">
              <div className="settings-providers-heading">
                <span>供应商</span>
                <span className="settings-count">{providers.length}</span>
              </div>
              <nav className="settings-provider-list" aria-label="选择供应商">
                {providers.map((item, index) => (
                  <button
                    type="button"
                    key={`${index}-${item.name}`}
                    className={`settings-provider-item ${selectedProvider === index ? "is-active" : ""}`}
                    aria-current={selectedProvider === index ? "true" : undefined}
                    disabled={busy || loading}
                    onClick={() => {
                      setSelectedProvider(index);
                      setError("");
                      setNotice("");
                    }}
                  >
                    <span className="settings-provider-avatar">
                      <Bot size={17} />
                    </span>
                    <span className="settings-provider-copy">
                      <strong>{item.name || "未命名供应商"}</strong>
                      <small>
                        {item.models.length} 个模型 · {formats[item.protocol].split(" (")[0]}
                      </small>
                    </span>
                    <ChevronRight size={15} className="settings-provider-arrow" />
                  </button>
                ))}
              </nav>
              <button
                type="button"
                className="settings-add-provider"
                disabled={busy || loading}
                onClick={addProvider}
              >
                <Plus size={16} />
                添加供应商
              </button>
              <p className="settings-local-note">
                <ShieldCheck size={14} />
                配置仅保存在本地
              </p>
            </aside>

            <main className="settings-main">
              {loading ? (
                <div className="settings-loading" role="status">
                  <LoaderCircle size={26} className="settings-spin" />
                  <strong>正在读取模型配置</strong>
                  <span>请稍候…</span>
                </div>
              ) : error && providers.length === 0 ? (
                <div className="settings-loading settings-load-error" role="alert">
                  <AlertCircle size={28} />
                  <strong>模型配置加载失败</strong>
                  <span>{error}</span>
                  <button
                    type="button"
                    className="settings-button settings-button-secondary"
                    onClick={() => setReloadToken((value) => value + 1)}
                  >
                    重新加载
                  </button>
                </div>
              ) : provider ? (
                <>
                  <section className="settings-default-card" aria-label="默认模型设置">
                    <div className="settings-default-icon">
                      <Sparkles size={18} />
                    </div>
                    <div className="settings-default-copy">
                      <strong>默认模型</strong>
                      <span>新对话将优先使用此模型</span>
                    </div>
                    <select
                      aria-label="默认模型"
                      value={defaultModel}
                      disabled={saving}
                      onChange={(event) => setDefaultModel(event.target.value)}
                    >
                      <option value="">未设置</option>
                      {!hasCurrentDefault && <option value={defaultModel}>{defaultModel}（当前配置）</option>}
                      {providers.map((item) => (
                        <optgroup key={item.name} label={item.name || "未命名供应商"}>
                          {item.models.map((model) => (
                            <option key={model.key} value={`${item.name}:${model.key}`}>
                              {model.id || model.key}
                            </option>
                          ))}
                        </optgroup>
                      ))}
                    </select>
                  </section>

                  <section className="settings-provider-editor">
                    <div className="settings-section-heading">
                      <div>
                        <h3>供应商配置</h3>
                        <p>连接信息与认证方式</p>
                      </div>
                      <button
                        type="button"
                        className="settings-icon-button settings-danger-button"
                        aria-label={`删除供应商 ${provider.name}`}
                        title="删除供应商"
                        disabled={busy}
                        onClick={() => removeProvider(selectedProvider)}
                      >
                        <Trash2 size={17} />
                      </button>
                    </div>

                    <div className="settings-provider-fields">
                      <Field label="供应商名称">
                        <input
                          value={provider.name}
                          disabled={busy}
                          autoComplete="off"
                          placeholder="例如：openai"
                          onChange={(event) => renameProvider(selectedProvider, event.target.value)}
                        />
                      </Field>
                      <Field label="API 格式">
                        <select
                          value={provider.protocol}
                          disabled={busy}
                          onChange={(event) =>
                            updateProvider(selectedProvider, {
                              protocol: event.target.value as ProviderEditor["protocol"],
                            })
                          }
                        >
                          {Object.entries(formats).map(([name, label]) => (
                            <option value={name} key={name}>
                              {label}
                            </option>
                          ))}
                        </select>
                      </Field>
                    </div>
                    <Field label="Base URL">
                      <input
                        type="url"
                        value={provider.baseUrl}
                        disabled={busy}
                        autoComplete="url"
                        spellCheck={false}
                        placeholder={
                          provider.protocol === "anthropic"
                            ? "https://api.anthropic.com"
                            : "https://api.example.com/v1"
                        }
                        onChange={(event) =>
                          updateProvider(selectedProvider, { baseUrl: event.target.value })
                        }
                      />
                    </Field>
                    <Field label="API Key" hint={provider.hasApiKey ? "已保存" : "可选"}>
                      <div className="settings-secret-input">
                        <KeyRound size={16} />
                        <input
                          type="password"
                          value={provider.apiKey ?? ""}
                          disabled={busy}
                          autoComplete="new-password"
                          spellCheck={false}
                          placeholder={provider.hasApiKey ? "已保存，输入新值以替换" : "输入 API Key"}
                          onChange={(event) =>
                            updateProvider(selectedProvider, { apiKey: event.target.value })
                          }
                        />
                      </div>
                    </Field>
                    <div className="settings-provider-actions">
                      <span>
                        {provider.hasApiKey
                          ? "留空将保留已保存的密钥，不会回显。"
                          : "密钥仅用于本地配置与模型获取。"}
                      </span>
                      <button
                        type="button"
                        className="settings-button settings-button-secondary"
                        disabled={busy}
                        onClick={() => void handleDiscover()}
                      >
                        {discovering ? (
                          <LoaderCircle size={16} className="settings-spin" />
                        ) : (
                          <CloudDownload size={16} />
                        )}
                        {discovering ? "正在获取…" : "获取模型"}
                      </button>
                    </div>
                  </section>

                  <section className="settings-models-section">
                    <div className="settings-section-heading settings-models-heading">
                      <div>
                        <h3>模型</h3>
                        <p>配置上下文、输入类型与推理能力</p>
                      </div>
                      <button
                        type="button"
                        className="settings-button settings-button-quiet"
                        disabled={saving}
                        onClick={addModel}
                      >
                        <Plus size={16} />
                        添加模型
                      </button>
                    </div>

                    {provider.models.length === 0 ? (
                      <div className="settings-empty-models">
                        <span className="settings-empty-icon">
                          <Box size={23} />
                        </span>
                        <strong>还没有模型</strong>
                        <p>从供应商获取模型，或手动添加一个模型。</p>
                        <button type="button" className="settings-text-button" onClick={addModel}>
                          <Plus size={15} /> 手动添加
                        </button>
                      </div>
                    ) : (
                      <div className="settings-model-list">
                        {provider.models.map((model, modelIndex) => {
                          const stateKey = modelStateKey(selectedProvider, model.key);
                          const expanded = expandedModels.has(stateKey);
                          const defaultsLoading = loadingDefaults.has(stateKey);
                          const panelId = `${instanceId}-model-${selectedProvider}-${modelIndex}`;
                          return (
                            <article
                              className={`settings-model-card ${expanded ? "is-expanded" : ""}`}
                              key={model.key}
                            >
                              <div className="settings-model-summary-row">
                                <button
                                  type="button"
                                  className="settings-model-summary"
                                  aria-expanded={expanded}
                                  aria-controls={panelId}
                                  onClick={() => toggleModel(model.key)}
                                >
                                  <ChevronRight size={16} className="settings-model-chevron" />
                                  <span className="settings-model-symbol">
                                    <Box size={17} />
                                  </span>
                                  <span className="settings-model-copy">
                                    <span>
                                      <strong>{model.id || "未命名模型"}</strong>
                                      {model.autoConfig && <em>自动配置</em>}
                                    </span>
                                    <small>
                                      {model.contextWindow.toLocaleString()} 上下文 ·{" "}
                                      {model.maxOutputTokens.toLocaleString()} 最大输出
                                    </small>
                                  </span>
                                </button>
                                <button
                                  type="button"
                                  className="settings-icon-button settings-model-delete"
                                  aria-label={`删除模型 ${model.id || model.key}`}
                                  title="删除模型"
                                  disabled={saving}
                                  onClick={() => removeModel(modelIndex)}
                                >
                                  <Trash2 size={16} />
                                </button>
                              </div>

                              {expanded && (
                                <div className="settings-model-editor" id={panelId}>
                                  <Field
                                    label="模型 ID"
                                    hint={defaultsLoading ? "正在推断默认值…" : undefined}
                                  >
                                    <div className="settings-model-id-input">
                                      <input
                                        value={model.id}
                                        disabled={saving}
                                        autoComplete="off"
                                        spellCheck={false}
                                        placeholder="例如：gpt-5.2 或 claude-sonnet-4"
                                        onChange={(event) =>
                                          updateModel(selectedProvider, modelIndex, {
                                            id: event.target.value,
                                          })
                                        }
                                        onBlur={() => void fillModelDefaults(selectedProvider, modelIndex)}
                                      />
                                      {defaultsLoading && (
                                        <LoaderCircle size={16} className="settings-spin" />
                                      )}
                                    </div>
                                  </Field>
                                  <div className="settings-number-fields">
                                    <Field label="上下文窗口" hint="Token">
                                      <input
                                        type="number"
                                        min={1}
                                        step={1}
                                        inputMode="numeric"
                                        value={model.contextWindow}
                                        disabled={saving}
                                        onChange={(event) =>
                                          updateModel(selectedProvider, modelIndex, {
                                            contextWindow: Number(event.target.value),
                                          })
                                        }
                                      />
                                    </Field>
                                    <Field label="最大输出 Token">
                                      <input
                                        type="number"
                                        min={1}
                                        step={1}
                                        inputMode="numeric"
                                        value={model.maxOutputTokens}
                                        disabled={saving}
                                        onChange={(event) =>
                                          updateModel(selectedProvider, modelIndex, {
                                            maxOutputTokens: Number(event.target.value),
                                          })
                                        }
                                      />
                                    </Field>
                                  </div>

                                  <Toggle
                                    checked={model.autoConfig}
                                    disabled={saving}
                                    label="按名称自动配置"
                                    description="模型 ID 失焦时填充默认值；不会自动识别真实的上下文窗口。"
                                    onChange={(checked) =>
                                      updateModel(selectedProvider, modelIndex, { autoConfig: checked })
                                    }
                                  />

                                  <fieldset className="settings-fieldset" disabled={saving}>
                                    <legend>输入类型</legend>
                                    <div className="settings-input-types">
                                      {[
                                        { id: "text", label: "文本", enabled: true },
                                        { id: "image", label: "图像", enabled: true },
                                        { id: "video", label: "视频", enabled: false },
                                        { id: "pdf", label: "PDF", enabled: false },
                                      ].map((input) => (
                                        <label
                                          className={`settings-input-type ${model.input.includes(input.id) ? "is-checked" : ""} ${!input.enabled ? "is-disabled" : ""}`}
                                          key={input.id}
                                        >
                                          <input
                                            type="checkbox"
                                            checked={input.enabled ? model.input.includes(input.id) : false}
                                            disabled={!input.enabled || saving}
                                            onChange={(event) => {
                                              const next = event.target.checked
                                                ? [...new Set([...model.input, input.id])]
                                                : model.input.filter((value) => value !== input.id);
                                              updateModel(selectedProvider, modelIndex, { input: next });
                                            }}
                                          />
                                          <span className="settings-checkbox-mark">
                                            <Check size={12} />
                                          </span>
                                          <span>{input.label}</span>
                                          {!input.enabled && <small>暂未支持</small>}
                                        </label>
                                      ))}
                                    </div>
                                  </fieldset>

                                  <Toggle
                                    checked={model.thinking}
                                    disabled={saving}
                                    label="启用推理"
                                    description="允许为此模型配置默认推理级别。"
                                    onChange={(checked) =>
                                      updateModel(selectedProvider, modelIndex, { thinking: checked })
                                    }
                                  />

                                  <details className="settings-advanced">
                                    <summary>
                                      <span>
                                        <SlidersHorizontal size={15} />
                                        高级配置
                                      </span>
                                      <ChevronDown size={15} />
                                    </summary>
                                    <div className="settings-advanced-content">
                                      <div
                                        className={
                                          !model.thinking
                                            ? "settings-thinking-fields is-disabled"
                                            : "settings-thinking-fields"
                                        }
                                      >
                                        <Field label="默认推理级别">
                                          <select
                                            value={model.thinkingLevel ?? ""}
                                            disabled={saving || !model.thinking}
                                            onChange={(event) =>
                                              updateModel(selectedProvider, modelIndex, {
                                                thinkingLevel: (event.target.value || undefined) as
                                                  ReasoningLevel | undefined,
                                              })
                                            }
                                          >
                                            <option value="">未设置</option>
                                            {reasoningLevels.map((level) => (
                                              <option value={level} key={level}>
                                                {reasoningLabels[level]}
                                              </option>
                                            ))}
                                          </select>
                                        </Field>
                                        <fieldset
                                          className="settings-fieldset"
                                          disabled={saving || !model.thinking}
                                        >
                                          <legend>
                                            可用推理级别 <small>可多选</small>
                                          </legend>
                                          <div className="settings-level-list">
                                            {selectableThinkingLevels.map((level) => (
                                              <label
                                                className={
                                                  model.thinkingLevels.includes(level) ? "is-checked" : ""
                                                }
                                                key={level}
                                              >
                                                <input
                                                  type="checkbox"
                                                  checked={model.thinkingLevels.includes(level)}
                                                  onChange={(event) => {
                                                    const next = event.target.checked
                                                      ? [...model.thinkingLevels, level]
                                                      : model.thinkingLevels.filter(
                                                          (value) => value !== level,
                                                        );
                                                    updateModel(selectedProvider, modelIndex, {
                                                      thinkingLevels: next,
                                                    });
                                                  }}
                                                />
                                                <span className="settings-checkbox-mark">
                                                  <Check size={12} />
                                                </span>
                                                {reasoningLabels[level].split(" · ")[0]}
                                              </label>
                                            ))}
                                          </div>
                                        </fieldset>
                                      </div>

                                      <Field label="Temperature" hint="可选">
                                        <input
                                          type="number"
                                          min={0}
                                          max={2}
                                          step={0.1}
                                          inputMode="decimal"
                                          value={model.temperature ?? ""}
                                          disabled={saving}
                                          placeholder="未设置"
                                          onChange={(event) =>
                                            updateModel(selectedProvider, modelIndex, {
                                              temperature:
                                                event.target.value === ""
                                                  ? undefined
                                                  : Number(event.target.value),
                                            })
                                          }
                                        />
                                      </Field>

                                      <fieldset
                                        className="settings-fieldset settings-capabilities"
                                        disabled={saving}
                                      >
                                        <legend>模型能力</legend>
                                        <div className="settings-capability-grid">
                                          {capabilityFields.map((capability) => (
                                            <label className="settings-capability" key={capability.key}>
                                              <input
                                                type="checkbox"
                                                checked={Boolean(model.capabilities[capability.key])}
                                                onChange={(event) =>
                                                  updateModel(selectedProvider, modelIndex, {
                                                    capabilities: {
                                                      ...model.capabilities,
                                                      [capability.key]: event.target.checked,
                                                    },
                                                  })
                                                }
                                              />
                                              <span className="settings-checkbox-mark">
                                                <Check size={12} />
                                              </span>
                                              <span>
                                                <strong>{capability.label}</strong>
                                                <small>{capability.description}</small>
                                              </span>
                                            </label>
                                          ))}
                                        </div>
                                      </fieldset>
                                    </div>
                                  </details>
                                  <p className="settings-inference-note">
                                    <Info size={14} />
                                    名称推断仅作默认值，保存前请核对。
                                  </p>
                                </div>
                              )}
                            </article>
                          );
                        })}
                      </div>
                    )}
                  </section>
                </>
              ) : (
                <div className="settings-loading settings-empty-registry">
                  <span className="settings-empty-icon">
                    <Bot size={25} />
                  </span>
                  <strong>从添加供应商开始</strong>
                  <span>配置你的第一个模型供应商，即可开始使用。</span>
                  <button
                    type="button"
                    className="settings-button settings-button-primary"
                    onClick={addProvider}
                  >
                    <Plus size={16} /> 添加供应商
                  </button>
                </div>
              )}
            </main>
          </div>

          <footer className="settings-footer">
            <div className="settings-feedback" aria-live="polite">
              {error && providers.length > 0 && (
                <p className="settings-error" role="alert">
                  <AlertCircle size={15} />
                  {error}
                </p>
              )}
              {!error && notice && (
                <p className="settings-notice" role="status">
                  <Check size={15} />
                  {notice}
                </p>
              )}
              {!error && !notice && (
                <p className="settings-save-hint">
                  <ShieldCheck size={14} />
                  {dirty ? "有未保存的修改" : "配置已同步"}
                </p>
              )}
            </div>
            <div className="settings-footer-actions">
              <button
                type="button"
                className="settings-button settings-button-secondary"
                disabled={saving}
                onClick={requestClose}
              >
                取消
              </button>
              <button
                type="submit"
                className="settings-button settings-button-primary"
                disabled={loading || saving || discovering || loadingDefaults.size > 0 || !dirty}
              >
                {saving ? <LoaderCircle size={16} className="settings-spin" /> : <Save size={16} />}
                {saving ? "正在保存…" : "保存更改"}
              </button>
            </div>
          </footer>
        </form>
        {confirmLeave && (
          <div className="settings-leave-overlay">
            <section
              ref={leaveCardRef}
              className="settings-leave-card"
              role="alertdialog"
              aria-modal="true"
              aria-labelledby={`${instanceId}-leave-title`}
            >
              <h3 id={`${instanceId}-leave-title`}>放弃未保存的修改？</h3>
              <p>刚才填写的配置还没有保存。返回对话后，这些修改将丢失。</p>
              <div>
                <button
                  type="button"
                  className="settings-button settings-button-secondary"
                  onClick={() => setConfirmLeave(false)}
                >
                  继续编辑
                </button>
                <button type="button" className="settings-button settings-button-primary" onClick={onClose}>
                  放弃修改
                </button>
              </div>
            </section>
          </div>
        )}
      </div>
    </div>
  );
}
