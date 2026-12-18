import type {
  ChatMessage,
  ChatModel,
  ModelEditor,
  ModelRegistryView,
  RuntimeEvent,
  SessionHistory,
  SessionSummary,
  WebStatus,
  WorkspaceRegistry,
} from "./types";

async function errorMessage(response: Response) {
  try {
    const data = (await response.json()) as { error?: string; message?: string };
    return data.error ?? data.message ?? `请求失败（${response.status}）`;
  } catch {
    return `请求失败（${response.status}）`;
  }
}

async function request<T>(url: string, init?: RequestInit): Promise<T> {
  const response = await fetch(url, init);
  if (!response.ok) throw new Error(await errorMessage(response));
  return (await response.json()) as T;
}

export function getStatus(projectId?: string) {
  return request<WebStatus>("/api/status" + projectQuery(projectId));
}

export async function getChatModels(projectId?: string) {
  const response = await fetch("/api/chat-models" + projectQuery(projectId), { cache: "no-store" });
  if (response.status === 404 || response.headers.get("content-type")?.includes("text/html")) {
    throw new Error(
      "当前 Web 服务版本过旧，无法切换模型或获取用量。请停止旧服务，执行 pnpm build && pnpm start:web 后刷新。",
    );
  }
  if (!response.ok) throw new Error(await errorMessage(response));
  const data = (await response.json()) as { models: ChatModel[]; defaultModel?: string };
  if (!Array.isArray(data.models)) throw new Error("模型列表格式错误，请检查 Web 服务版本。");
  return data;
}

export async function getSessions(projectId?: string) {
  const data = await request<{ sessions: SessionSummary[] }>("/api/sessions" + projectQuery(projectId));
  return data.sessions;
}

export function getSession(id: string, projectId?: string) {
  return request<SessionHistory>(`/api/sessions/${encodeURIComponent(id)}` + projectQuery(projectId));
}

export function abortChat(sessionId: string, projectId?: string) {
  return request<{ ok: boolean }>("/api/abort", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ sessionId, projectId }),
  });
}

function projectQuery(projectId?: string) {
  return projectId ? "?projectId=" + encodeURIComponent(projectId) : "";
}

export function getProjects() {
  return request<WorkspaceRegistry>("/api/projects");
}

export function createProject(input: { name?: string; path: string }) {
  return request<WorkspaceRegistry>("/api/projects", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(input),
  });
}

export function setDefaultProject(projectId: string) {
  return request<WorkspaceRegistry>("/api/projects/default", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ projectId }),
  });
}

export function getModelConfig() {
  return request<ModelRegistryView>("/api/model-config");
}

export function saveModelConfig(input: ModelRegistryView) {
  return request<ModelRegistryView>("/api/model-config", {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(input),
  });
}

export async function discoverModels(input: {
  name: string;
  baseUrl: string;
  protocol: string;
  apiKey?: string;
}) {
  const data = await request<{ models: ModelEditor[] }>("/api/models/discover", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(input),
  });
  return data.models;
}

export function getModelDefaults(id: string, protocol: string) {
  return request<ModelEditor>("/api/models/defaults", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ id, protocol }),
  });
}

interface StreamOptions {
  message: string;
  sessionId?: string;
  projectId?: string;
  model?: string;
  thinkingLevel?: string;
  signal: AbortSignal;
  onSession: (session: { sessionId: string; model: string }) => void;
  onEvent: (event: RuntimeEvent) => void;
}

type Payload =
  | { type: "session"; sessionId: string; model: string }
  | { type: "event"; event: RuntimeEvent }
  | { type: "done" }
  | { type: "error"; message: string };

export async function streamChat(options: StreamOptions) {
  const response = await fetch("/api/chat", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      message: options.message,
      sessionId: options.sessionId,
      projectId: options.projectId,
      model: options.model,
      thinkingLevel: options.thinkingLevel,
    }),
    signal: options.signal,
  });
  if (!response.ok) throw new Error(await errorMessage(response));
  if (!response.body) throw new Error("当前浏览器不支持流式响应");

  let completed = false;
  let failure: string | undefined;
  const dispatch = (block: string) => {
    const data = block
      .split(/\r?\n/)
      .filter((line) => line.startsWith("data:"))
      .map((line) => line.slice(5).trimStart())
      .join("\n");
    if (!data) return;
    const payload = JSON.parse(data) as Payload;
    if (payload.type === "session") options.onSession(payload);
    else if (payload.type === "event") options.onEvent(payload.event);
    else if (payload.type === "done") completed = true;
    else if (payload.type === "error") failure = payload.message;
  };

  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  while (true) {
    const { done, value } = await reader.read();
    buffer += decoder.decode(value, { stream: !done });
    const blocks = buffer.split(/\r?\n\r?\n/);
    buffer = blocks.pop() ?? "";
    for (const block of blocks)
      if (block.trim()) {
        dispatch(block);
      }
    if (done) break;
  }
  if (buffer.trim()) {
    dispatch(buffer);
  }
  if (failure) throw new Error(failure);
  if (!completed) throw new Error("连接在回复完成前中断，请重试");
}

export function newMessage(role: ChatMessage["role"], content = ""): ChatMessage {
  return {
    id: `${role}-${crypto.randomUUID()}`,
    role,
    content,
    timestamp: Date.now(),
  };
}
