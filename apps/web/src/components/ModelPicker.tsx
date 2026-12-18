import { Check, ChevronDown, ChevronRight } from "lucide-react";
import { useEffect, useId, useRef, useState } from "react";
import type { CSSProperties, KeyboardEvent as ReactKeyboardEvent } from "react";
import type { ChatModel, ReasoningLevel } from "../types";
import "./ModelPicker.css";

type Level = ReasoningLevel | "off";
export interface ModelPickerProps {
  models: ChatModel[];
  value?: string;
  thinkingLevel: Level;
  disabled?: boolean;
  onChange: (ref: string, level: Level) => void;
  onManage: () => void;
}

const labels: Record<Level, string> = {
  off: "关闭",
  minimal: "极简",
  low: "低",
  medium: "中",
  high: "高",
  xhigh: "超高",
  max: "最高",
};
const triggerLevelLabels: Record<Level, string> = {
  off: "Off",
  minimal: "Minimal",
  low: "Low",
  medium: "Medium",
  high: "High",
  xhigh: "XHigh",
  max: "Max",
};
const fallbackLevels: ReasoningLevel[] = ["low", "medium", "high"];
const levelOrder: ReasoningLevel[] = ["minimal", "low", "medium", "high", "xhigh", "max"];
const particles = Array.from({ length: 22 }, (_, index) => ({
  left: `${(index * 43 + 9) % 100}%`,
  top: `${18 + ((index * 29) % 64)}%`,
  delay: `${-((index * 0.17) % 2.8)}s`,
  duration: `${1.8 + ((index * 13) % 17) / 10}s`,
  size: `${2 + (index % 3)}px`,
}));

function levelsFor(model: ChatModel) {
  const supported = model.thinkingLevels.length ? model.thinkingLevels : fallbackLevels;
  return levelOrder.filter((level) => supported.includes(level));
}

export function effectiveLevel(model?: ChatModel, requested?: Level): Level {
  if (!model?.thinking || requested === "off") return "off";
  const supported = levelsFor(model);
  if (requested && supported.includes(requested)) return requested;
  if (model.thinkingLevel && supported.includes(model.thinkingLevel)) return model.thinkingLevel;
  return supported.includes("medium") ? "medium" : supported[0];
}

function providerInitial(provider: string) {
  return provider.trim().slice(0, 1).toLocaleLowerCase() || "ai";
}

function ProviderAvatar({ provider, small = false }: { provider: string; small?: boolean }) {
  const tone = Array.from(provider).reduce((sum, character) => sum + character.charCodeAt(0), 0) % 5;
  return (
    <span className={`model-provider-avatar provider-tone-${tone} ${small ? "is-small" : ""}`} aria-hidden="true">
      {providerInitial(provider)}
    </span>
  );
}

export function ModelPicker({
  models,
  value,
  thinkingLevel,
  disabled,
  onChange,
  onManage,
}: ModelPickerProps) {
  const [open, setOpen] = useState(false);
  const [providerMenuOpen, setProviderMenuOpen] = useState(false);
  const [activeProvider, setActiveProvider] = useState("");
  const root = useRef<HTMLDivElement>(null);
  const trigger = useRef<HTMLButtonElement>(null);
  const id = useId();
  const selected = models.find((model) => model.ref === value);
  const groups = new Map<string, ChatModel[]>();
  for (const model of models) {
    if (!groups.has(model.provider)) groups.set(model.provider, []);
    groups.get(model.provider)!.push(model);
  }
  const providers = [...groups.keys()];
  const provider = groups.has(activeProvider)
    ? activeProvider
    : selected?.provider && groups.has(selected.provider)
      ? selected.provider
      : providers[0] || "";
  const providerModels = groups.get(provider) ?? [];
  const visibleModels = providerModels;
  const currentLevel = effectiveLevel(selected, thinkingLevel);
  const levelOptions: Level[] = selected?.thinking ? ["off", ...levelsFor(selected)] : ["off"];
  const levelIndex = Math.max(0, levelOptions.indexOf(currentLevel));
  const isMax = Boolean(selected?.thinking && levelIndex > 0 && levelIndex === levelOptions.length - 1);
  const progress = levelOptions.length > 1 ? (levelIndex / (levelOptions.length - 1)) * 100 : 0;

  useEffect(() => {
    if (!open) return;
    const outside = (event: PointerEvent) => {
      if (event.target instanceof Node && !root.current?.contains(event.target)) setOpen(false);
    };
    const escape = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        setOpen(false);
        setProviderMenuOpen(false);
        trigger.current?.focus();
      }
    };
    document.addEventListener("pointerdown", outside);
    document.addEventListener("keydown", escape);
    return () => {
      document.removeEventListener("pointerdown", outside);
      document.removeEventListener("keydown", escape);
    };
  }, [open]);

  useEffect(() => {
    if (disabled) {
      setOpen(false);
      setProviderMenuOpen(false);
    }
  }, [disabled]);

  function openPicker() {
    setActiveProvider(selected?.provider ?? providers[0] ?? "");
    setProviderMenuOpen(false);
    setOpen(true);
  }

  function chooseModel(model: ChatModel) {
    setActiveProvider(model.provider);
    onChange(model.ref, effectiveLevel(model, model.ref === value ? thinkingLevel : undefined));
  }

  function handleModelKeyDown(event: ReactKeyboardEvent<HTMLButtonElement>, index: number) {
    if (event.key !== "ArrowDown" && event.key !== "ArrowUp") return;
    event.preventDefault();
    const direction = event.key === "ArrowDown" ? 1 : -1;
    const nextIndex = (index + direction + providerModels.length) % providerModels.length;
    chooseModel(providerModels[nextIndex]);
    event.currentTarget.parentElement
      ?.querySelectorAll<HTMLButtonElement>(".model-picker-option")
      [nextIndex]?.focus();
  }

  function handleProviderKeyDown(event: ReactKeyboardEvent<HTMLButtonElement>, index: number) {
    if (event.key !== "ArrowDown" && event.key !== "ArrowUp") return;
    event.preventDefault();
    const direction = event.key === "ArrowDown" ? 1 : -1;
    const nextIndex = (index + direction + providers.length) % providers.length;
    setActiveProvider(providers[nextIndex]);
    event.currentTarget.parentElement
      ?.querySelectorAll<HTMLButtonElement>(".model-provider-option")
      [nextIndex]?.focus();
  }

  const manageButton = (
    <button
      type="button"
      className="model-picker-manage"
      tabIndex={providerMenuOpen ? 0 : -1}
      onClick={() => {
        setOpen(false);
        setProviderMenuOpen(false);
        onManage();
      }}
    >
      管理模型
    </button>
  );

  return (
    <div
      className="model-picker-root"
      ref={root}
      onBlur={(event) => {
        if (event.relatedTarget instanceof Node && !event.currentTarget.contains(event.relatedTarget))
          setOpen(false);
      }}
    >
      <button
        ref={trigger}
        type="button"
        className="model-picker-trigger"
        disabled={disabled}
        aria-label={`选择模型：${selected?.id ?? "未选择"}`}
        aria-expanded={open}
        aria-haspopup="dialog"
        title={selected ? `${selected.provider} · ${selected.id} · ${triggerLevelLabels[currentLevel]}` : "选择模型"}
        aria-controls={open ? id : undefined}
        onClick={() => (open ? setOpen(false) : openPicker())}
      >
        <span className="model-picker-trigger-label">{open ? "选择模型" : selected?.id || "选择模型"}</span>
        {!open && selected && <span className="model-picker-trigger-level">{triggerLevelLabels[currentLevel]}</span>}
        {!open && <ChevronDown size={13} aria-hidden="true" />}
      </button>
      {open && (
        <div
          id={id}
          role="dialog"
          aria-label="选择模型"
          className={`model-picker-popover ${providerMenuOpen ? "providers-open" : ""}`}
        >
          <div className="model-picker-main">
            <button
              type="button"
              className="model-provider-current"
              aria-label={`选择供应商：${provider || "未选择"}`}
              aria-expanded={providerMenuOpen}
              onClick={() => setProviderMenuOpen((current) => !current)}
            >
              <ProviderAvatar provider={provider || "?"} />
              <span className="model-provider-current-name">{provider || "选择供应商"}</span>
              <span className="model-api-badge">API</span>
              <ChevronRight size={16} aria-hidden="true" />
            </button>

            <div className="model-picker-list-heading">模型</div>

            <div className="model-picker-list">
              <section role="group" aria-label={provider || "模型"}>
                {visibleModels.map((model, index) => (
                  <button
                    key={model.ref}
                    type="button"
                    className={`model-picker-option ${model.ref === value ? "is-selected" : ""}`}
                    aria-label={`${model.id} · ${model.provider}`}
                    aria-pressed={model.ref === value}
                    onClick={() => chooseModel(model)}
                    onKeyDown={(event) => handleModelKeyDown(event, index)}
                  >
                    <span className="model-picker-option-name">{model.id}</span>
                    {(model.vision || model.input?.includes("image")) && (
                      <span className="model-capability-badge">视觉</span>
                    )}
                    {model.ref === value && <Check size={18} aria-hidden="true" />}
                  </button>
                ))}
                {!visibleModels.length && (
                  <p className="model-picker-empty">
                    {providerModels.length ? "没有匹配的模型" : "该供应商还没有模型"}
                  </p>
                )}
              </section>
            </div>

            {selected?.thinking ? (
              <section className={`thinking-control ${isMax ? "is-max" : ""}`} aria-label="思考强度设置">
                <div className="thinking-control-heading">
                  <span>
                    思考强度 <strong>{labels[currentLevel]}</strong>
                  </span>
                </div>
                <div
                  className="thinking-slider"
                  style={{ "--thinking-progress": `${progress}%` } as CSSProperties}
                >
                  <div className="thinking-slider-track" aria-hidden="true">
                    <div className="thinking-slider-fill" />
                    <div className="thinking-level-dots" aria-hidden="true">
                      {levelOptions.map((level, index) => {
                        const position = levelOptions.length > 1 ? (index / (levelOptions.length - 1)) * 100 : 0;
                        return (
                          <i
                            key={level}
                            style={{ left: `calc(${17 - position * 0.34}px + ${position}%)` }}
                          />
                        );
                      })}
                    </div>
                    <div className="thinking-particles">
                      {particles.map((particle, index) => (
                        <i
                          key={index}
                          style={
                            {
                              left: particle.left,
                              top: particle.top,
                              width: particle.size,
                              height: particle.size,
                              animationDelay: particle.delay,
                              animationDuration: particle.duration,
                            } as CSSProperties
                          }
                        />
                      ))}
                    </div>
                  </div>
                  <span
                    className="thinking-slider-thumb"
                    aria-hidden="true"
                    style={{ left: `calc(${17 - progress * 0.34}px + ${progress}%)` }}
                  />
                  <input
                    className="thinking-range"
                    type="range"
                    min={0}
                    max={Math.max(0, levelOptions.length - 1)}
                    step={1}
                    value={levelIndex}
                    aria-label="思考强度"
                    aria-valuetext={labels[currentLevel]}
                    onKeyDown={(event) => {
                      if (event.key !== "ArrowUp" && event.key !== "ArrowDown") return;
                      event.preventDefault();
                      const direction = event.key === "ArrowUp" ? 1 : -1;
                      const nextIndex = Math.min(levelOptions.length - 1, Math.max(0, levelIndex + direction));
                      const next = levelOptions[nextIndex];
                      if (selected && next) onChange(selected.ref, next);
                    }}
                    onChange={(event) => {
                      const next = levelOptions[Number(event.target.value)];
                      if (selected && next) onChange(selected.ref, next);
                    }}
                  />
                </div>
              </section>
            ) : (
              <p className="thinking-unavailable">该模型不支持思考强度调节</p>
            )}
          </div>

          <aside
            className={`model-picker-provider-panel ${providerMenuOpen ? "is-open" : ""}`}
            aria-label="全部供应商"
            aria-hidden={!providerMenuOpen}
          >
            <div className="model-picker-provider-list">
              {providers.map((item, index) => (
                <button
                  type="button"
                  key={item}
                  className={`model-provider-option ${item === provider ? "is-selected" : ""}`}
                  aria-label={`选择供应商 ${item}`}
                  aria-pressed={item === provider}
                  tabIndex={providerMenuOpen ? 0 : -1}
                  onKeyDown={(event) => handleProviderKeyDown(event, index)}
                  onClick={() => {
                    setActiveProvider(item);
                    setProviderMenuOpen(false);
                  }}
                >
                  <ProviderAvatar provider={item} small />
                  <span>{item}</span>
                  <span className="model-api-badge">API</span>
                  {item === provider && <Check size={17} aria-hidden="true" />}
                </button>
              ))}
            </div>
            {manageButton}
          </aside>
        </div>
      )}
    </div>
  );
}
