import { ChevronDown, Coins, Database, Gauge, Repeat2, Zap } from "lucide-react";
import { useEffect, useId, useRef, useState } from "react";
import type { ChatMetrics, ContextUsage } from "../types";
import "./UsageBar.css";

export interface UsageBarProps {
  metrics?: ChatMetrics;
  context?: ContextUsage;
  sending: boolean;
  contextWindow?: number;
  hasMessages?: boolean;
}

function known(value: unknown): value is number {
  return typeof value === "number" && Number.isFinite(value) && value >= 0;
}
function count(value: unknown) {
  return known(value) ? Math.round(value).toLocaleString("zh-CN") : "—";
}
function percent(value: number) {
  return Math.min(100, Math.max(0, value));
}

export function UsageBar({ metrics, context, sending, contextWindow, hasMessages }: UsageBarProps) {
  const usage = context ?? metrics?.context;
  const capacity = usage?.window ?? contextWindow;
  const waiting = sending ? "统计中" : hasMessages ? "未上报" : "待生成";
  const occupancyLabel = usage
    ? undefined
    : known(capacity)
      ? `${hasMessages ? "容量" : "0 /"} ${count(capacity)}`
      : "未选择模型";
  const [open, setOpen] = useState(false);
  const root = useRef<HTMLDivElement>(null);
  const trigger = useRef<HTMLButtonElement>(null);
  const id = useId();
  const occupancy =
    usage && known(usage.estimatedTokens) && known(usage.window) && usage.window > 0
      ? percent((usage.estimatedTokens / usage.window) * 100)
      : null;

  useEffect(() => {
    if (!open) return;
    const outside = (event: PointerEvent) => {
      if (event.target instanceof Node && !root.current?.contains(event.target)) setOpen(false);
    };
    const escape = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        event.preventDefault();
        setOpen(false);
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

  return (
    <div className="usage-bar-root" aria-label="模型使用统计" aria-busy={sending}>
      <div className="usage-bar-metrics">
        <span
          className="usage-bar-stat"
          title="最近一次模型请求的供应商输出 token ÷ 实际生成耗时；模型未返回用量时显示未知"
        >
          <Zap size={12} aria-hidden="true" />
          TPS {known(metrics?.tps) ? `${metrics.tpsEstimated ? "≈" : ""}${metrics.tps.toFixed(1)}` : waiting}
        </span>
        <span className="usage-bar-stat" title="最近一次模型请求的缓存读取 token ÷ 总输入 token">
          <Database size={12} aria-hidden="true" />
          缓存命中{" "}
          {known(metrics?.cacheHitRate) ? `${percent(metrics.cacheHitRate * 100).toFixed(1)}%` : waiting}
        </span>
        {known(metrics?.usage?.totalTokens) && metrics.usage.totalTokens > 0 && (
          <span
            className="usage-bar-stat usage-bar-tokens"
            title={`输入 ${count(metrics.usage.input)} · 输出 ${count(metrics.usage.output)} · 缓存读取 ${count(metrics.usage.cacheRead)} · 缓存写入 ${count(metrics.usage.cacheWrite)}`}
          >
            <Coins size={12} aria-hidden="true" />
            {count(metrics.usage.totalTokens)} tokens
          </span>
        )}
        {known(metrics?.requestCount) && (
          <span className="usage-bar-stat usage-bar-requests">
            <Repeat2 size={12} aria-hidden="true" />
            {count(metrics.requestCount)} 次模型请求
          </span>
        )}
      </div>
      <div
        className="usage-bar-context"
        ref={root}
        onBlur={(event) => {
          if (event.relatedTarget instanceof Node && !event.currentTarget.contains(event.relatedTarget))
            setOpen(false);
        }}
      >
        <button
          type="button"
          ref={trigger}
          className="usage-bar-trigger"
          aria-expanded={open}
          aria-controls={open ? id : undefined}
          aria-haspopup="dialog"
          onClick={() => setOpen(!open)}
        >
          <Gauge size={13} aria-hidden="true" />
          上下文 {occupancy === null ? occupancyLabel : `约 ${occupancy.toFixed(1)}%`}
          <ChevronDown size={12} aria-hidden="true" />
        </button>
        {open && (
          <div id={id} className="usage-bar-popover" role="dialog" aria-label="上下文用量估算">
            <div className="usage-bar-heading">上下文用量</div>
            <div className="usage-bar-summary">
              <span>已用（估算）</span>
              <strong>{usage ? count(usage.estimatedTokens) : hasMessages ? "待下一次请求" : "0"}</strong>
            </div>
            <div className="usage-bar-summary">
              <span>上下文容量</span>
              <strong>{count(capacity)}</strong>
            </div>
            <div
              className="usage-bar-track"
              role="progressbar"
              aria-label="上下文占用"
              aria-valuemin={0}
              aria-valuemax={100}
              aria-valuenow={occupancy ?? undefined}
              aria-valuetext={occupancy === null ? "未知" : `${occupancy.toFixed(1)}%`}
            >
              <span className="usage-bar-fill" style={{ width: `${occupancy ?? 0}%` }} />
            </div>
            {usage?.breakdown.map((item) => {
              const ratio =
                known(item.tokens) && known(usage.estimatedTokens) && usage.estimatedTokens > 0
                  ? percent((item.tokens / usage.estimatedTokens) * 100)
                  : null;
              return (
                <div className="usage-bar-breakdown" key={item.id}>
                  <div className="usage-bar-summary">
                    <span>{item.label}</span>
                    <span>
                      {count(item.tokens)} · {ratio === null ? "—" : `${ratio.toFixed(1)}%`}
                    </span>
                  </div>
                  <div className="usage-bar-track">
                    <span className="usage-bar-fill" style={{ width: `${ratio ?? 0}%` }} />
                  </div>
                </div>
              );
            })}
            {!usage && <p className="usage-bar-note">发送消息后显示实际请求的上下文结构。</p>}
            {usage && <p className="usage-bar-note">按消息大小估算，并非供应商精确计数</p>}
            {metrics?.historyOnly && (
              <p className="usage-bar-note">旧会话仅统计保留的消息，不含当时的系统提示和工具定义。</p>
            )}
            {metrics?.tpsEstimated && known(metrics.tps) && (
              <p className="usage-bar-note">历史速度按记录的总响应时间估算，包含首字等待。</p>
            )}
          </div>
        )}
      </div>
    </div>
  );
}
