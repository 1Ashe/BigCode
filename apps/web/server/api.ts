import type { IncomingMessage, ServerResponse } from "node:http";
import {
  configureNetwork,
  errorText,
  loadConfig,
  providerProtocols,
  selectModel,
  type Config,
  type ProviderProtocol,
} from "@bigcode/core";
import {
  Session,
  lookup,
  displayHistory,
  replay,
  sessions,
  type Event,
  type Snapshot,
} from "@bigcode/runtime";
import { historyMetrics, projectChatHistory, type HistoryMessage } from "./chat-history.js";
import {
  discoverProviderModels,
  readModelRegistry,
  smartModelDefaults,
  writeModelRegistry,
  ModelConfigConflictError,
  ModelConfigError,
  type ModelRegistryInput,
} from "./model-config.js";
import { WorkspaceError, WorkspaceStore } from "./workspaces.js";

const BODY_LIMIT = 1024 * 1024;
const VERSION = "0.2.0";
const SESSION_ID = /^[a-zA-Z0-9_-]+$/;

export interface SessionSummary {
  id: string;
  title?: string;
  updatedAt: number;
  model: string;
  cwd: string;
  messageCount: number;
}

export type { HistoryMessage } from "./chat-history.js";

export type ApiMiddleware = (
  req: IncomingMessage,
  res: ServerResponse,
  next: (error?: unknown) => void,
) => Promise<void>;

class HttpError extends Error {
  constructor(
    readonly status: number,
    message: string,
  ) {
    super(message);
  }
}

function json(res: ServerResponse, status: number, value: unknown): void {
  if (res.destroyed || res.writableEnded) return;
  res.statusCode = status;
  res.setHeader("Content-Type", "application/json; charset=utf-8");
  res.setHeader("Cache-Control", "no-store");
  res.setHeader("X-Content-Type-Options", "nosniff");
  res.end(JSON.stringify(value));
}

function event(res: ServerResponse, value: unknown): void {
  if (!res.destroyed && !res.writableEnded) res.write("data: " + JSON.stringify(value) + "\n\n");
}

async function readJson(req: IncomingMessage): Promise<unknown> {
  const declared = Number(req.headers["content-length"]);
  if (Number.isFinite(declared) && declared > BODY_LIMIT) {
    req.resume();
    throw new HttpError(413, "Request body exceeds 1 MB");
  }
  const contentType = req.headers["content-type"]?.split(";", 1)[0].trim().toLowerCase();
  if (contentType !== "application/json" && !contentType?.endsWith("+json")) {
    req.resume();
    throw new HttpError(415, "Expected an application/json request body");
  }

  const chunks: Buffer[] = [];
  let size = 0;
  let oversized = false;
  for await (const chunk of req) {
    if (oversized) continue;
    const buffer = Buffer.isBuffer(chunk) ? chunk : Buffer.from(chunk as string);
    size += buffer.byteLength;
    if (size > BODY_LIMIT) {
      oversized = true;
      chunks.length = 0;
    } else {
      chunks.push(buffer);
    }
  }
  if (oversized) throw new HttpError(413, "Request body exceeds 1 MB");
  try {
    return JSON.parse(Buffer.concat(chunks).toString("utf8"));
  } catch {
    throw new HttpError(400, "Invalid JSON request body");
  }
}

function object(value: unknown): value is Record<string, unknown> {
  return !!value && typeof value === "object" && !Array.isArray(value);
}

function sessionId(value: unknown): string {
  if (typeof value !== "string" || !SESSION_ID.test(value)) {
    throw new HttpError(400, "sessionId must contain only letters, numbers, underscores, and hyphens");
  }
  return value;
}

function chatInput(value: unknown): {
  message: string;
  sessionId?: string;
  projectId?: string;
  model?: string;
  thinkingLevel?: "off" | "minimal" | "low" | "medium" | "high" | "xhigh" | "max";
} {
  if (!object(value) || typeof value.message !== "string" || !value.message.trim()) {
    throw new HttpError(400, "message must be a non-empty string");
  }
  if (value.sessionId !== undefined && typeof value.sessionId !== "string") {
    throw new HttpError(400, "sessionId must be a string");
  }
  if (value.model !== undefined && (typeof value.model !== "string" || !value.model.trim()))
    throw new HttpError(400, "model must be a non-empty reference");
  const levels = ["off", "minimal", "low", "medium", "high", "xhigh", "max"] as const;
  if (value.thinkingLevel !== undefined && !levels.includes(value.thinkingLevel as (typeof levels)[number]))
    throw new HttpError(400, "Invalid thinkingLevel");
  return {
    message: value.message,
    ...(value.sessionId === undefined ? {} : { sessionId: sessionId(value.sessionId) }),
    ...(value.projectId === undefined ? {} : { projectId: sessionId(value.projectId) }),
    ...(typeof value.model === "string" ? { model: value.model } : {}),
    ...(value.thinkingLevel === undefined
      ? {}
      : { thinkingLevel: value.thinkingLevel as (typeof levels)[number] }),
  };
}

function abortInput(value: unknown): { sessionId: string; projectId?: string } {
  if (!object(value)) throw new HttpError(400, "Expected a JSON object");
  return {
    sessionId: sessionId(value.sessionId),
    ...(value.projectId === undefined ? {} : { projectId: sessionId(value.projectId) }),
  };
}

function providerProtocol(value: unknown): ProviderProtocol {
  const protocol = providerProtocols.find((name) => name === value);
  if (!protocol) throw new HttpError(400, "不支持此 API 格式");
  return protocol;
}

function providerName(value: unknown): string {
  if (typeof value !== "string" || !/^[a-zA-Z0-9][\w.-]{0,63}$/.test(value))
    throw new HttpError(
      400,
      "Provider name must start with a letter or number and contain only word, dot, or dash characters",
    );
  return value;
}

function modelRegistryInput(value: unknown): ModelRegistryInput {
  if (!object(value) || !Array.isArray(value.providers))
    throw new HttpError(400, "providers must be an array");
  if (value.defaultModel !== undefined && typeof value.defaultModel !== "string")
    throw new HttpError(400, "defaultModel must be a string");
  for (const provider of value.providers) {
    if (!object(provider)) throw new HttpError(400, "Invalid provider");
    providerName(provider.name);
    if (provider.originalName !== undefined) providerName(provider.originalName);
    providerProtocol(provider.protocol);
    if (typeof provider.baseUrl !== "string") throw new HttpError(400, "Provider baseUrl must be a string");
    if (provider.apiKey !== undefined && typeof provider.apiKey !== "string")
      throw new HttpError(400, "apiKey must be a string");
    if (!Array.isArray(provider.models)) throw new HttpError(400, "Provider models must be an array");
    for (const model of provider.models) {
      if (
        !object(model) ||
        typeof model.key !== "string" ||
        !model.key ||
        typeof model.id !== "string" ||
        !model.id
      )
        throw new HttpError(400, "Model key and id are required");
      if (
        typeof model.contextWindow !== "number" ||
        !Number.isInteger(model.contextWindow) ||
        model.contextWindow <= 0
      )
        throw new HttpError(400, "Model contextWindow must be a positive integer");
      if (
        typeof model.maxOutputTokens !== "number" ||
        !Number.isInteger(model.maxOutputTokens) ||
        model.maxOutputTokens <= 0
      )
        throw new HttpError(400, "Model maxOutputTokens must be a positive integer");
    }
  }
  return value as unknown as ModelRegistryInput;
}

function isLocal(req: IncomingMessage): boolean {
  const address = req.socket.remoteAddress;
  return (
    !address ||
    address === "127.0.0.1" ||
    address === "::1" ||
    address === "0:0:0:0:0:0:0:1" ||
    address === "::ffff:127.0.0.1"
  );
}

function isLoopbackHostname(hostname: string): boolean {
  const normalized = hostname.toLowerCase();
  return normalized === "127.0.0.1" || normalized === "localhost" || normalized === "[::1]";
}

function checkRequestBoundary(req: IncomingMessage): void {
  if (!isLocal(req)) throw new HttpError(403, "The local Agent API is only available over loopback");
  const host = req.headers.host;
  let hostUrl: URL;
  try {
    hostUrl = new URL("http://" + host);
  } catch {
    throw new HttpError(403, "Invalid Host header");
  }
  if (!host || !isLoopbackHostname(hostUrl.hostname)) throw new HttpError(403, "Invalid Host header");

  const origin = req.headers.origin;
  if (origin) {
    let originUrl: URL;
    try {
      originUrl = new URL(origin);
    } catch {
      throw new HttpError(403, "Invalid Origin header");
    }
    if (
      originUrl.protocol !== "http:" ||
      !isLoopbackHostname(originUrl.hostname) ||
      originUrl.host.toLowerCase() !== hostUrl.host.toLowerCase()
    )
      throw new HttpError(403, "Cross-origin Agent requests are not allowed");
  }
  const fetchSite = req.headers["sec-fetch-site"];
  if (typeof fetchSite === "string" && !["same-origin", "same-site", "none"].includes(fetchSite))
    throw new HttpError(403, "Cross-site Agent requests are not allowed");
}

function allow(res: ServerResponse, methods: string): void {
  res.setHeader("Allow", methods);
  throw new HttpError(405, "Method not allowed");
}

export function createApiMiddleware(options: { workspace: string }): ApiMiddleware {
  configureNetwork();
  const initialConfig = loadConfig(options.workspace);
  const store = new WorkspaceStore(initialConfig.home, options.workspace);
  const active = new Map<string, { session: Session; cancel: () => void }>();
  const workspace = async (projectId?: string) => {
    const project = await store.get(projectId);
    return { project, config: loadConfig(project.path) };
  };
  const summary = (snapshot: Snapshot, config: Config): SessionSummary => ({
    id: snapshot.session_id,
    updatedAt: Math.round(snapshot.updated_at * 1000),
    model: snapshot.model ?? config.defaultModel ?? "",
    cwd: snapshot.cwd,
    messageCount: snapshot.message_count,
  });

  const historyTitle = (messages: HistoryMessage[]) => {
    const first = messages.find((message) => message.role === "user" && message.content.trim());
    return first ? first.content.trim().replace(/\s+/g, " ").slice(0, 60) : undefined;
  };
  const listSessions = (config: Config): SessionSummary[] =>
    sessions(config.state)
      .slice(0, 60)
      .map((snapshot) => ({
        ...summary(snapshot, config),
        title: historyTitle(
          projectChatHistory(snapshot.session_id, displayHistory(config.state, snapshot.session_id)),
        ),
      }));

  const getSession = (config: Config, id: string) => {
    let snapshot: Snapshot;
    try {
      snapshot = lookup(config.state, id);
      if (snapshot.version !== 3) throw new Error("Unsupported session");
    } catch {
      throw new HttpError(404, "Session not found");
    }
    const transcript = displayHistory(config.state, id);
    const messages = projectChatHistory(id, transcript);
    const model = config.models.get(snapshot.model ?? config.defaultModel ?? "");
    return {
      session: { ...summary(snapshot, config), title: historyTitle(messages) },
      messages,
      thinkingLevel: snapshot.thinking_level,
      metrics:
        snapshot.metrics ?? historyMetrics(transcript, replay(config.state, id), model?.entry.context_window),
    };
  };

  const chat = async (req: IncomingMessage, res: ServerResponse): Promise<void> => {
    const input = chatInput(await readJson(req));
    const { config, project } = await workspace(input.projectId);
    if (input.model || input.thinkingLevel) {
      const resumed = input.sessionId ? lookup(config.state, input.sessionId) : undefined;
      const model = selectModel(config, input.model ?? resumed?.model ?? config.defaultModel);
      if (input.thinkingLevel && input.thinkingLevel !== "off") {
        if (!(model.entry.thinking || model.entry.capabilities.supports_thinking))
          throw new HttpError(400, "This model does not support thinking");
        if (model.entry.thinking_levels.length && !model.entry.thinking_levels.includes(input.thinkingLevel))
          throw new HttpError(400, "Thinking level is not supported by this model");
      }
    }
    const requestedKey = input.sessionId ? project.id + ":" + input.sessionId : undefined;
    if (requestedKey && active.has(requestedKey)) {
      throw new HttpError(409, "Session already has an active turn");
    }

    res.statusCode = 200;
    res.setHeader("Content-Type", "text/event-stream; charset=utf-8");
    res.setHeader("Cache-Control", "no-cache, no-store, must-revalidate");
    res.setHeader("Connection", "keep-alive");
    res.setHeader("X-Accel-Buffering", "no");
    res.flushHeaders();

    let session: Session | undefined;
    let failure: unknown;
    let cancelled = false;
    const startup = new AbortController();
    const disconnected = (): void => {
      cancelled = true;
      startup.abort();
      if (!res.writableEnded) session?.abort();
    };
    res.once("close", disconnected);
    try {
      session = new Session(config, {
        resume: input.sessionId,
        model: input.model,
        thinkingLevel: input.thinkingLevel,
        output: (runtimeEvent: Event) => event(res, { type: "event", event: runtimeEvent }),
      });
      const key = project.id + ":" + session.id;
      if (active.has(key)) throw new HttpError(409, "Session already has an active turn");
      active.set(key, { session, cancel: disconnected });
      event(res, { type: "session", sessionId: session.id, model: session.ref });
      if (!cancelled && !res.destroyed) await session.start(startup.signal);
      if (!cancelled && !res.destroyed) {
        await session.turn(input.message);
        await session.supervisor.wait();
      }
    } catch (error) {
      if (!cancelled) failure = error;
    } finally {
      if (session) {
        const key = project.id + ":" + session.id;
        if (active.get(key)?.session === session) active.delete(key);
      }
      try {
        await session?.close();
      } catch (error) {
        failure ??= error;
      }
      if (failure !== undefined) event(res, { type: "error", message: errorText(failure) });
      else event(res, { type: "done" });
      res.off("close", disconnected);
      if (!res.destroyed && !res.writableEnded) res.end();
    }
  };

  return async (req, res, next): Promise<void> => {
    let requestUrl: URL;
    try {
      requestUrl = new URL(req.url ?? "/", "http://localhost");
    } catch {
      json(res, 400, { error: "Invalid request URL" });
      return;
    }
    const pathname = requestUrl.pathname.replace(/\/+$/, "") || "/";
    const projectId = requestUrl.searchParams.get("projectId") ?? undefined;
    if (pathname !== "/api" && !pathname.startsWith("/api/")) {
      next();
      return;
    }

    try {
      checkRequestBoundary(req);
      const method = req.method?.toUpperCase() ?? "GET";
      if (pathname === "/api/projects") {
        if (method === "GET") {
          json(res, 200, await store.list());
          return;
        }
        if (method === "POST") {
          const body = await readJson(req);
          if (!object(body) || typeof body.path !== "string")
            throw new HttpError(400, "Project path is required");
          if (body.name !== undefined && typeof body.name !== "string")
            throw new HttpError(400, "Project name must be a string");
          json(res, 200, await store.create({ name: body.name as string | undefined, path: body.path }));
          return;
        }
        allow(res, "GET, POST");
      }
      if (pathname === "/api/projects/default") {
        if (method !== "POST") allow(res, "POST");
        const body = await readJson(req);
        if (!object(body)) throw new HttpError(400, "Expected a JSON object");
        json(res, 200, await store.setDefault(sessionId(body.projectId)));
        return;
      }
      if (pathname === "/api/model-config") {
        if (method === "GET") {
          json(res, 200, readModelRegistry(initialConfig.home));
          return;
        }
        if (method === "PUT") {
          json(
            res,
            200,
            await writeModelRegistry(initialConfig.home, modelRegistryInput(await readJson(req))),
          );
          return;
        }
        allow(res, "GET, PUT");
      }
      if (pathname === "/api/models/discover") {
        if (method !== "POST") allow(res, "POST");
        const body = await readJson(req);
        if (!object(body) || typeof body.baseUrl !== "string")
          throw new HttpError(400, "baseUrl is required");
        if (body.apiKey !== undefined && typeof body.apiKey !== "string")
          throw new HttpError(400, "apiKey must be a string");
        const models = await discoverProviderModels(initialConfig.home, {
          name: providerName(body.name),
          baseUrl: body.baseUrl,
          protocol: providerProtocol(body.protocol),
          ...(typeof body.apiKey === "string" ? { apiKey: body.apiKey } : {}),
        });
        json(res, 200, { models });
        return;
      }
      if (pathname === "/api/models/defaults") {
        if (method !== "POST") allow(res, "POST");
        const body = await readJson(req);
        if (!object(body) || typeof body.id !== "string" || !body.id.trim())
          throw new HttpError(400, "Model id is required");
        json(res, 200, smartModelDefaults(body.id, providerProtocol(body.protocol)));
        return;
      }
      if (pathname === "/api/status") {
        if (method !== "GET") allow(res, "GET");
        const { config, project } = await workspace(projectId);
        json(res, 200, {
          model: config.defaultModel ?? "",
          workspace: config.cwd,
          version: VERSION,
          project,
        });
        return;
      }
      if (pathname === "/api/chat-models") {
        if (method !== "GET") allow(res, "GET");
        const { config } = await workspace(projectId);
        json(res, 200, {
          defaultModel: config.defaultModel,
          models: [...config.models.values()].map((model) => ({
            ref: model.ref,
            provider: model.name,
            id: model.entry.id ?? model.entry.model ?? model.ref.slice(model.ref.indexOf(":") + 1),
            contextWindow: model.entry.context_window,
            input: model.entry.capabilities.supports_images ? ["text", "image"] : ["text"],
            vision: !!model.entry.capabilities.supports_images,
            thinking: !!(model.entry.thinking || model.entry.capabilities.supports_thinking),
            thinkingLevel: model.entry.thinking_level,
            thinkingLevels: model.entry.thinking_levels,
          })),
        });
        return;
      }
      if (pathname === "/api/sessions") {
        if (method !== "GET") allow(res, "GET");
        const { config } = await workspace(projectId);
        json(res, 200, { sessions: listSessions(config) });
        return;
      }
      if (pathname.startsWith("/api/sessions/")) {
        if (method !== "GET") allow(res, "GET");
        const encoded = pathname.slice("/api/sessions/".length);
        if (!encoded || encoded.includes("/")) throw new HttpError(404, "API route not found");
        let id: string;
        try {
          id = sessionId(decodeURIComponent(encoded));
        } catch (error) {
          if (error instanceof URIError) throw new HttpError(400, "Invalid session id encoding");
          throw error;
        }
        const { config } = await workspace(projectId);
        json(res, 200, getSession(config, id));
        return;
      }
      if (pathname === "/api/chat") {
        if (method !== "POST") allow(res, "POST");
        await chat(req, res);
        return;
      }
      if (pathname === "/api/abort") {
        if (method !== "POST") allow(res, "POST");
        const input = abortInput(await readJson(req));
        const project = await store.get(input.projectId);
        active.get(project.id + ":" + input.sessionId)?.cancel();
        json(res, 200, { ok: true });
        return;
      }
      throw new HttpError(404, "API route not found");
    } catch (error) {
      if (res.headersSent) {
        if (!res.destroyed && !res.writableEnded) res.end();
        return;
      }
      const status =
        error instanceof HttpError
          ? error.status
          : error instanceof ModelConfigConflictError
            ? 409
            : error instanceof ModelConfigError || error instanceof WorkspaceError
              ? 400
              : 500;
      json(res, status, { error: errorText(error) });
    }
  };
}
