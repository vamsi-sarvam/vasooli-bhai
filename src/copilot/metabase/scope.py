"""Scope guard for the Metabase write surface.

Two chokepoints:

  - `assert_writeable_collection(collection_id)` — gates every card / dashboard
    create or update, including alerts/subscriptions parked into a collection.
    If the caller passes `None`, the configured default collection is used; if
    that is also unset or not in the allowlist, the operation is refused.

  - `assert_queryable_database(database_id)` — gates ad-hoc native SQL.
    Empty allowlist means "any database the Metabase API key can see".

The allowlists come from env (`METABASE_SCOPE_WRITE_COLLECTIONS`,
`METABASE_SCOPE_DATABASE_IDS`). The orchestrator's tools call into here
*before* the Metabase client.

This is independent of (and additive to) Metabase's own ACLs — a true defence
in depth: the bot's API key may have broader rights, but the application
code refuses to use them outside the configured scope.
"""

from __future__ import annotations

from dataclasses import dataclass

from copilot.config import MetabaseSettings


class OutOfScopeError(PermissionError):
    """Raised when a Metabase action targets a non-allowlisted artifact."""


@dataclass(slots=True)
class ScopeGuard:
    settings: MetabaseSettings

    # ── writes ────────────────────────────────────────────────────────

    def resolve_write_collection(self, collection_id: int | None) -> int:
        """Resolve & validate a target collection for a write operation.

        If `collection_id` is None, fall back to the configured default.
        Either way the result must be in the allowlist (if one is set).
        """
        allow = self.settings.scope_write_collection_ids()
        target = collection_id or self.settings.default_collection_id
        if target is None:
            raise OutOfScopeError(
                "no target Metabase collection — set METABASE_DEFAULT_COLLECTION_ID "
                "or pass `collection_id` explicitly"
            )
        if allow and target not in allow:
            raise OutOfScopeError(
                f"collection {target} is not in METABASE_SCOPE_WRITE_COLLECTIONS "
                f"({sorted(allow)})"
            )
        return target

    def assert_writeable_collection(self, collection_id: int | None) -> None:
        # Same logic, no return — useful when caller doesn't need the resolved id.
        self.resolve_write_collection(collection_id)

    # ── reads (database scope) ────────────────────────────────────────

    def assert_queryable_database(self, database_id: int) -> None:
        allow = self.settings.scope_database_id_set()
        if allow and database_id not in allow:
            raise OutOfScopeError(
                f"database {database_id} is not in METABASE_SCOPE_DATABASE_IDS "
                f"({sorted(allow)})"
            )
