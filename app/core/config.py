"""Application configuration loaded from environment / .env file."""

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    # --- App ---
    app_name: str = "AI Assistant"
    environment: str = "development"  # development | staging | production
    log_level: str = "INFO"
    cors_origins: list[str] = ["*"]  # tighten in production

    # --- LLM ---
    llm_model: str = "openai:gpt-4o-mini"  # init_chat_model format: "provider:model"
    llm_temperature: float = 0.2
    openai_api_key: str = ""

    # --- MCP server (Google Workspace tools) ---
    mcp_server_url: str = "http://localhost:8001/mcp"
    mcp_api_key: str = ""  # service-level auth to MCP server, if any
    mcp_user_scoped: bool = True  # inject per-user header so MCP resolves credentials
    mcp_tools_cache_ttl: int = 300  # seconds to cache loaded tool objects per user

    # --- Postgres (LangGraph checkpointer) ---
    database_url: str = "postgresql://postgres:postgres@localhost:5432/ai_assistant"
    db_pool_min_size: int = 1
    db_pool_max_size: int = 10

    # --- Agent guardrails ---
    agent_recursion_limit: int = 25  # max graph steps per turn (prevents tool loops)
    agent_timeout_seconds: int = 120  # hard timeout per request


@lru_cache
def get_settings() -> Settings:
    return Settings()
