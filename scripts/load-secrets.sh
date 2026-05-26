#!/usr/bin/env bash
# Load Samvaad secrets from macOS Keychain into the current shell environment.
#
# Usage:
#   source scripts/load-secrets.sh          # export into current shell
#   eval "$(scripts/load-secrets.sh)"       # alternative
#
# On Cloud Run / CI, these vars are injected by Secret Manager / CI env —
# this script is a no-op when the vars are already set.
#
# To store / update a secret:
#   security add-generic-password -U -a "$USER" -s "samvaad-<VAR_NAME>" -w "<value>"

set -euo pipefail

_load_secret() {
  local var_name="$1"
  local keychain_service="samvaad-${var_name}"

  # Skip if already set in environment (CI / Cloud Run path)
  if [[ -n "${!var_name:-}" ]]; then
    return 0
  fi

  local value
  value=$(security find-generic-password -a "$USER" -s "$keychain_service" -w 2>/dev/null || true)

  if [[ -z "$value" ]]; then
    echo "WARNING: secret '$keychain_service' not found in Keychain. Set it with:" >&2
    echo "  security add-generic-password -U -a \"\$USER\" -s \"$keychain_service\" -w \"<value>\"" >&2
    return 0
  fi

  export "${var_name}=${value}"
}

_load_secret METABASE_API_KEY
_load_secret SLACK_BOT_TOKEN
_load_secret SLACK_APP_TOKEN
_load_secret SLACK_SIGNING_SECRET
