import { ArrowUp, LoaderCircle, Square } from "lucide-react";
import { useEffect, useRef } from "react";
import { ModelPicker } from "./ModelPicker";
import { UsageBar } from "./UsageBar";
import type { ChatMetrics, ChatModel, ContextUsage, ReasoningLevel } from "../types";

interface ComposerProps {
  value: string;
  sending: boolean;
  disabled?: boolean;
  modelReady: boolean;
  hasMessages: boolean;
  contextWindow?: number;
  onChange: (value: string) => void;
  onSend: () => void;
  onStop: () => void;
  models: ChatModel[];
  selectedModel?: string;
  thinkingLevel: ReasoningLevel | "off";
  onModelChange: (ref: string, level: ReasoningLevel | "off") => void;
  onManageModels: () => void;
  metrics?: ChatMetrics;
  contextUsage?: ContextUsage;
}

export function Composer({
  value,
  sending,
  disabled,
  modelReady,
  hasMessages,
  contextWindow,
  onChange,
  onSend,
  onStop,
  models,
  selectedModel,
  thinkingLevel,
  onModelChange,
  onManageModels,
  metrics,
  contextUsage,
}: ComposerProps) {
  const textarea = useRef<HTMLTextAreaElement>(null);

  useEffect(() => {
    const element = textarea.current;
    if (!element) return;
    element.style.height = "0px";
    element.style.height = `${Math.min(element.scrollHeight, 180)}px`;
  }, [value]);

  return (
    <div className="composer-wrap">
      <div className={`composer ${sending ? "is-sending" : ""}`}>
        <textarea
          ref={textarea}
          value={value}
          disabled={disabled}
          maxLength={32000}
          rows={1}
          aria-label="给 BigCode 发送消息"
          placeholder="描述你想完成的任务…"
          onChange={(event) => onChange(event.target.value)}
          onKeyDown={(event) => {
            if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing) {
              event.preventDefault();
              if (!sending && modelReady) onSend();
            }
          }}
        />
        <div className="composer-bottom">
          <span className="composer-hint">
            {sending ? (
              <>
                <LoaderCircle size={14} className="spin" /> BigCode 正在思考，回复可能需要一些时间
              </>
            ) : (
              "Enter 发送 · Shift + Enter 换行"
            )}
          </span>
          <ModelPicker
            models={models}
            value={selectedModel}
            thinkingLevel={thinkingLevel}
            disabled={sending || disabled}
            onChange={onModelChange}
            onManage={onManageModels}
          />
          {sending ? (
            <button type="button" className="send-button stop" aria-label="停止生成" onClick={onStop}>
              <Square size={15} fill="currentColor" />
            </button>
          ) : (
            <button
              type="button"
              className="send-button"
              aria-label="发送消息"
              disabled={!value.trim() || disabled || !modelReady}
              onClick={onSend}
            >
              <ArrowUp size={20} strokeWidth={2.4} />
            </button>
          )}
        </div>
      </div>
      <UsageBar
        metrics={metrics}
        context={contextUsage}
        sending={sending}
        contextWindow={contextWindow}
        hasMessages={hasMessages}
      />
      <p className="composer-disclaimer">BigCode 可能会犯错，请检查重要内容和代码变更。</p>
    </div>
  );
}
