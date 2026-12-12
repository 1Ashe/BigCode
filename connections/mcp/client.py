from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from bigcode.coding.config import McpServerConfig
from bigcode.coding.mcp import McpCapability


class McpClientManager:
    def __init__(self, servers: dict[str, McpServerConfig], *, enabled: bool = True, log_dir: Path | None = None) -> None:
        self.servers = servers
        self.enabled = enabled
        self.log_dir = log_dir
        self.capabilities: list[McpCapability] = []
        self._fastmcp_available = _fastmcp_available()
        self._clients: dict[str, Any] = {}
        self._contexts: dict[str, Any] = {}
        self._server_descriptions: dict[str, str] = {}

    def _timeout_for(self, server_name: str | None = None) -> float:
        server = self.servers.get(server_name or "") if server_name else None
        raw = server.config.get("timeout") if server else None
        if isinstance(raw, (int, float)) and raw > 0:
            return float(raw)
        return 30.0

    @property
    def fastmcp_available(self) -> bool:
        return self._fastmcp_available

    async def discover(self, server_name: str | None = None) -> list[McpCapability]:
        if not self.enabled:
            return []
        if not self._fastmcp_available:
            return []

        names = [server_name] if server_name else list(self.servers)
        discovered: list[McpCapability] = []
        for name in names:
            server = self.servers.get(name or "")
            if not server or not server.enabled:
                continue
            try:
                timeout = self._timeout_for(server.name)
                client = await self._with_timeout(self._client_for(server.name), server.name, "connect", timeout)
                if server.name not in self._server_descriptions:
                    self._server_descriptions[server.name] = _extract_server_description(client)
                tools = await self._with_timeout(_maybe_await(client.list_tools()), server.name, "list_tools", timeout)
                for tool in tools or []:
                    annotations = _obj_get(tool, "annotations", {}) or {}
                    meta = _obj_get(tool, "_meta", {}) or {}
                    discovered.append(
                        McpCapability(
                            kind="tool",
                            server=server.name,
                            name=_obj_get(tool, "name", ""),
                            description=_obj_get(tool, "description", ""),
                            schema=_obj_get(tool, "inputSchema", {}) or _obj_get(tool, "input_schema", {}) or {},
                            read_only_hint=_hint_bool(tool, annotations, "readOnlyHint", "read_only_hint"),
                            destructive_hint=_hint_bool(tool, annotations, "destructiveHint", "destructive_hint"),
                            open_world_hint=_hint_bool(tool, annotations, "openWorldHint", "open_world_hint"),
                            search_hint=_meta_str(meta, "anthropic/searchHint"),
                            always_load=bool(_obj_get(meta, "anthropic/alwaysLoad", False)),
                        )
                    )
                for resource in await self._with_timeout(_safe_list(client, "list_resources"), server.name, "list_resources", timeout):
                    discovered.append(McpCapability(kind="resource", server=server.name, name=_obj_get(resource, "uri", "") or _obj_get(resource, "name", ""), description=_obj_get(resource, "description", "")))
                for prompt in await self._with_timeout(_safe_list(client, "list_prompts"), server.name, "list_prompts", timeout):
                    discovered.append(McpCapability(kind="prompt", server=server.name, name=_obj_get(prompt, "name", ""), description=_obj_get(prompt, "description", "")))
            except Exception:
                continue
        self.capabilities = discovered
        return discovered

    async def call_tool(self, server_name: str, tool_name: str, arguments: dict) -> dict[str, Any]:
        if not self.enabled:
            raise RuntimeError("MCP is disabled.")
        if not self._fastmcp_available:
            raise RuntimeError("FastMCP is not installed in this environment.")
        timeout = self._timeout_for(server_name)
        client = await self._with_timeout(self._client_for(server_name), server_name, "connect", timeout)
        return _to_plain(await self._with_timeout(_maybe_await(client.call_tool(tool_name, arguments, raise_on_error=False)), server_name, f"call_tool:{tool_name}", timeout))

    async def list_resources(self, server_name: str | None = None) -> list[dict[str, Any]]:
        if not self._fastmcp_available:
            raise RuntimeError("FastMCP is not installed in this environment.")
        names = [server_name] if server_name else list(self.servers)
        resources: list[dict[str, Any]] = []
        for name in names:
            timeout = self._timeout_for(name or "")
            client = await self._with_timeout(self._client_for(name or ""), name or "", "connect", timeout)
            for resource in await self._with_timeout(_safe_list(client, "list_resources"), name or "", "list_resources", timeout):
                item = _to_plain(resource)
                if isinstance(item, dict):
                    item.setdefault("server", name)
                resources.append(item if isinstance(item, dict) else {"server": name, "resource": item})
        return resources

    async def read_resource(self, server_name: str, uri: str) -> dict[str, Any]:
        if not self._fastmcp_available:
            raise RuntimeError("FastMCP is not installed in this environment.")
        timeout = self._timeout_for(server_name)
        client = await self._with_timeout(self._client_for(server_name), server_name, "connect", timeout)
        return _to_plain(await self._with_timeout(_maybe_await(client.read_resource(uri)), server_name, "read_resource", timeout))

    async def list_prompts(self, server_name: str | None = None) -> list[dict[str, Any]]:
        if not self._fastmcp_available:
            raise RuntimeError("FastMCP is not installed in this environment.")
        names = [server_name] if server_name else list(self.servers)
        prompts: list[dict[str, Any]] = []
        for name in names:
            timeout = self._timeout_for(name or "")
            client = await self._with_timeout(self._client_for(name or ""), name or "", "connect", timeout)
            for prompt in await self._with_timeout(_safe_list(client, "list_prompts"), name or "", "list_prompts", timeout):
                item = _to_plain(prompt)
                if isinstance(item, dict):
                    item.setdefault("server", name)
                prompts.append(item if isinstance(item, dict) else {"server": name, "prompt": item})
        return prompts

    async def get_prompt(self, server_name: str, name: str, arguments: dict | None = None) -> dict[str, Any]:
        if not self._fastmcp_available:
            raise RuntimeError("FastMCP is not installed in this environment.")
        timeout = self._timeout_for(server_name)
        client = await self._with_timeout(self._client_for(server_name), server_name, "connect", timeout)
        return _to_plain(await self._with_timeout(_maybe_await(client.get_prompt(name, arguments or {})), server_name, "get_prompt", timeout))

    def server_summaries(self) -> list[tuple[str, str]]:
        result: list[tuple[str, str]] = []
        seen: set[str] = set()
        for cap in self.capabilities:
            if cap.kind != "tool":
                continue
            if cap.server in seen:
                continue
            seen.add(cap.server)
            server = self.servers.get(cap.server)
            if server and server.description:
                result.append((cap.server, server.description))
                continue
            srv_desc = self._server_descriptions.get(cap.server, "")
            if srv_desc:
                result.append((cap.server, srv_desc))
                continue
            tool_count = sum(1 for c in self.capabilities if c.kind == "tool" and c.server == cap.server)
            result.append((cap.server, f"{tool_count} tool(s) available"))
        return result

    async def close_all(self) -> None:
        first_error = None
        for name in list(self._clients):
            client = self._clients.pop(name)
            context = self._contexts.pop(name, None)
            try:
                if context is not None:
                    await context.__aexit__(None, None, None)
                elif close := getattr(client, "close", None):
                    await self._with_timeout(_maybe_await(close()), name, "close", self._timeout_for(name))
            except Exception as exc:
                first_error = first_error or exc
        if first_error is not None:
            raise first_error

    async def _with_timeout(self, awaitable: Any, server_name: str, operation: str, timeout: float) -> Any:
        try:
            return await asyncio.wait_for(awaitable, timeout=timeout)
        except asyncio.TimeoutError as exc:
            raise RuntimeError(f"MCP server {server_name!r} {operation} timed out after {timeout:g}s") from exc

    async def _client_for(self, server_name: str) -> Any:
        if server_name in self._clients:
            return self._clients[server_name]
        server = self.servers.get(server_name)
        if not server or not server.enabled:
            raise RuntimeError(f"MCP server {server_name!r} is not configured or disabled.")
        from fastmcp import Client

        try:
            config = _client_config(server, log_dir=self.log_dir)
            client = Client(config)
            enter = getattr(client, "__aenter__", None)
            if enter:
                owner = client
                client = await enter()
                if hasattr(owner, "__aexit__"):
                    self._contexts[server_name] = owner
        except Exception as exc:
            raise RuntimeError(f"MCP server {server_name!r} failed to connect: {exc}") from exc
        self._clients[server_name] = client
        return client


def _fastmcp_available() -> bool:
    try:
        import fastmcp
    except Exception:
        return False
    return True


def _client_config(server: McpServerConfig, *, log_dir: Path | None = None) -> Any:
    cfg = dict(server.config)
    transport = cfg.get("transport")
    if transport in {"http", "sse"} and cfg.get("url"):
        return cfg["url"]
    if transport == "stdio":
        from fastmcp.client.transports import StdioTransport

        args = cfg.get("args") or []
        env = cfg.get("env")
        cwd = cfg.get("cwd")
        keep_alive = cfg.get("keep_alive")
        return StdioTransport(
            command=str(cfg.get("command") or ""),
            args=[str(arg) for arg in args] if isinstance(args, list) else [],
            env=env if isinstance(env, dict) else None,
            cwd=str(cwd) if cwd else None,
            keep_alive=bool(keep_alive) if keep_alive is not None else None,
            log_file=_stdio_log_file(server.name, log_dir),
        )
    return cfg


def _stdio_log_file(server_name: str, log_dir: Path | None) -> Path | None:
    if log_dir is None:
        return None
    try:
        log_dir.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise RuntimeError(f"Failed to create MCP log directory {log_dir}: {exc}") from exc
    safe_name = "".join(ch if ch.isalnum() or ch in {"-", "_"} else "_" for ch in server_name).strip("_")
    return log_dir / f"{safe_name or 'server'}.log"


async def _safe_list(client: Any, method: str) -> list[Any]:
    fn = getattr(client, method, None)
    if not fn:
        return []
    result = await _maybe_await(fn())
    return list(result or [])


async def _maybe_await(value: Any) -> Any:
    if hasattr(value, "__await__"):
        return await value
    return value


def _obj_get(obj: Any, name: str, default: Any = None) -> Any:
    if isinstance(obj, dict):
        return obj.get(name, default)
    return getattr(obj, name, default)


def _hint_bool(tool: Any, annotations: Any, camel_name: str, snake_name: str) -> bool:
    return bool(
        _obj_get(tool, camel_name, False)
        or _obj_get(tool, snake_name, False)
        or _obj_get(annotations, camel_name, False)
        or _obj_get(annotations, snake_name, False)
    )


def _meta_str(meta: Any, name: str) -> str:
    value = _obj_get(meta, name, "")
    if not isinstance(value, str):
        return ""
    return " ".join(value.split())


def _extract_server_description(client: Any) -> str:
    try:
        init_result = getattr(client, "initialize_result", None)
        if init_result is None:
            return ""
        server_info = getattr(init_result, "serverInfo", None)
        if server_info is None:
            return ""
        description = _obj_get(server_info, "description", "") or ""
        if description:
            return str(description).strip()
        title = _obj_get(server_info, "title", "") or ""
        if title:
            return str(title).strip()
        return ""
    except Exception:
        return ""


def _to_plain(value: Any) -> Any:
    if hasattr(value, "model_dump"):
        return value.model_dump(mode="json")
    if hasattr(value, "__dict__") and not isinstance(value, type):
        return {k: _to_plain(v) for k, v in vars(value).items() if not k.startswith("_")}
    if isinstance(value, dict):
        return {str(k): _to_plain(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_to_plain(v) for v in value]
    return value
