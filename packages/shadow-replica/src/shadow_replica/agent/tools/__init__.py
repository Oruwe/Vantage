"""Modular tool system for the manager agent.

This package provides a plugin-based tool architecture. Tools are organized
into modules by category and auto-register on import.

Usage:
    from shadow_replica.agent.tools import get_registry, invoke

    registry = get_registry()
    result = await invoke(ctx, "search_artifacts", {"query": "auth refactor"})

To add a custom tool:
    from shadow_replica.agent.tools import tool, ToolContext

    @tool("my_tool", "Does something", {"type": "object", "properties": {...}})
    async def my_tool(ctx: ToolContext, args: dict) -> dict:
        ...
"""

from __future__ import annotations

# Import all tool modules to trigger registration
from . import search, brief, initiatives, collisions, dangerous  # noqa: F401

from .base import (
    ToolContext,
    Tool,
    ToolRegistry,
    get_registry,
    register_tool,
    tool,
)

__all__ = [
    "ToolContext",
    "Tool",
    "ToolRegistry",
    "get_registry",
    "register_tool",
    "tool",
    "invoke",
]


# Convenience functions that use the global registry
def invoke(ctx: ToolContext, name: str, args: dict):
    """Dispatch a tool call using the global registry."""
    return get_registry().invoke(ctx, name, args)


def tool_names() -> list[str]:
    """Return all registered tool names."""
    return get_registry().names()


def requires_confirmation(name: str) -> bool:
    """Check if a tool requires manager confirmation."""
    return get_registry().requires_confirmation(name)


def anthropic_schemas() -> list[dict]:
    """Return tool schemas formatted for Anthropic's messages.create()."""
    return get_registry().anthropic_schemas()