"""Typed Metabase parameter builders.

When the bot creates a native-SQL card with filters, Metabase needs TWO
synchronised pieces:
  1. A `template-tags` block inside `dataset_query.native` — declares the
     variable referenced by `{{var_name}}` in the SQL, its type, defaults,
     and whether it's a dimension or a raw value.
  2. A top-level `parameters` array on the card — declares the UI element
     (date picker, text input, dropdown) and binds it to the template-tag.

These two shapes overlap and trip up most integrations. This module owns
the wire format so the rest of the codebase only deals with high-level
parameter specs.

Public surface:
  - `ParamSpec` — discriminated dataclass: date / text / dropdown
  - `build_template_tags_and_parameters(specs)` → returns the two dicts
    ready to drop into a `dataset_query` and `parameters` field.

Supported types (cover ~95% of bot-built cards):
  - `date/single`        → calendar picker
  - `date/range`         → start + end calendar pickers
  - `date/relative`      → "last 7 days" / "this month" etc. (free text)
  - `text/=`             → text input (exact match)
  - `text/contains`      → text input (substring)
  - `dropdown/static`    → fixed list of choices (e.g. ["Predue","Postdue"])
  - `dropdown/field`     → pulled from a Metabase field's distinct values
"""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass, field
from typing import Any, Literal


# ── Specs ─────────────────────────────────────────────────────────────


@dataclass(slots=True)
class ParamSpec:
    """High-level parameter spec used by orchestrator tools."""

    name: str  # SQL variable name (used inside {{name}})
    display_name: str
    kind: Literal[
        "date/single",
        "date/range",
        "date/relative",
        "text/=",
        "text/contains",
        "dropdown/static",
        "dropdown/field",
    ]
    required: bool = False
    default: Any | None = None
    # dropdown/static: list of allowed values
    values: list[str] | None = None
    # dropdown/field: Metabase field reference like {"field_id": 12345}
    field_ref: dict[str, Any] | None = None


# ── Builder ───────────────────────────────────────────────────────────


_SLUG_RE = re.compile(r"[^a-z0-9_]+")


def _slug(name: str) -> str:
    return _SLUG_RE.sub("_", name.lower()).strip("_")


def build_template_tags_and_parameters(
    specs: list[ParamSpec],
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Return `(template_tags, parameters)` for a native-SQL card."""
    template_tags: dict[str, Any] = {}
    parameters: list[dict[str, Any]] = []

    for spec in specs:
        slug = _slug(spec.name)
        tag_id = uuid.uuid4().hex[:8]
        tag, param = _build_one(spec, slug=slug, tag_id=tag_id)
        template_tags[slug] = tag
        parameters.append(param)

    return template_tags, parameters


def _build_one(
    spec: ParamSpec, *, slug: str, tag_id: str
) -> tuple[dict[str, Any], dict[str, Any]]:
    if spec.kind.startswith("date/"):
        return _build_date(spec, slug, tag_id)
    if spec.kind.startswith("text/"):
        return _build_text(spec, slug, tag_id)
    if spec.kind == "dropdown/static":
        return _build_dropdown_static(spec, slug, tag_id)
    if spec.kind == "dropdown/field":
        return _build_dropdown_field(spec, slug, tag_id)
    raise ValueError(f"unknown parameter kind: {spec.kind!r}")


# ── per-kind builders ─────────────────────────────────────────────────


def _date_template_subtype(kind: str) -> str:
    return {
        "date/single": "date",
        "date/range": "date",
        "date/relative": "date",
    }[kind]


def _build_date(spec: ParamSpec, slug: str, tag_id: str) -> tuple[dict, dict]:
    """Date variables — note `widget-type` on the template tag must match
    the parameter type, else Metabase shows an unbound input."""
    widget_type = spec.kind  # "date/single" | "date/range" | "date/relative"
    tag = {
        "id": tag_id,
        "name": slug,
        "display-name": spec.display_name,
        "type": "date",
        "widget-type": widget_type,
        "required": spec.required,
    }
    if spec.default is not None:
        tag["default"] = spec.default

    param = {
        "id": tag_id,
        "type": widget_type,
        "name": spec.display_name,
        "slug": slug,
        "target": ["variable", ["template-tag", slug]],
    }
    if spec.default is not None:
        param["default"] = spec.default
    return tag, param


def _build_text(spec: ParamSpec, slug: str, tag_id: str) -> tuple[dict, dict]:
    """Plain text input."""
    widget_type = spec.kind  # "text/=" | "text/contains"
    tag = {
        "id": tag_id,
        "name": slug,
        "display-name": spec.display_name,
        "type": "text",
        "widget-type": widget_type,
        "required": spec.required,
    }
    if spec.default is not None:
        tag["default"] = spec.default

    param = {
        "id": tag_id,
        "type": "string/=" if spec.kind == "text/=" else "string/contains",
        "name": spec.display_name,
        "slug": slug,
        "target": ["variable", ["template-tag", slug]],
    }
    if spec.default is not None:
        param["default"] = spec.default
    return tag, param


def _build_dropdown_static(spec: ParamSpec, slug: str, tag_id: str) -> tuple[dict, dict]:
    """Dropdown with a fixed value list (static-list)."""
    values = list(spec.values or [])
    tag = {
        "id": tag_id,
        "name": slug,
        "display-name": spec.display_name,
        "type": "text",
        "widget-type": "string/=",
        "required": spec.required,
    }
    if spec.default is not None:
        tag["default"] = spec.default
    param = {
        "id": tag_id,
        "type": "string/=",
        "name": spec.display_name,
        "slug": slug,
        "target": ["variable", ["template-tag", slug]],
        "values_source_type": "static-list",
        "values_source_config": {"values": values},
        "values_query_type": "list",
    }
    if spec.default is not None:
        param["default"] = spec.default
    return tag, param


def _build_dropdown_field(spec: ParamSpec, slug: str, tag_id: str) -> tuple[dict, dict]:
    """Dropdown sourced from a Metabase field's distinct values."""
    if not spec.field_ref or "field_id" not in spec.field_ref:
        raise ValueError("dropdown/field requires field_ref={'field_id': N}")
    field_id = spec.field_ref["field_id"]
    tag = {
        "id": tag_id,
        "name": slug,
        "display-name": spec.display_name,
        "type": "dimension",
        "dimension": ["field", field_id, None],
        "widget-type": "string/=",
        "required": spec.required,
    }
    if spec.default is not None:
        tag["default"] = spec.default
    param = {
        "id": tag_id,
        "type": "string/=",
        "name": spec.display_name,
        "slug": slug,
        "target": ["dimension", ["template-tag", slug]],
        "values_source_type": None,  # let Metabase auto-list from the field
    }
    if spec.default is not None:
        param["default"] = spec.default
    return tag, param


# ── Convenience: parse a flat dict (orchestrator-friendly) into a ParamSpec ──


def spec_from_dict(raw: dict[str, Any]) -> ParamSpec:
    """Construct a ParamSpec from an LLM-tool dict argument.

    Accepts the same fields as ParamSpec; tolerates `values` being None /
    absent for non-dropdown kinds.
    """
    return ParamSpec(
        name=raw["name"],
        display_name=raw.get("display_name") or raw["name"],
        kind=raw["kind"],
        required=bool(raw.get("required", False)),
        default=raw.get("default"),
        values=raw.get("values"),
        field_ref=raw.get("field_ref"),
    )
