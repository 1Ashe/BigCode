"""Legacy path for ``bigcode.coding.tools.mcp``: its names, with submodules resolved through this package."""

from bigcode.coding.tools.mcp import *  # noqa: F401,F403

__all__ = [
    "DynamicMcpTool",
    "DynamicMcpToolInput",
    "build_mcp_tool_name",
    "register_mcp_tools_from_capabilities",
]
