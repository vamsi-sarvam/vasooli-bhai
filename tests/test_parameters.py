"""Tests for typed Metabase parameter builders."""

from __future__ import annotations

import pytest

from copilot.metabase.parameters import (
    ParamSpec,
    build_template_tags_and_parameters,
    spec_from_dict,
)


def test_date_range_pair_shape():
    tags, params = build_template_tags_and_parameters(
        [ParamSpec(name="window", display_name="Date window", kind="date/range")]
    )
    assert "window" in tags
    tag = tags["window"]
    assert tag["type"] == "date"
    assert tag["widget-type"] == "date/range"
    assert tag["name"] == "window"
    assert tag["display-name"] == "Date window"
    # Parameter side
    assert len(params) == 1
    p = params[0]
    assert p["type"] == "date/range"
    assert p["slug"] == "window"
    assert p["target"] == ["variable", ["template-tag", "window"]]
    assert p["id"] == tag["id"]


def test_date_single_with_default():
    tags, params = build_template_tags_and_parameters(
        [ParamSpec(name="d", display_name="D", kind="date/single", default="2026-01-01")]
    )
    assert tags["d"]["default"] == "2026-01-01"
    assert params[0]["default"] == "2026-01-01"


def test_text_exact_match():
    tags, params = build_template_tags_and_parameters(
        [ParamSpec(name="lender", display_name="Lender", kind="text/=")]
    )
    assert tags["lender"]["type"] == "text"
    assert params[0]["type"] == "string/="
    assert params[0]["target"] == ["variable", ["template-tag", "lender"]]


def test_text_contains():
    _, params = build_template_tags_and_parameters(
        [ParamSpec(name="city", display_name="City", kind="text/contains")]
    )
    assert params[0]["type"] == "string/contains"


def test_dropdown_static_carries_values():
    tags, params = build_template_tags_and_parameters(
        [
            ParamSpec(
                name="lender",
                display_name="Lender",
                kind="dropdown/static",
                values=["Axis Bank", "IDFC First Bank", "Mahindra Finance"],
                required=True,
            )
        ]
    )
    assert tags["lender"]["required"] is True
    p = params[0]
    assert p["values_source_type"] == "static-list"
    assert p["values_source_config"]["values"] == [
        "Axis Bank",
        "IDFC First Bank",
        "Mahindra Finance",
    ]
    assert p["type"] == "string/="


def test_dropdown_field_uses_dimension_target():
    tags, params = build_template_tags_and_parameters(
        [
            ParamSpec(
                name="campaign",
                display_name="Campaign",
                kind="dropdown/field",
                field_ref={"field_id": 42},
            )
        ]
    )
    tag = tags["campaign"]
    assert tag["type"] == "dimension"
    assert tag["dimension"] == ["field", 42, None]
    p = params[0]
    assert p["target"] == ["dimension", ["template-tag", "campaign"]]


def test_dropdown_field_without_field_ref_raises():
    with pytest.raises(ValueError, match="dropdown/field requires field_ref"):
        build_template_tags_and_parameters(
            [ParamSpec(name="x", display_name="X", kind="dropdown/field")]
        )


def test_slug_normalises_spaces_and_case():
    tags, params = build_template_tags_and_parameters(
        [ParamSpec(name="Loan-Product Name", display_name="Loan-Product Name", kind="text/=")]
    )
    # Slug becomes the dict key + slug on the parameter
    key = next(iter(tags))
    assert key == "loan_product_name"
    assert params[0]["slug"] == "loan_product_name"


def test_multiple_specs_have_distinct_ids():
    tags, params = build_template_tags_and_parameters(
        [
            ParamSpec(name="a", display_name="A", kind="date/single"),
            ParamSpec(name="b", display_name="B", kind="text/="),
            ParamSpec(name="c", display_name="C", kind="dropdown/static", values=["x"]),
        ]
    )
    ids = {p["id"] for p in params}
    assert len(ids) == 3
    tag_ids = {tags[k]["id"] for k in tags}
    assert ids == tag_ids


def test_spec_from_dict_accepts_orchestrator_payload():
    raw = {
        "name": "lender",
        "kind": "dropdown/static",
        "values": ["Axis", "IDFC"],
        "required": True,
    }
    spec = spec_from_dict(raw)
    assert spec.name == "lender"
    assert spec.display_name == "lender"  # falls back to name
    assert spec.kind == "dropdown/static"
    assert spec.values == ["Axis", "IDFC"]
    assert spec.required is True


def test_unknown_kind_raises():
    with pytest.raises(ValueError, match="unknown parameter kind"):
        build_template_tags_and_parameters(
            [ParamSpec(name="x", display_name="X", kind="weird/thing")]  # type: ignore[arg-type]
        )
