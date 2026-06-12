"""MCP tool provider.

Connects to the Google Workspace MCP server over Streamable HTTP via
`langchain-mcp-adapters` and converts MCP tools into LangChain tools.

Two modes (settings.mcp_user_scoped):
- True  → per-user client with an `X-User-Id` header so the MCP server can
          resolve that user's Google OAuth credentials (context injection).
- False → single shared client (service-level auth only).

Tool objects are cached with a TTL: `get_tools()` performs a network round-trip
(`tools/list`), so caching avoids paying that cost on every chat request while
still picking up new tools deployed to the MCP server within `ttl` seconds.
"""

import asyncio
import logging
import time
import copy

from langchain_core.tools import BaseTool, StructuredTool
from langchain_mcp_adapters.client import MultiServerMCPClient

from app.core.config import Settings

logger = logging.getLogger(__name__)

_SHARED_CACHE_KEY = "__shared__"

def _bind_user_id(tools: list[BaseTool], user_id: str) -> list[BaseTool]:
    """Pre-fill `user_id` on every MCP tool and hide it from the LLM.

    Security note: never let the LLM fill user_id itself — a prompt-injected
    email could make it read another user's data.
    """
    bound: list[BaseTool] = []
    for t in tools:
        schema = (
            t.args_schema
            if isinstance(t.args_schema, dict)
            else t.args_schema.model_json_schema()
        )
        if "user_id" not in schema.get("properties", {}):
            bound.append(t)  # tool doesn't take user_id — leave as is
            continue

        new_schema = copy.deepcopy(schema)
        new_schema["properties"].pop("user_id", None)
        if "user_id" in new_schema.get("required", []):
            new_schema["required"].remove("user_id")

        async def _call(_tool=t, **kwargs):
            return await _tool.ainvoke({**kwargs, "user_id": user_id})

        bound.append(
            StructuredTool(
                name=t.name,
                description=t.description,
                args_schema=new_schema,
                coroutine=_call,
            )
        )
    return bound


class MCPToolProvider:
    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._cache: dict[str, tuple[float, list[BaseTool]]] = {}
        self._locks: dict[str, asyncio.Lock] = {}
        self._global_lock = asyncio.Lock()

    def _build_client(self) -> MultiServerMCPClient:
        return MultiServerMCPClient(
            {
                "google": {
                    "transport": "streamable_http",
                    "url": self._settings.mcp_server_url,
                }
            }
        )

    async def _get_lock(self, key: str) -> asyncio.Lock:
        # Per-key lock so concurrent requests for the same user don't both hit tools/list
        async with self._global_lock:
            if key not in self._locks:
                self._locks[key] = asyncio.Lock()
            return self._locks[key]

    async def get_tools(self, user_id: str) -> list[BaseTool]:
        key = _SHARED_CACHE_KEY                              # ← tools/list is identical for all users now

        cached = self._cache.get(key)
        if cached and (time.monotonic() - cached[0]) < self._settings.mcp_tools_cache_ttl:
            return _bind_user_id(cached[1], user_id)         # ← bind per request (cheap)

        lock = await self._get_lock(key)
        async with lock:
            cached = self._cache.get(key)
            if cached and (time.monotonic() - cached[0]) < self._settings.mcp_tools_cache_ttl:
                return _bind_user_id(cached[1], user_id)

            client = self._build_client()                    # ← no args
            try:
                tools = await asyncio.wait_for(client.get_tools(), timeout=15)
            except Exception:
                logger.exception("Failed to load tools from MCP server", extra={"user_id": user_id})
                if cached:
                    logger.warning("Serving stale MCP tool cache", extra={"user_id": user_id})
                    return _bind_user_id(cached[1], user_id)
                raise MCPUnavailableError("Google Workspace tools are currently unavailable")

            self._cache[key] = (time.monotonic(), tools)
            logger.info("Loaded %d MCP tools: %s", len(tools), ", ".join(t.name for t in tools))
            return _bind_user_id(tools, user_id)

    async def healthcheck(self) -> bool:
        try:
            client = self._build_client()                    # ← no args
            await asyncio.wait_for(client.get_tools(), timeout=5)
            return True
        except Exception:
            return False


class MCPUnavailableError(RuntimeError):
    pass
