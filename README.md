# AI Assistant — FastAPI + LangGraph + MCP (Google Workspace)

Conversational assistant that routes natural-language queries ("list my recent 5 emails",
"schedule a meet with kas@gmail.com") to your **Google Workspace MCP server** (Gmail /
Calendar / Drive) and streams human-like answers over **SSE**.

## Architecture

```
Client ──POST /api/v1/chat (SSE)──▶ FastAPI
                                      │
                                      ▼
                          LangGraph agent (create_agent, LangGraph v1)
                          ├── LLM (init_chat_model, configurable)
                          ├── MCP tools ── Streamable HTTP ──▶ Google Workspace MCP server
                          └── AsyncPostgresSaver ──▶ Postgres (multi-turn memory)
```

- **Memory**: `thread_id = "{user_id}:{conversation_id}"` (internal only, never exposed).
  Reusing the same `conversation_id` continues the thread — the agent remembers context.
- **MCP transport**: Streamable HTTP, stateless per call → safe with multiple uvicorn workers.
- **Per-user credentials**: with `MCP_USER_SCOPED=true`, every MCP request carries an
  `X-User-Id` header so your MCP server resolves that user's Google OAuth tokens.
- **Tool caching**: MCP `tools/list` result cached per user for `MCP_TOOLS_CACHE_TTL` seconds.

## Quick start

```bash
cp .env.example .env       # fill OPENAI_API_KEY, MCP_SERVER_URL
docker compose up --build
```

Or locally:

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
uvicorn app.main:app --reload
```

## API

### `POST /api/v1/chat` (SSE)

```bash
curl -N http://localhost:8000/api/v1/chat \
  -H "Content-Type: application/json" \
  -H "X-User-Id: user_123" \
  -d '{"message": "list down my recent 5 emails", "conversation_id": "conv_abc"}'
```

SSE events:

| event         | data                                        |
|---------------|---------------------------------------------|
| `start`       | `{"conversation_id": "..."}`                |
| `token`       | `{"content": "..."}` — assistant text delta |
| `tool_call`   | `{"name": "gmail_list_messages", "args": "..."}` |
| `tool_result` | `{"name": "...", "status": "success"}`      |
| `done`        | `{"conversation_id": "..."}`                |
| `error`       | `{"message": "..."}`                        |

### `GET /health` / `GET /health/live`
Readiness (checks Postgres pool + MCP reachability) and liveness probes.

## Production checklist

- [ ] **Replace auth stub** (`app/core/auth.py`) with real JWT validation. The `X-User-Id`
      header is a placeholder — shipping it as-is lets anyone impersonate any user.
- [ ] Tighten `CORS_ORIGINS`.
- [ ] Run `AsyncPostgresSaver.setup()` once via migration/job instead of at boot if your
      DB user shouldn't have DDL rights at runtime.
- [ ] Add rate limiting at the gateway (or `slowapi`) — LLM + tool calls are expensive.
- [ ] Ensure your reverse proxy doesn't buffer SSE (`X-Accel-Buffering: no` is already sent;
      for nginx also set `proxy_read_timeout` ≥ agent timeout).
- [ ] Set `AGENT_RECURSION_LIMIT` conservatively — it's the cap on LLM/tool loop steps and
      directly bounds worst-case cost per request.
- [ ] Add a retention job for the LangGraph `checkpoints*` tables — they grow with every
      turn of every conversation.

### Cost / performance notes
- Every turn = ≥1 LLM call + N tool calls; tool-heavy queries (e.g. "summarize my last 20
  emails") can fan out. `gpt-4o-mini` keeps cost low; bump `LLM_MODEL` only if quality demands.
- Postgres checkpointing adds a few ms per step; size `DB_POOL_MAX_SIZE` ≈ workers × expected
  concurrent chats.

### Deploy / rollback
- The service is stateless: roll back by redeploying the previous image — no data migration
  to reverse (checkpointer tables are forward-compatible and append-only in practice).
- Risk on upgrade: major LangGraph version bumps can change checkpoint serialization; test
  resuming an existing conversation in staging before rolling prod.
