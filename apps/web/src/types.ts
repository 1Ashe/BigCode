export interface WorkspaceProject {
  id: string;
  name: string;
  path: string;
  createdAt: number;
}

export interface WorkspaceRegistry {
  version: 1;
  defaultProjectId: string;
  projects: WorkspaceProject[];
}

export interface WebStatus {
  model: string;
  workspace: string;
  version: string;
  project: WorkspaceProject;
}

export interface SessionSummary {
  id: string;
  title?: string;
  updatedAt: number;
  model?: string;
  cwd?: string;
  messageCount: number;
}

export interface ToolActivity {
  id: string;
  name: string;
  status: "running" | "done" | "error";
  durationMs?: number;
  args?: unknown;
  output?: string;
}

export interface ProcessEntry {
  id: string;
  kind: "thinking" | "tool";
  name?: string;
  text: string;
  status: "running" | "done" | "error" | "cancelled";
  durationMs?: number;
  args?: unknown;
}

export interface ResponseTextEntry {
  id: string;
  kind: "text";
  text: string;
}

export type MessageTimelineEntry = ProcessEntry | ResponseTextEntry;

export interface ContextUsage {
  window: number;
  estimatedTokens: number;
  estimated: true;
  breakdown: { id: string; label: string; tokens: number }[];
}

export interface ChatMetrics {
  usage: { input: number; output: number; cacheRead: number; cacheWrite: number; totalTokens: number };
  tps: number | null;
  tpsEstimated?: boolean;
  historyOnly?: boolean;
  cacheHitRate: number | null;
  generationMs: number;
  requestCount: number;
  context?: ContextUsage | null;
}

export interface ChatModel {
  ref: string;
  provider: string;
  id: string;
  contextWindow: number;
  input?: string[];
  vision?: boolean;
  thinking: boolean;
  thinkingLevel?: ReasoningLevel;
  thinkingLevels: ReasoningLevel[];
}

export interface ChatMessage {
  id: string;
  role: "user" | "assistant";
  content: string;
  timestamp: number;
  streaming?: boolean;
  failed?: boolean;
  tools?: ToolActivity[];
  process?: ProcessEntry[];
  timeline?: MessageTimelineEntry[];
  metrics?: ChatMetrics;
  responseParts?: Record<string, string>;
}

export interface RuntimeEvent {
  event_type: string;
  stop_reason?: string;
  text?: unknown;
  assistant_text?: unknown;
  message?: unknown;
  tool_use_id?: string;
  tool_name?: string;
  is_error?: boolean;
  duration_ms?: number;
  status?: string;
  metadata?: Record<string, unknown>;
  thinking_id?: string;
  response_id?: string;
  args?: unknown;
  output?: string;
  context?: ContextUsage;
  metrics?: ChatMetrics;
}

export interface SessionHistory {
  session: SessionSummary;
  messages: ChatMessage[];
  thinkingLevel?: ReasoningLevel | "off";
  metrics?: ChatMetrics;
}

export type ReasoningLevel = "minimal" | "low" | "medium" | "high" | "xhigh" | "max";

export interface ModelEditor {
  key: string;
  id: string;
  contextWindow: number;
  maxOutputTokens: number;
  autoConfig: boolean;
  input: string[];
  thinking: boolean;
  thinkingLevel?: ReasoningLevel;
  thinkingLevels: ReasoningLevel[];
  capabilities: Record<string, boolean>;
  temperature?: number;
}

export interface ProviderEditor {
  name: string;
  baseUrl: string;
  protocol: import("@bigcode/core").ProviderProtocol;
  hasApiKey: boolean;
  apiKeyEnv?: string;
  apiKey?: string;
  originalName?: string;
  models: ModelEditor[];
}

export interface ModelRegistryView {
  revision: string;
  providers: ProviderEditor[];
  defaultModel?: string;
}
