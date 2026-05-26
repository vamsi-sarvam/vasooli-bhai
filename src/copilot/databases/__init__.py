"""SQL safety layer.

All data access flows through Metabase's native-query API; we don't talk to
ClickHouse or Postgres directly. The SQL guard here is still applied before
any SQL is sent to Metabase (so it lands at the right database read-only).
"""
