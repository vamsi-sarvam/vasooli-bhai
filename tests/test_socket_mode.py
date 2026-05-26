"""Tests for the Socket-Mode-vs-HTTP-mode branching."""

from __future__ import annotations

from copilot.config import SlackSettings


def test_socket_mode_off_with_bot_and_signing_secret_is_enabled():
    s = SlackSettings(
        SLACK_BOT_TOKEN="xoxb-abc",
        SLACK_SIGNING_SECRET="sig",
        SLACK_APP_TOKEN="",
        SLACK_SOCKET_MODE=False,
    )
    assert s.enabled is True
    assert s.socket_mode is False


def test_socket_mode_off_without_signing_secret_is_disabled():
    s = SlackSettings(
        SLACK_BOT_TOKEN="xoxb-abc",
        SLACK_SIGNING_SECRET="",
        SLACK_APP_TOKEN="xapp-abc",
        SLACK_SOCKET_MODE=False,
    )
    assert s.enabled is False


def test_socket_mode_on_with_bot_and_app_token_is_enabled():
    s = SlackSettings(
        SLACK_BOT_TOKEN="xoxb-abc",
        SLACK_APP_TOKEN="xapp-abc",
        SLACK_SIGNING_SECRET="",  # not required in socket mode
        SLACK_SOCKET_MODE=True,
    )
    assert s.enabled is True


def test_socket_mode_on_without_app_token_is_disabled():
    s = SlackSettings(
        SLACK_BOT_TOKEN="xoxb-abc",
        SLACK_APP_TOKEN="",
        SLACK_SIGNING_SECRET="sig",
        SLACK_SOCKET_MODE=True,
    )
    assert s.enabled is False


def test_no_bot_token_always_disabled():
    s = SlackSettings(
        SLACK_BOT_TOKEN="",
        SLACK_APP_TOKEN="xapp-abc",
        SLACK_SIGNING_SECRET="sig",
        SLACK_SOCKET_MODE=True,
    )
    assert s.enabled is False
