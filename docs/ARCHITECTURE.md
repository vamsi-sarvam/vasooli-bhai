# Architecture

## Data plane: Metabase only

**All data access flows through Metabase's REST API.** Metabase itself
fans out to ClickHouse (`samvaadclickhousereadreplica`), Postgres
(`agent-evals`), and any other databases attached to it — we never bypass
it. Concretely:

- Saved card execution → `POST /api/card/:id/query`
- Ad-hoc native SQL → `POST /api/dataset` (with `database` set to the
  Metabase numeric ID for the target connection)

This means: no separate connection pools, no credential sprawl, no
divergent permission models. Whatever Metabase's user can see, we can
see.

## Layers

### 1. Edge — `api/`
- FastAPI app exposes:
  - `GET /health` — liveness
  - `POST /slack/events` — Slack Bolt webhook (mounted via `SlackRequestHandler`)
  - `POST /admin/discovery/run` — kicks off Metabase discovery crawl
  - `GET /admin/registry/orphans` — lists generated artifacts pending cleanup
- Lifespan hooks initialise / dispose the Metabase client, Anthropic
  client, registry, and audit log.

### 2. Slack — `slack/`
- `slack_bolt.async_app.AsyncApp` with `app_mention` + thread message handlers.
- Each inbound message becomes a `SlackTurn` DTO and is handed to the orchestrator.
- Responses are threaded replies; charts/files use Slack file uploads.

### 3. Orchestration — `orchestration/`
- `claude_client.py`: thin async wrapper around the Anthropic SDK with prompt caching.
- `tool_registry.py`: registers tools by name, exposes `to_anthropic_schemas()`.
- `orchestrator.py`: multi-turn tool loop. Bounded by `ANTHROPIC_TOOL_LOOP_MAX_ITERS`.
- `prompts.py`: the system prompt — encodes analytics persona, safety rules, hygiene rules.

Registered tools (initial set):
- `metabase_search`, `metabase_get_card`, `metabase_run_card`
- `metabase_run_sql` (gated by SQL safety)
- `memory_recall`, `memory_save_kpi`
- `registry_list`
- (Later) `metabase_create_dashboard`, `metabase_create_card` — gated + registered.
- (Later) `rca_compare_baseline`, `rca_segment_breakdown` — analytics primitives.

### 4. Metabase — `metabase/`
- `client.py`: async `httpx.AsyncClient` with retry + rate limit + audit hooks.
- `models.py`: pydantic models for Collection, Dashboard, Card, DatasetQuery.
- `discovery.py`: crawls collections → dashboards → cards; emits `KPICandidate` records.
- `dashboards.py`: safe create/update — never deletes, always tags artifacts with origin metadata.
- `registry.py`: SQLite-backed registry of generated artifacts.

### 5. SQL safety — `databases/safety.py`
- Single chokepoint. Every native-SQL tool calls `SqlGuard.validate(sql)` before
  the string reaches Metabase.
- Rejects DDL/DML (override via env), rejects multi-statements, injects `LIMIT`.

### 6. Analytics — `analytics/`
- `query_engine.py`: backend-agnostic executor (only Metabase backend today).
- `response_models.py`: structured pydantic shapes returned to the orchestrator.
- `kpi_library.py`: registry of KPIs, aliases, product mappings — populated by discovery + user feedback.
- `rca.py`: baseline comparison, segment breakdown, anomaly flagging primitives.

### 7. Memory — `memory/`
- `store.Store` interface; `InMemoryStore` for dev, Postgres-backed implementation as a follow-up.
- Stores: conversation context per thread, learned KPI aliases, product taxonomy.

### 8. Observability — `observability/`
- `audit.py`: every Metabase mutation logged with: source, action, target, duration_ms, status.
- `metrics.py` / `tracing.py`: Prometheus + OpenTelemetry stubs (later).

### 9. Utilities — `utils/`
- `retry.py`: tenacity policies for HTTP calls.
- `rate_limit.py`: async token-bucket.

## Safety model

| Action                                  | Default | Override                         |
|-----------------------------------------|---------|----------------------------------|
| Read query (SELECT)                     | allow   | —                                |
| DDL (CREATE/DROP/ALTER/TRUNCATE)        | deny    | `SAFETY_ALLOW_DDL=true`          |
| DML (INSERT/UPDATE/DELETE)              | deny    | `SAFETY_ALLOW_DML=true`          |
| Metabase dashboard delete               | deny    | tool not registered              |
| Metabase card delete                    | deny    | requires 2-step confirmation     |
| Result set                              | ≤ 10k   | `SAFETY_MAX_ROWS`                |

Permission isolation is delegated to Metabase: the bot's API key sees only
what its Metabase group sees.

## Hygiene

Every Metabase artifact the bot creates is written to the registry with:
- `kind` (dashboard / card)
- `origin` (slack thread ts, user, channel)
- `purpose` (temporary / persistent)
- `created_at`, `expires_at`
- `status` (active / orphaned / archived)

A scheduled hygiene job (later) reads the registry and, for `temporary` artifacts past `expires_at`, **archives** them via Metabase API and updates status. **No autonomous hard deletion.**
