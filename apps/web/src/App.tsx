import { Bot, Bug, Menu, MessageSquareText, X } from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";
import {
  abortChat,
  getProjects,
  getChatModels,
  getSession,
  getSessions,
  getStatus,
  newMessage,
  setDefaultProject,
  streamChat,
} from "./api";
import { ChatMessage } from "./components/ChatMessage";
import { Composer } from "./components/Composer";
import { effectiveLevel } from "./components/ModelPicker";
import { ProjectDialog } from "./components/ProjectDialog";
import { SettingsDialog } from "./components/SettingsDialog";
import { Sidebar } from "./components/Sidebar";
import { friendlyError } from "./errors";
import { RequestGeneration } from "./request-generation";
import { applyRuntimeEvent, finishMessage } from "./chat-state";
import type {
  ChatMetrics,
  ChatModel,
  ContextUsage,
  ReasoningLevel,
  RuntimeEvent,
  SessionSummary,
  WebStatus,
  WorkspaceProject,
} from "./types";

export default function App() {
  const [messages, setMessages] = useState<ReturnType<typeof newMessage>[]>([]);
  const [sessions, setSessions] = useState<SessionSummary[]>([]);
  const [sessionId, setSessionId] = useState<string>();
  const [sessionModel, setSessionModel] = useState<string>();
  const [models, setModels] = useState<ChatModel[]>([]);
  const [requestedLevel, setThinkingLevel] = useState<ReasoningLevel | "off">();
  const [modelError, setModelError] = useState<string>();
  const [loadingModels, setLoadingModels] = useState(true);
  const [retryModels, setRetryModels] = useState(0);
  const [metrics, setMetrics] = useState<ChatMetrics>();
  const [contextUsage, setContextUsage] = useState<ContextUsage>();
  const [status, setStatus] = useState<WebStatus>();
  const [projects, setProjects] = useState<WorkspaceProject[]>([]);
  const [currentProjectId, setCurrentProjectId] = useState<string>();
  const [projectDialogOpen, setProjectDialogOpen] = useState(false);
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [input, setInput] = useState("");
  const [sending, setSending] = useState(false);
  const [loadingHistory, setLoadingHistory] = useState(false);
  const [sidebarOpen, setSidebarOpen] = useState(false);
  const [error, setError] = useState<string>();
  const controller = useRef<AbortController | null>(null);
  const historyGeneration = useRef(new RequestGeneration());
  const projectGeneration = useRef(new RequestGeneration());
  const sessionRef = useRef<string | undefined>(undefined);
  const endOfMessages = useRef<HTMLDivElement>(null);

  const refreshSessions = useCallback(async () => {
    try {
      setSessions(await getSessions(currentProjectId));
    } catch {
      // A chat response is more important than refreshing the auxiliary list.
    }
  }, [currentProjectId]);

  useEffect(() => {
    if (!currentProjectId || settingsOpen) return;
    let active = true;
    setLoadingModels(true);
    setModelError(undefined);
    getChatModels(currentProjectId)
      .then((data) => {
        if (!active) return;
        setModels(data.models);
        setStatus((current) => (current ? { ...current, model: data.defaultModel ?? "" } : current));
      })
      .catch((reason: unknown) => {
        if (!active) return;
        setModels([]);
        setModelError(reason instanceof Error ? reason.message : "无法读取模型列表");
      })
      .finally(() => {
        if (active) setLoadingModels(false);
      });
    return () => {
      active = false;
    };
  }, [currentProjectId, settingsOpen, retryModels]);

  const selectedModel = sessionModel || status?.model || (models.length === 1 ? models[0].ref : undefined);
  const chosen = models.find((item) => item.ref === selectedModel);
  const thinkingLevel = effectiveLevel(chosen, requestedLevel);

  useEffect(() => {
    getProjects()
      .then(async (registry) => {
        setProjects(registry.projects);
        setCurrentProjectId(registry.defaultProjectId);
        const [nextStatus, nextSessions] = await Promise.all([
          getStatus(registry.defaultProjectId),
          getSessions(registry.defaultProjectId),
        ]);
        setStatus(nextStatus);
        setSessions(nextSessions);
      })
      .catch((reason: unknown) => setError(reason instanceof Error ? reason.message : String(reason)));
  }, []);

  useEffect(() => {
    endOfMessages.current?.scrollIntoView({ block: "end" });
  }, [messages, sending]);

  function selectSession(id: string) {
    if (sending) return;
    const ticket = historyGeneration.current.next();
    setSessionId(id);
    sessionRef.current = id;
    setSidebarOpen(false);
    setError(undefined);
    setMessages([]);
    setSessionModel(undefined);
    setMetrics(undefined);
    setContextUsage(undefined);
    setLoadingHistory(true);
    getSession(id, currentProjectId)
      .then((history) => {
        if (historyGeneration.current.isCurrent(ticket)) {
          setMessages(history.messages);
          setSessionModel(history.session.model);
          setThinkingLevel(history.thinkingLevel);
          setMetrics(history.metrics);
          setContextUsage(history.metrics?.context ?? undefined);
        }
      })
      .catch((reason: unknown) => {
        if (historyGeneration.current.isCurrent(ticket))
          setError(reason instanceof Error ? reason.message : String(reason));
      })
      .finally(() => {
        if (historyGeneration.current.isCurrent(ticket)) setLoadingHistory(false);
      });
  }

  function newChat() {
    if (sending) return;
    historyGeneration.current.next();
    setLoadingHistory(false);
    setMessages([]);
    setSessionId(undefined);
    setSessionModel(undefined);
    setThinkingLevel(undefined);
    setMetrics(undefined);
    setContextUsage(undefined);
    sessionRef.current = undefined;
    setInput("");
    setError(undefined);
    setSidebarOpen(false);
  }

  function selectProject(id: string) {
    if (sending || id === currentProjectId) return;
    historyGeneration.current.next();
    const ticket = projectGeneration.current.next();
    setLoadingHistory(false);
    setCurrentProjectId(id);
    setMessages([]);
    setSessions([]);
    setSessionId(undefined);
    setSessionModel(undefined);
    setThinkingLevel(undefined);
    setLoadingModels(true);
    setModels([]);
    setMetrics(undefined);
    setContextUsage(undefined);
    sessionRef.current = undefined;
    setStatus(undefined);
    setError(undefined);
    setSidebarOpen(false);
    setDefaultProject(id)
      .then(async () => {
        const [nextStatus, nextSessions] = await Promise.all([getStatus(id), getSessions(id)]);
        if (!projectGeneration.current.isCurrent(ticket)) return;
        setStatus(nextStatus);
        setSessions(nextSessions);
      })
      .catch((reason: unknown) => {
        if (projectGeneration.current.isCurrent(ticket))
          setError(reason instanceof Error ? reason.message : String(reason));
      });
  }

  function projectCreated(registry: { defaultProjectId: string; projects: WorkspaceProject[] }) {
    setProjectDialogOpen(false);
    setProjects(registry.projects);
    selectProject(registry.defaultProjectId);
  }

  async function send(override?: string) {
    const text = (override ?? input).trim();
    if (!text || sending || loadingHistory || !currentProjectId) return;
    if (!chosen || loadingModels || modelError) return;

    const user = newMessage("user", text);
    const assistant = newMessage("assistant");
    assistant.streaming = true;
    assistant.process = [];
    setMessages((current) => [...current, user, assistant]);
    setInput("");
    setSending(true);
    setError(undefined);

    const abort = new AbortController();
    let cancelled = false;
    controller.current = abort;
    const patchAssistant = (patch: (message: typeof assistant) => typeof assistant) => {
      setMessages((current) =>
        current.map((message) => (message.id === assistant.id ? patch(message) : message)),
      );
    };
    const fail = (message: string) => {
      const friendly = friendlyError(message);
      patchAssistant((current) => ({
        ...current,
        failed: true,
        content: current.content || friendly,
      }));
    };
    const runtimeEvent = (event: RuntimeEvent) => {
      patchAssistant((current) => applyRuntimeEvent(current, event));
      if (event.event_type === "metrics" && event.metrics) setMetrics(event.metrics);
      if (event.event_type === "context" && event.context) setContextUsage(event.context);
      if (event.event_type === "turn_completed") {
        if (event.metadata?.metrics) setMetrics(event.metadata.metrics as ChatMetrics);
        if (event.stop_reason === "cancelled") {
          cancelled = true;
          patchAssistant((current) => ({ ...current, content: current.content || "已停止生成。" }));
          return;
        }
        const answer = String(event.assistant_text ?? "");
        if (answer) patchAssistant((current) => ({ ...current, content: current.content || answer }));
      } else if (event.event_type === "error") {
        const message = String(event.message ?? "对话请求失败");
        if (!/^Operation cancelled$/i.test(message)) fail(message);
      }
    };

    try {
      await streamChat({
        message: text,
        sessionId: sessionRef.current,
        projectId: currentProjectId,
        model: selectedModel,
        thinkingLevel,
        signal: abort.signal,
        onSession: ({ sessionId: id, model }) => {
          sessionRef.current = id;
          setSessionId(id);
          setSessionModel(model);
        },
        onEvent: runtimeEvent,
      });
    } catch (reason) {
      if (reason instanceof DOMException && reason.name === "AbortError") {
        cancelled = true;
        patchAssistant((current) => ({
          ...current,
          content: current.content || "已停止生成。",
        }));
      } else {
        fail(reason instanceof Error ? reason.message : String(reason));
      }
    } finally {
      controller.current = null;
      setSending(false);
      patchAssistant((current) =>
        finishMessage(
          {
            ...current,
            content: current.content || (current.failed ? current.content : "本轮已完成，但没有返回文本。"),
          },
          cancelled,
        ),
      );
      void refreshSessions();
    }
  }

  function stop() {
    controller.current?.abort();
    const id = sessionRef.current;
    if (id) void abortChat(id, currentProjectId).catch(() => undefined);
  }

  const title = messages.find((message) => message.role === "user")?.content ?? "新对话";

  return (
    <div className="app-shell">
      <Sidebar
        open={sidebarOpen}
        sessions={sessions}
        activeId={sessionId}
        status={status}
        projects={projects}
        currentProjectId={currentProjectId}
        onClose={() => setSidebarOpen(false)}
        onNew={newChat}
        onSelect={selectSession}
        onSelectProject={selectProject}
        onNewProject={() => setProjectDialogOpen(true)}
        onOpenSettings={() => setSettingsOpen(true)}
      />

      <main className="main-panel">
        <header className="main-header">
          <button
            type="button"
            className="icon-button menu-button"
            aria-label="打开会话列表"
            onClick={() => setSidebarOpen(true)}
          >
            <Menu size={20} />
          </button>
          <div className="conversation-title">
            <MessageSquareText size={18} />
            <h1>{title.length > 42 ? `${title.slice(0, 42)}…` : title}</h1>
          </div>
          <div className="header-model" title={status?.workspace}>
            <span className="status-dot" />
            {selectedModel || "未配置模型"}
          </div>
        </header>

        <section className="chat-scroll" aria-live="polite">
          {loadingHistory ? (
            <div className="center-state">
              <span className="loading-ring" />
              <p>正在载入会话…</p>
            </div>
          ) : messages.length === 0 ? (
            <div className="welcome welcome-minimal">
              <div className="welcome-mark">
                <Bot size={34} />
              </div>
              <h2>开始一个新对话</h2>
              <p>{status?.project.name ?? "当前项目"} · 输入问题即可开始</p>
            </div>
          ) : (
            <div className="message-list">
              {messages.map((message) => (
                <ChatMessage key={message.id} message={message} />
              ))}
            </div>
          )}
          <div ref={endOfMessages} />
        </section>

        {error && (
          <div className="error-banner" role="alert">
            <Bug size={17} />
            <span>{error}</span>
            <button type="button" aria-label="关闭错误提示" onClick={() => setError(undefined)}>
              <X size={16} />
            </button>
          </div>
        )}

        {modelError ? (
          <div role="alert" className="error-banner">
            <span>{modelError}</span>
            <button type="button" onClick={() => setRetryModels((value) => value + 1)}>
              重试
            </button>
          </div>
        ) : (
          !loadingModels &&
          !chosen &&
          !loadingHistory && (
            <div className="model-notice" role="status">
              {models.length ? "请在右下角选择可用模型" : "尚未配置模型"}
              <button type="button" onClick={() => setSettingsOpen(true)}>
                管理模型
              </button>
            </div>
          )
        )}
        <Composer
          value={input}
          sending={sending}
          disabled={loadingHistory || !currentProjectId}
          modelReady={!!chosen && !loadingModels && !modelError}
          onChange={setInput}
          onSend={() => void send()}
          onStop={stop}
          models={models}
          selectedModel={selectedModel}
          thinkingLevel={thinkingLevel}
          onModelChange={(ref, level) => {
            setSessionModel(ref);
            setThinkingLevel(level);
            if (ref !== selectedModel) {
              setMetrics(undefined);
              setContextUsage(undefined);
            }
          }}
          onManageModels={() => setSettingsOpen(true)}
          metrics={metrics}
          contextUsage={contextUsage}
          contextWindow={chosen?.contextWindow}
          hasMessages={messages.length > 0}
        />
      </main>
      <ProjectDialog
        open={projectDialogOpen}
        onClose={() => setProjectDialogOpen(false)}
        onCreated={projectCreated}
      />
      <SettingsDialog
        open={settingsOpen}
        onClose={() => setSettingsOpen(false)}
        onSaved={(defaultModel) => {
          setSettingsOpen(false);
          if (!sessionId) {
            setSessionModel(undefined);
            setThinkingLevel(undefined);
          }
          setStatus((current) => (current ? { ...current, model: defaultModel ?? "" } : current));
        }}
      />
    </div>
  );
}
