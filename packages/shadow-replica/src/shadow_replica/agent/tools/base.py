"""Base tool registry for the manager agent.

Provides the Tool/ToolContext dataclasses and the central registry.
External tools can register via `register_tool()` or by implementing
the ToolProvider interface.
"""
from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from typing import Any, Awaitable, Callable, TYPE_CHECKING

from shadow_replica.metrics import (
    agent_tool_call_duration_seconds, agent_tool_calls_total,
)

if TYPE_CHECKING:
    from shadow_replica.config import ReplicaConfig
    from shadow_replica.connections.ws_hub import WSHub
    from shadow_replica.storage.received_store import ReceivedStore
    from shadow_replica.agent.subscriber_agent import SubscriberAgent

logger = logging.getLogger(__name__)


@dataclass
class ToolContext:
    """Runtime dependencies injected into every tool handler."""
    store: "ReceivedStore"
    hub: "WSHub"
    cfg: "ReplicaConfig"
    agent: "SubscriberAgent"


@dataclass
class Tool:
    """Definition of a single tool."""
    name: str
    description: str
    input_schema: dict
    handler: Callable[[ToolContext, dict], Awaitable[Any]]
    requires_confirmation: bool = False


class ToolRegistry:
    """Central registry for all agent tools.

    Tools can be registered programmatically or via the @tool decorator.
    """

    def __init__(self) -> None:
        self._tools: dict[str, Tool] = {}

    def register(self, tool: Tool) -> None:
        """Register a tool. Raises if name already exists."""
        if tool.name in self._tools:
            raise ValueError(f"Tool {tool.name!r} already registered")
        self._tools[tool.name] = tool

    def unregister(self, name: str) -> bool:
        """Remove a tool by name. Returns True if removed."""
        if name in self._tools:
            del self._tools[name]
            return True
        return False

    def get(self, name: str) -> Tool | None:
        """Get a tool by name."""
        return self._tools.get(name)

    def all(self) -> list[Tool]:
        """Return all registered tools in registration order."""
        return list(self._tools.values())

    def names(self) -> list[str]:
        """Return all tool names."""
        return list(self._tools.keys())

    def requires_confirmation(self, name: str) -> bool:
        """Check if a tool requires manager confirmation."""
        t = self._tools.get(name)
        return bool(t.requires_confirmation) if t else False

    def anthropic_schemas(self) -> list[dict]:
        """Return tool schemas formatted for Anthropic's messages.create()."""
        return [
            {
                "name": t.name,
                "description": t.description,
                "input_schema": t.input_schema,
            }
            for t in self._tools.values()
        ]

    async def invoke(self, ctx: ToolContext, name: str, args: dict) -> Any:
        """Dispatch a tool call with metrics and error handling."""
        t = self._tools.get(name)
        if not t:
            agent_tool_calls_total.labels(tool_name=name, outcome="unknown").inc()
            return {"error": f"unknown tool: {name}"}

        t0 = time.monotonic()
        try:
            result = await t.handler(ctx, args or {})
            agent_tool_calls_total.labels(tool_name=name, outcome="ok").inc()
            agent_tool_call_duration_seconds.labels(
                tool_name=name, outcome="ok",
            ).observe(time.monotonic() - t0)
            return result
        except Exception as exc:
            agent_tool_calls_total.labels(tool_name=name, outcome="error").inc()
            agent_tool_call_duration_seconds.labels(
                tool_name=name, outcome="error",
            ).observe(time.monotonic() - t0)
            logger.warning("Tool %s failed: %s", name, exc)
            return {"error": f"tool {name} failed: {exc}"}


# Global registry instance
_registry = ToolRegistry()


def get_registry() -> ToolRegistry:
    """Get the global tool registry."""
    return _registry


def register_tool(tool: Tool) -> None:
    """Convenience function to register a tool in the global registry."""
    _registry.register(tool)


def tool(
    name: str,
    description: str,
    input_schema: dict,
    requires_confirmation: bool = False,
):
    """Decorator to register a tool handler function.

    Usage:
        @tool("my_tool", "Does something", {...})
        async def my_tool(ctx: ToolContext, args: dict) -> dict:
            ...
    """
    def decorator(fn: Callable[[ToolContext, dict], Awaitable[Any]]) -> Callable[[ToolContext, dict], Awaitable[Any]]:
        _registry.register(Tool(
            name=name,
            description=description,
            input_schema=input_schema,
            handler=fn,
            requires_confirmation=requires_confirmation,
        ))
        return fn
    return decorator