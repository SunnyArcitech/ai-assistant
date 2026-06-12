"""Agent service.

Builds a LangGraph agent (LangGraph v1 / `langchain.agents.create_agent`) wired to:
- MCP tools (Google Workspace) resolved per user
- AsyncPostgresSaver for multi-turn memory (thread_id = "user_id:session_id")

and exposes an async generator of SSE events for token-by-token streaming.

SSE event protocol (event → JSON data):
- start       {"session_id": "..."}
- token       {"content": "..."}                       # assistant text delta
- tool_call   {"name": "...", "args": {...}}           # agent invoking an MCP tool
- tool_result {"name": "...", "status": "success|error"}
- done        {"session_id": "..."}
- error       {"message": "..."}
"""

import asyncio
import json
import logging
import time
from collections.abc import AsyncIterator
from typing import Any

from langchain.agents import create_agent
from langchain.chat_models import init_chat_model
from langchain_core.messages import AIMessage, AIMessageChunk, ToolMessage

from app.agent.checkpointer import CheckpointerManager
from app.agent.mcp_client import MCPToolProvider, MCPUnavailableError
from app.agent.prompts import build_system_prompt
from app.core.config import Settings

logger = logging.getLogger(__name__)

# Cap on tool-call args echoed to the client (avoid leaking large payloads)
_MAX_ARGS_PREVIEW = 500


def _sse(event: str, data: dict[str, Any]) -> dict[str, str]:
    """Shape accepted by sse-starlette's EventSourceResponse."""
    return {"event": event, "data": json.dumps(data, ensure_ascii=False, default=str)}


class AgentService:
    def __init__(
        self,
        settings: Settings,
        mcp_provider: MCPToolProvider,
        checkpointer_manager: CheckpointerManager,
    ) -> None:
        self._settings = settings
        self._mcp = mcp_provider
        self._ckpt = checkpointer_manager
        self._model = init_chat_model(
            settings.llm_model,
            temperature=settings.llm_temperature,
        )

    async def _build_agent(self, user_id: str):
        tools = await self._mcp.get_tools(user_id)
        return create_agent(
            model=self._model,
            tools=tools,
            system_prompt=build_system_prompt(),
            checkpointer=self._ckpt.checkpointer,
        )

    async def stream_chat(
        self,
        *,
        user_id: str,
        session_id: str,
        message: str,
    ) -> AsyncIterator[dict[str, str]]:
        """Yield SSE events for one chat turn."""
        thread_id = f"{user_id}:{session_id}"  # internal only — never expose
        config = {
            "configurable": {"thread_id": thread_id},
            "recursion_limit": self._settings.agent_recursion_limit,
        }
        started = time.monotonic()
        yield _sse("start", {"session_id": session_id})

        try:
            agent = await self._build_agent(user_id)

            stream = agent.astream(
                {"messages": [{"role": "user", "content": message}]},
                config=config,
                stream_mode=["messages", "updates"],
            )

            async def _run() -> AsyncIterator[dict[str, str]]:
                async for mode, chunk in stream:
                    if mode == "messages":
                        msg, metadata = chunk
                        # Stream only the assistant's text deltas (skip tool output chunks)
                        if (
                            isinstance(msg, AIMessageChunk)
                            and msg.content
                            and metadata.get("langgraph_node") != "tools"
                        ):
                            text = str(msg.text)  # .text is a property in langchain-core v1
                            if text:
                                yield _sse("token", {"content": text})

                    elif mode == "updates":
                        for node_update in chunk.values():
                            if not isinstance(node_update, dict):
                                continue
                            for m in node_update.get("messages", []):
                                if isinstance(m, AIMessage) and m.tool_calls:
                                    for tc in m.tool_calls:
                                        args_preview = json.dumps(tc.get("args", {}), default=str)
                                        yield _sse(
                                            "tool_call",
                                            {
                                                "name": tc.get("name", "unknown"),
                                                "args": args_preview[:_MAX_ARGS_PREVIEW],
                                            },
                                        )
                                        logger.info(
                                            "Tool call",
                                            extra={"user_id": user_id, "tool": tc.get("name")},
                                        )
                                elif isinstance(m, ToolMessage):
                                    yield _sse(
                                        "tool_result",
                                        {
                                            "name": m.name or "unknown",
                                            "status": "error" if m.status == "error" else "success",
                                        },
                                    )

            # Enforce a hard per-request timeout without losing streaming
            async with asyncio.timeout(self._settings.agent_timeout_seconds):
                async for event in _run():
                    yield event

            duration_ms = int((time.monotonic() - started) * 1000)
            logger.info(
                "Chat turn complete",
                extra={"user_id": user_id, "session_id": session_id, "duration_ms": duration_ms},
            )
            yield _sse("done", {"session_id": session_id})

        except MCPUnavailableError as exc:
            yield _sse("error", {"message": str(exc)})
        except TimeoutError:
            logger.warning("Chat turn timed out", extra={"user_id": user_id, "session_id": session_id})
            yield _sse("error", {"message": "The request took too long. Please try again."})
        except asyncio.CancelledError:
            # Client disconnected mid-stream — re-raise so cleanup runs
            logger.info("Client disconnected", extra={"user_id": user_id, "session_id": session_id})
            raise
        except Exception:
            logger.exception(
                "Unhandled error in chat stream",
                extra={"user_id": user_id, "session_id": session_id},
            )
            yield _sse("error", {"message": "Something went wrong. Please try again."})
