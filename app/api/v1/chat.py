"""Chat endpoint — POST /api/v1/chat (SSE streaming)."""

import logging

from fastapi import APIRouter, Depends, Request
from sse_starlette.sse import EventSourceResponse

from app.agent.service import AgentService
from app.core.auth import AuthUser, get_current_user
from app.schemas.chat import ChatRequest

logger = logging.getLogger(__name__)
router = APIRouter(tags=["chat"])


def get_agent_service(request: Request) -> AgentService:
    return request.app.state.agent_service


@router.post("/chat")
async def chat(
    payload: ChatRequest,
    user: AuthUser = Depends(get_current_user),
    service: AgentService = Depends(get_agent_service),
) -> EventSourceResponse:
    """Stream the assistant's reply as Server-Sent Events.

    Events: start | token | tool_call | tool_result | done | error
    """
    generator = service.stream_chat(
        user_id=user.user_id,
        message=payload.message,
        session_id=payload.session_id,
    )
    return EventSourceResponse(
        generator,
        ping=15,  # keep-alive ping so proxies/load balancers don't kill idle streams
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",  # disable nginx buffering for SSE
        },
    )
