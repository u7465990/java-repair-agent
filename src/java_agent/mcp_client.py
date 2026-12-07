"""Load tools from external MCP servers and expose them to the agent."""

from __future__ import annotations

import asyncio
import os
import warnings
from pathlib import Path

import yaml
from langchain_core.tools import BaseTool, StructuredTool


def _expand(value):
    if isinstance(value, str):
        return os.path.expandvars(value)
    if isinstance(value, list):
        return [_expand(item) for item in value]
    if isinstance(value, dict):
        return {key: _expand(item) for key, item in value.items()}
    return value


def load_config(path: str | Path | None = None) -> tuple[dict, set[str]]:
    """Return (server config for the adapter, tool include list)."""
    target = Path(path) if path else Path(os.getenv("JAVA_AGENT_MCP_CONFIG", "config/mcp.yaml"))
    if not target.exists():
        return {}, set()

    data = yaml.safe_load(target.read_text(encoding="utf-8")) or {}
    servers: dict = {}
    include: set[str] = set()

    for name, raw in (data.get("servers") or {}).items():
        entry = {key: value for key, value in raw.items() if key != "tools"}
        servers[name] = _expand(entry)
        tool_options = raw.get("tools") or {}
        for tool_name in tool_options.get("include") or []:
            include.add(str(tool_name))

    return servers, include


def _wrap(tool) -> BaseTool:
    def invoke(**kwargs):
        return asyncio.run(tool.ainvoke(kwargs))

    return StructuredTool.from_function(
        func=invoke,
        name=f"mcp__{tool.name}",
        description=tool.description or "",
        args_schema=getattr(tool, "args_schema", None),
    )


def load_mcp_tools(path: str | Path | None = None, strict: bool = False) -> list[BaseTool]:
    """Fetch tools from configured servers. Returns [] when unconfigured."""
    servers, include = load_config(path)
    if not servers:
        return []

    try:
        from langchain_mcp_adapters.client import MultiServerMCPClient

        client = MultiServerMCPClient(servers)

        async def gather():
            return await client.get_tools()

        raw_tools = asyncio.run(gather())
    except Exception as exc:  # noqa: BLE001 - report and continue unless strict
        if strict:
            raise RuntimeError(f"failed to load MCP tools: {exc}") from exc
        warnings.warn(f"MCP tools unavailable: {exc}", RuntimeWarning, stacklevel=2)
        return []

    tools: list[BaseTool] = []
    for tool in raw_tools:
        if include and tool.name not in include:
            continue
        tools.append(_wrap(tool))
    return tools
