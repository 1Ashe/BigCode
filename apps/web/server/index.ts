import { createServer } from "node:http";
import type { IncomingMessage, ServerResponse } from "node:http";
import { readFile, realpath, stat } from "node:fs/promises";
import { extname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { inside } from "@bigcode/core";
import { createApiMiddleware } from "./api.js";
import { findWorkspaceRoot } from "./workspace.js";

const MIME: Record<string, string> = {
  ".css": "text/css; charset=utf-8",
  ".gif": "image/gif",
  ".html": "text/html; charset=utf-8",
  ".ico": "image/x-icon",
  ".jpeg": "image/jpeg",
  ".jpg": "image/jpeg",
  ".js": "text/javascript; charset=utf-8",
  ".json": "application/json; charset=utf-8",
  ".map": "application/json; charset=utf-8",
  ".mjs": "text/javascript; charset=utf-8",
  ".png": "image/png",
  ".svg": "image/svg+xml; charset=utf-8",
  ".txt": "text/plain; charset=utf-8",
  ".wasm": "application/wasm",
  ".webp": "image/webp",
  ".woff": "font/woff",
  ".woff2": "font/woff2",
};

function text(res: ServerResponse, status: number, message: string): void {
  if (res.destroyed || res.writableEnded) return;
  res.statusCode = status;
  res.setHeader("Content-Type", "text/plain; charset=utf-8");
  res.setHeader("X-Content-Type-Options", "nosniff");
  res.end(message);
}

async function fileWithin(root: string, candidate: string): Promise<string | undefined> {
  let file: string;
  try {
    file = await realpath(candidate);
  } catch {
    return undefined;
  }
  if (!inside(root, file)) throw new Error("Static path escapes the distribution directory");
  let info = await stat(file);
  if (info.isDirectory()) {
    try {
      file = await realpath(join(file, "index.html"));
    } catch {
      return undefined;
    }
    if (!inside(root, file)) throw new Error("Static path escapes the distribution directory");
    info = await stat(file);
  }
  return info.isFile() ? file : undefined;
}

async function serveStatic(req: IncomingMessage, res: ServerResponse, distribution: string): Promise<void> {
  const method = req.method?.toUpperCase() ?? "GET";
  if (method !== "GET" && method !== "HEAD") {
    res.setHeader("Allow", "GET, HEAD");
    text(res, 405, "Method not allowed");
    return;
  }

  let pathname: string;
  try {
    pathname = decodeURIComponent(new URL(req.url ?? "/", "http://localhost").pathname);
  } catch {
    text(res, 400, "Invalid request URL");
    return;
  }
  if (pathname.includes("\0")) {
    text(res, 400, "Invalid request path");
    return;
  }

  let root: string;
  try {
    root = await realpath(distribution);
  } catch {
    text(res, 404, "Web distribution not found; build apps/web first");
    return;
  }

  let file: string | undefined;
  try {
    const candidate = resolve(root, "." + pathname);
    if (!inside(root, candidate)) {
      text(res, 403, "Forbidden");
      return;
    }
    file = await fileWithin(root, candidate);
    const navigation = !extname(pathname) || (req.headers.accept ?? "").includes("text/html");
    if (!file && navigation) file = await fileWithin(root, join(root, "index.html"));
  } catch {
    text(res, 403, "Forbidden");
    return;
  }
  if (!file) {
    text(res, 404, "Not found");
    return;
  }

  const body = await readFile(file);
  const extension = extname(file).toLowerCase();
  res.statusCode = 200;
  res.setHeader("Content-Type", MIME[extension] ?? "application/octet-stream");
  res.setHeader("Content-Length", body.byteLength);
  res.setHeader("X-Content-Type-Options", "nosniff");
  res.setHeader("Cache-Control", extension === ".html" ? "no-cache" : "public, max-age=3600");
  res.end(method === "HEAD" ? undefined : body);
}

const workspace = findWorkspaceRoot();
const distribution = fileURLToPath(new URL("../dist", import.meta.url));
const api = createApiMiddleware({ workspace });
const value = process.env.BIGCODE_WEB_PORT?.trim();
const port = Number(value || "4173");
if (!Number.isInteger(port) || port < 1 || port > 65535) {
  throw new Error("BIGCODE_WEB_PORT must be an integer between 1 and 65535");
}

const server = createServer((req, res) => {
  const fail = (error: unknown): void => {
    console.error(error);
    if (res.headersSent) {
      if (!res.destroyed && !res.writableEnded) res.end();
    } else {
      text(res, 500, "Internal server error");
    }
  };
  void api(req, res, (error) => {
    if (error !== undefined) {
      fail(error);
      return;
    }
    void serveStatic(req, res, distribution).catch(fail);
  }).catch(fail);
});

server.listen(port, "127.0.0.1", () => {
  console.log("BigCode Web listening on http://127.0.0.1:" + port);
});
