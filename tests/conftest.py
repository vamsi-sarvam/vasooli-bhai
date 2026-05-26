"""Shared test fixtures."""

from __future__ import annotations

import pytest

from copilot.config import SafetySettings


@pytest.fixture()
def safety_default() -> SafetySettings:
    return SafetySettings(SAFETY_ALLOW_DDL=False, SAFETY_ALLOW_DML=False, SAFETY_MAX_ROWS=1000)
