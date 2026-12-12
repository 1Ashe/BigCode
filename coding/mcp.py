"""MCP capabilities and the connection manager that the coding layer expects."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol

from bigcode.coding.config import McpServerConfig


@dataclass
class McpCapability:
    kind: str
    server: str
    name: str
    description: str = ""
    schema: dict[str, Any] = field(default_factory=dict)
    read_only_hint: bool = False
    destructive_hint: bool = False
    open_world_hint: bool = False
    search_hint: str = ""
    always_load: bool = False


class McpManager(Protocol):
    """Connections to configured MCP servers; the session supplies the implementation."""

    enabled: bool
    servers: dict[str, McpServerConfig]
    capabilities: list[McpCapability]

    @property
    def fastmcp_available(self) -> bool: ...
    async def discover(self, server_name: str | None = None) -> list[McpCapability]: ...
    async def call_tool(self, server_name: str, tool_name: str, arguments: dict) -> dict[str, Any]: ...
    async def list_resources(self, server_name: str | None = None) -> list[dict[str, Any]]: ...
    async def read_resource(self, server_name: str, uri: str) -> dict[str, Any]: ...
    async def list_prompts(self, server_name: str | None = None) -> list[dict[str, Any]]: ...
    async def get_prompt(self, server_name: str, name: str, arguments: dict | None = None) -> dict[str, Any]: ...
    def server_summaries(self) -> list[tuple[str, str]]: ...
    async def close_all(self) -> None: ...
