import { Bot, Brain, Check, ChevronRight, Copy, LoaderCircle, UserRound, Wrench } from "lucide-react";
import { useState } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import type { ChatMessage as Message, ProcessEntry } from "../types";
import "./ChatMessage.css";

function MarkdownText({ content }: { content: string }) {
  return (
    <ReactMarkdown
      remarkPlugins={[remarkGfm]}
      components={{
        a: ({ children, href }) => (
          <a href={href} target="_blank" rel="noreferrer">
            {children}
          </a>
        ),
      }}
    >
      {content}
    </ReactMarkdown>
  );
}

function ProcessDetails({ entry }: { entry: ProcessEntry }) {
  return (
    <details className={`message-process-entry ${entry.status}`}>
      <summary>
        <ChevronRight size={14} className="process-chevron" />
        {entry.status === "running" ? (
          <LoaderCircle size={15} className="spin" />
        ) : entry.kind === "thinking" ? (
          <Brain size={15} />
        ) : (
          <Wrench size={15} />
        )}
        <span>{entry.kind === "thinking" ? "思考" : (entry.name ?? "工具")}</span>
        <small>
          {entry.status === "running"
            ? "进行中"
            : entry.status === "error"
              ? "执行失败"
              : entry.status === "cancelled"
                ? "已停止"
                : "已完成"}
        </small>
        {entry.durationMs !== undefined && (
          <time>
            {entry.durationMs >= 1000
              ? `${(entry.durationMs / 1000).toFixed(1)} 秒`
              : `${Math.round(entry.durationMs)} ms`}
          </time>
        )}
      </summary>
      <div className="message-process-detail">
        {entry.args !== undefined && (
          <>
            <strong>输入</strong>
            <pre>{typeof entry.args === "string" ? entry.args : JSON.stringify(entry.args, null, 2)}</pre>
          </>
        )}
        {entry.text ? (
          entry.kind === "thinking" ? (
            <div className="process-thinking-text">{entry.text}</div>
          ) : (
            <>
              <strong>结果</strong>
              <pre>{entry.text}</pre>
            </>
          )
        ) : (
          <p>
            {entry.status === "running"
              ? "正在等待内容…"
              : entry.kind === "thinking"
                ? "该模型未返回可展示的思考文本。"
                : "此记录没有可展示的输出。"}
          </p>
        )}
      </div>
    </details>
  );
}

export function ChatMessage({ message }: { message: Message }) {
  const [copied, setCopied] = useState(false);
  const isUser = message.role === "user";
  const process = message.process ??
    message.tools?.map((tool) => ({
      id: tool.id,
      kind: "tool" as const,
      name: tool.name,
      text: tool.output ?? "",
      status: tool.status,
      args: tool.args,
      durationMs: tool.durationMs,
    })) ?? [];
  const timeline = message.timeline ?? process;
  const hasTimelineText = timeline.some((entry) => entry.kind === "text" && entry.text);

  async function copy() {
    await navigator.clipboard.writeText(message.content);
    setCopied(true);
    window.setTimeout(() => setCopied(false), 1500);
  }

  return (
    <article
      className={`message ${isUser ? "user-message" : "assistant-message"} ${message.failed ? "failed" : ""}`}
    >
      <div className="message-avatar" aria-hidden="true">
        {isUser ? <UserRound size={18} /> : <Bot size={19} />}
      </div>
      <div className="message-body">
        <div className="message-author">
          <strong>{isUser ? "你" : "BigCode"}</strong>
        </div>

        {!isUser && timeline.length > 0 && (
          <div className="message-process message-timeline" aria-label="回复、思考与执行过程">
            {timeline.map((entry, index) =>
              entry.kind === "text" ? (
                entry.text ? (
                  <div className="message-content markdown message-timeline-text" key={entry.id}>
                    <MarkdownText content={entry.text} />
                    {message.streaming && index === timeline.length - 1 && (
                      <span className="stream-caret" aria-hidden="true" />
                    )}
                  </div>
                ) : null
              ) : (
                <ProcessDetails entry={entry} key={entry.id} />
              ),
            )}
          </div>
        )}

        {!hasTimelineText && (
          <div className={`message-content ${isUser ? "plain" : "markdown"}`}>
            {message.content ? (
              isUser ? (
                message.content
              ) : (
                <MarkdownText content={message.content} />
              )
            ) : message.streaming ? (
              <div className="typing-indicator" aria-label="正在生成回复">
                <span />
                <span />
                <span />
              </div>
            ) : null}
            {message.streaming && message.content && <span className="stream-caret" aria-hidden="true" />}
          </div>
        )}
        {!message.streaming && (
          <footer className="message-footer">
            {message.content && (
              <button
                type="button"
                aria-label={isUser ? "复制消息" : "复制回复"}
                onClick={() => void copy().catch(() => setCopied(false))}
              >
                {copied ? <Check size={14} /> : <Copy size={14} />}
                <span>{copied ? "已复制" : "复制"}</span>
              </button>
            )}
            <time
              dateTime={new Date(message.timestamp).toISOString()}
              title={new Date(message.timestamp).toLocaleString("zh-CN")}
            >
              {new Date(message.timestamp).toLocaleTimeString("zh-CN", {
                hour: "2-digit",
                minute: "2-digit",
              })}
            </time>
          </footer>
        )}
      </div>
    </article>
  );
}
