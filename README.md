# samvaad-analytics-copilot

Production-grade analytics copilot embedded in Slack. Tagged in a channel/thread, it parses analytics intent, queries Metabase / ClickHouse / Postgres, performs RCA, and creates dashboards — under strict safety and hygiene rules.

## Architecture (high level)

```
Slack ──► FastAPI ──► Slack Bolt handlers
                          │
                          ▼
                   Claude Orchestrator (tool loop)
                          │
        ┌─────────────────┼──────────────────┐
        ▼                 ▼                  ▼
  Metabase client     SQL safety        Memory + Registry
  + Discovery         (sqlparse,        + Audit log
  + Dashboards         DDL/DML deny)    (SQLite)
  + KPI extraction
```

**Data plane = Metabase only.** Metabase fans out to ClickHouse, Postgres,
and any other connected source internally. We never talk to those
databases directly — keeps credential sprawl and permission models in one
place.

All outbound query / write actions go through:

1. **SQL safety guard** — rejects DDL/DML by default.
2. **Audit log** — every executed query persisted with timing, status, source.
3. **Registry** — every created Metabase artifact is recorded; temporary artifacts are tagged for cleanup.

## Quick start

```bash
cp .env.example .env       # fill in credentials
make install
make run                   # FastAPI on :8080
make discover              # crawl Metabase for KPIs (requires METABASE_API_KEY)
```

## Layout

```
src/copilot/
  api/           FastAPI routes (health, slack events, admin)
  slack/         Slack Bolt app + handlers
  orchestration/ Claude tool-loop orchestrator + prompts
  metabase/      Async Metabase REST client, discovery, dashboards, registry
  databases/     SQL safety guard (Metabase is the only data path)
  analytics/     Query engine, response models, KPI library, RCA
  memory/        Conversation + learned-semantics store
  observability/ Audit logging, metrics, tracing
  utils/         Retry, rate limiting
```

See `docs/ARCHITECTURE.md` for module responsibilities and `docs/ROADMAP.md` for next milestones.

## Operating constraints

- Never autonomously delete Metabase dashboards or collections.
- Card/question deletion requires explicit double confirmation in the orchestrator.
- All generated temporary artifacts are registered and reaped by the hygiene job.
- All queries default to read-only; DDL/DML rejected by the safety layer.
