"""Tests for the AgentProfile registry and per-agent isolation."""

from __future__ import annotations

import pytest

from copilot.agent_profile import PROFILES, get_profile


def test_vasooli_profile_loads():
    p = get_profile("vasooli_bhai")
    assert p.slug == "vasooli_bhai"
    assert p.display_name == "Vasooli Bhai"
    assert "collections" in p.tagline.lower()
    assert "loan-collections" in p.domain_summary.lower()


def test_rocket_profile_loads():
    p = get_profile("rocket_singh")
    assert p.slug == "rocket_singh"
    assert p.display_name == "Rocket Singh"
    assert "sales" in p.tagline.lower()


def test_profile_resolves_dash_and_case():
    assert get_profile("Rocket-Singh").slug == "rocket_singh"
    assert get_profile("VASOOLI_BHAI").slug == "vasooli_bhai"


def test_unknown_profile_raises():
    with pytest.raises(ValueError, match="vasooli_bhai|rocket_singh"):
        get_profile("dr_chopper")  # explicitly out of scope


def test_profiles_have_distinct_prompts():
    v = get_profile("vasooli_bhai")
    r = get_profile("rocket_singh")
    assert v.system_prompt != r.system_prompt
    # Vasooli's prompt mentions lenders; Rocket's mentions sales orgs.
    assert "Mahindra Finance" in v.system_prompt
    assert "indiamart.com" in r.system_prompt


def test_vasooli_intro_does_not_advertise_other_agents():
    """Vasooli should not name other bots in its persona description.

    Cross-agent redirects are allowed at runtime, but the intro/persona
    must stay focused on collections only.
    """
    v = get_profile("vasooli_bhai")
    intro_section = v.system_prompt.split("DOMAIN")[0]
    # The intro lead must not advertise sister agents.
    assert "rocket-singh" not in intro_section
    assert "@rocket" not in intro_section.lower()
    assert "dr-chopper" not in intro_section
    assert "dr.chopper" not in intro_section.lower()
    assert "@dr-chopper" not in intro_section.lower()
    # And the intro must NOT have an "Out of Scope" section listing other agents
    # (used to live in OUT OF SCOPE block — should be removed).
    assert "OUT OF SCOPE" not in v.system_prompt


def test_profiles_have_correct_default_org_ids():
    v = get_profile("vasooli_bhai")
    r = get_profile("rocket_singh")
    # Vasooli sees lender domains
    assert "idfcfirstbank.com" in v.default_org_ids
    assert "mahindrafinance.com" in v.default_org_ids
    # Rocket sees sales-customer domains
    assert "idfcsales.com" in r.default_org_ids
    assert "indiamart.com" in r.default_org_ids
    assert "justdial.com" in r.default_org_ids
    # And the domains do NOT overlap
    assert not set(v.default_org_ids) & set(r.default_org_ids)


def test_registry_lists_both():
    keys = set(PROFILES.keys())
    assert keys == {"vasooli_bhai", "rocket_singh"}
