# Roadmap

## M0 — Scaffolding (this commit)
- Project layout, FastAPI app, Slack Bolt mount, Claude orchestrator stub
- Async Metabase client, registry, SQL safety, audit log
- Discovery framework (ready to run once credentials supplied)
- Tests for safety + registry

## M1 — Discovery + KPI library
- Run `make discover` against production Metabase
- Persist KPI candidates, product mappings, disposition vocab
- Populate `analytics/kpi_library.py` from discovery output

## M2 — Conversational analytics
- Slack mention → orchestrator → Metabase / CH / PG → structured response
- Thread-aware memory store
- Markdown + chart responses

## M3 — Dashboard automation
- Create dashboard via tool call, register artifact, return link
- Hygiene job: archive expired temporary artifacts (no deletions)

## M4 — RCA engine
- Baseline comparison, segment breakdown, anomaly detection
- Driver decomposition for KPI drift

## M5 — Production hardening
- Postgres-backed memory + registry
- OpenTelemetry traces, Prometheus metrics
- Rate-limit + circuit-breaker tuning
- Secret rotation, audit export
