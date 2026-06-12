"""Pydantic schemas for the chat API."""

import uuid

from pydantic import BaseModel, Field


class ChatRequest(BaseModel):
    message: str = Field(..., min_length=1, max_length=8000, description="User query")
    session_id: str = Field(default="default", description="Reuse to continue a thread")

class HealthResponse(BaseModel):
    status: str
    mcp_connected: bool
    checkpointer_ready: bool
