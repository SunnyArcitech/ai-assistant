"""FastAPI application entrypoint.

Lifespan owns all long-lived resources:
- Postgres connection pool + LangGraph AsyncPostgresSaver
- MCP tool provider (Streamable HTTP client to the Google Workspace MCP server)
- AgentService (shared, stateless across requests)
"""

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.agent.checkpointer import CheckpointerManager
from app.agent.mcp_client import MCPToolProvider
from app.agent.service import AgentService
from app.api.v1.router import api_router
from app.core.config import get_settings
from app.core.logging import setup_logging
from app.schemas.chat import HealthResponse

logger = logging.getLogger(__name__)
settings = get_settings()
setup_logging(settings.log_level, settings.environment)


@asynccontextmanager
async def lifespan(app: FastAPI):
    ckpt = CheckpointerManager(settings)
    await ckpt.start()

    mcp = MCPToolProvider(settings)
    app.state.checkpointer_manager = ckpt
    app.state.mcp_provider = mcp
    app.state.agent_service = AgentService(settings, mcp, ckpt)

    logger.info("%s started (env=%s, model=%s)", settings.app_name, settings.environment, settings.llm_model)
    try:
        yield
    finally:
        await ckpt.stop()
        logger.info("Shutdown complete")


app = FastAPI(
    title=settings.app_name,
    version="1.0.0",
    lifespan=lifespan,
    docs_url="/docs" if settings.environment != "production" else None,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(api_router)


@app.get("/health", response_model=HealthResponse, tags=["ops"])
async def health() -> HealthResponse:
    """Readiness probe: verifies checkpointer pool and MCP server reachability."""
    mcp_ok = await app.state.mcp_provider.healthcheck()
    ckpt_ok = app.state.checkpointer_manager.ready
    return HealthResponse(
        status="ok" if (mcp_ok and ckpt_ok) else "degraded",
        mcp_connected=mcp_ok,
        checkpointer_ready=ckpt_ok,
    )


@app.get("/health/live", tags=["ops"])
async def liveness() -> dict[str, str]:
    """Liveness probe (no external dependencies)."""
    return {"status": "ok"}
