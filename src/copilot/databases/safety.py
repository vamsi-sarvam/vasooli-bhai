"""SQL safety guard.

A single chokepoint every tool that executes SQL must call. Uses
`sqlparse` to tokenize and rejects DDL/DML by default.

Design notes
------------
- We DO NOT try to parse arbitrary SQL semantically. We only need to know
  whether the statement category is read-only.
- Multi-statement payloads are rejected outright (a single read query is the
  only allowed shape).
- A `LIMIT` is injected for SELECTs that lack one, capped at
  `SafetySettings.max_rows`.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

import sqlparse
from sqlparse.sql import Statement
from sqlparse.tokens import DDL, DML, Keyword

from copilot.config import SafetySettings

_DML_WRITE = {"INSERT", "UPDATE", "DELETE", "MERGE", "UPSERT"}
_DDL_WRITE = {"CREATE", "DROP", "ALTER", "TRUNCATE", "RENAME", "GRANT", "REVOKE"}
_DANGEROUS_KEYWORDS = {"CALL", "EXEC", "EXECUTE", "REPLACE"}
_LIMIT_RE = re.compile(r"\bLIMIT\b", re.IGNORECASE)


class UnsafeSqlError(ValueError):
    """Raised when the SQL guard rejects a query."""


@dataclass(slots=True)
class SqlGuard:
    settings: SafetySettings

    def validate(self, sql: str) -> str:
        """Validate `sql`, return a (possibly LIMIT-injected) safe version.

        Raises `UnsafeSqlError` if the query is rejected.
        """
        if not sql or not sql.strip():
            raise UnsafeSqlError("empty SQL")

        statements = [s for s in sqlparse.parse(sql) if str(s).strip()]
        if len(statements) != 1:
            raise UnsafeSqlError("only a single SQL statement is permitted")

        stmt = statements[0]
        category = _classify(stmt)

        if category == "DDL" and not self.settings.allow_ddl:
            raise UnsafeSqlError("DDL is not allowed")
        if category == "DML_WRITE" and not self.settings.allow_dml:
            raise UnsafeSqlError("write DML is not allowed")
        if category == "DANGEROUS":
            raise UnsafeSqlError("disallowed statement (CALL/EXEC/REPLACE)")

        normalised = str(stmt).strip().rstrip(";")
        if category == "SELECT" and not _LIMIT_RE.search(normalised):
            normalised = f"{normalised}\nLIMIT {self.settings.max_rows}"

        return normalised


def _classify(stmt: Statement) -> str:
    """Classify a sqlparse Statement at a coarse level."""
    first = stmt.token_first(skip_cm=True, skip_ws=True)
    if first is None:
        return "UNKNOWN"

    token_value = first.value.upper()
    if first.ttype in (DDL,) or token_value in _DDL_WRITE:
        return "DDL"
    if first.ttype in (DML,):
        if token_value == "SELECT":
            return "SELECT"
        if token_value in _DML_WRITE:
            return "DML_WRITE"
    if token_value in _DML_WRITE:
        return "DML_WRITE"
    if token_value in _DANGEROUS_KEYWORDS:
        return "DANGEROUS"
    if token_value == "WITH":
        # CTE — scan for any write DDL/DML token anywhere in the statement.
        # SELECTs inside the CTE bodies are safely ignored (SELECT ∉ _DML_WRITE).
        for tok in stmt.flatten():
            value_upper = tok.value.upper()
            if tok.ttype in (DDL,) and value_upper in _DDL_WRITE:
                return "DDL"
            if tok.ttype in (DML,) and value_upper in _DML_WRITE:
                return "DML_WRITE"
            if tok.ttype is Keyword and value_upper in _DDL_WRITE:
                return "DDL"
        return "SELECT"
    if token_value == "SHOW" or token_value == "DESCRIBE" or token_value == "EXPLAIN":
        return "SELECT"
    return "UNKNOWN"
