"""Agent profiles — one process = one agent.

Two profiles are bundled:

  - `vasooli_bhai`  → collections analyst (lender + DPD + disposition focus)
  - `rocket_singh`  → sales analyst (org_id pipeline + win-rate focus)

Both share the same infrastructure (Metabase REST, ClickHouse via Metabase,
agent-evals via Metabase, Slack, scheduler). They differ in:

  - System prompt persona + priorities
  - Pre-seeded KPI / vocab library
  - Slack identity (each gets its own bot user; env supplies the token)
  - Default Metabase scope (read collections + write collection)
  - Default `org_id` allowlist hint surfaced to the LLM

The profile is picked at startup via the `AGENT` env var. Run two
deployments of the same image with different `.env` files.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable

from copilot.analytics.kpi_library import KPILibrary


@dataclass(frozen=True, slots=True)
class AgentProfile:
    slug: str                           # "vasooli_bhai" | "rocket_singh"
    display_name: str                   # "Vasooli Bhai" | "Rocket Singh"
    tagline: str
    domain_summary: str                 # short one-liner for logs / status
    system_prompt: str
    seed_fn: Callable[[KPILibrary], None]
    default_org_ids: list[str] = field(default_factory=list)


def get_profile(slug: str) -> AgentProfile:
    slug_norm = slug.strip().lower().replace("-", "_")
    if slug_norm in PROFILES:
        return PROFILES[slug_norm]
    raise ValueError(
        f"unknown AGENT={slug!r}; valid options: {sorted(PROFILES)}"
    )


# ── Profile bodies are constructed lazily to avoid circular imports ────


def _build_vasooli() -> AgentProfile:
    from copilot.analytics.seed import seed_collections
    from copilot.orchestration.prompts import VASOOLI_PROMPT

    return AgentProfile(
        slug="vasooli_bhai",
        display_name="Vasooli Bhai",
        tagline="Collections analyst — lenders, DPD, dispositions, retries",
        domain_summary="loan-collections (IDFC/Axis/Mahindra/Chola/Tata/HDFC Life/LIC)",
        system_prompt=VASOOLI_PROMPT,
        seed_fn=seed_collections,
        default_org_ids=[
            # Placeholder lender org_ids — replace with the actual SamvaadClickhouse
            # org_id values once confirmed. Pattern observed in similar setups uses
            # the lender domain (e.g. "idfcfirstbank.com") rather than the sales-team
            # subdomain. Leave as a hint — the LLM will canonicalise via memory_recall.
            "idfcfirstbank.com",
            "axisbank.com",
            "mahindrafinance.com",
            "cholamandalam.com",
            "tatacapital.com",
            "hdfclife.com",
            "licindia.in",
            "bharati-axa.com",
        ],
    )


def _build_rocket() -> AgentProfile:
    from copilot.analytics.seed import seed_sales
    from copilot.orchestration.prompts import ROCKET_PROMPT

    return AgentProfile(
        slug="rocket_singh",
        display_name="Rocket Singh",
        tagline="Sales analyst — pipeline, conversion, org-level GTM",
        domain_summary="Samvaad sales (idfcsales / indiamart / justdial and other B2B orgs)",
        system_prompt=ROCKET_PROMPT,
        seed_fn=seed_sales,
        default_org_ids=[
            "idfcsales.com",
            "indiamart.com",
            "justdial.com",
        ],
    )


# Lazy registry — `_make` is only called on first access.
class _ProfileRegistry:
    def __init__(self) -> None:
        self._builders: dict[str, Callable[[], AgentProfile]] = {
            "vasooli_bhai": _build_vasooli,
            "rocket_singh": _build_rocket,
        }
        self._cache: dict[str, AgentProfile] = {}

    def __contains__(self, key: str) -> bool:
        return key in self._builders

    def __getitem__(self, key: str) -> AgentProfile:
        if key not in self._cache:
            self._cache[key] = self._builders[key]()
        return self._cache[key]

    def __iter__(self):
        return iter(self._builders)

    def keys(self):
        return self._builders.keys()


PROFILES = _ProfileRegistry()
