#!/usr/bin/env bash
# Usage: HEAT_CANARY_TOKEN=<token> scripts/probe.sh <ingest base URL>
set -euo pipefail

base="${1:?usage: probe.sh <ingest base URL>}"
token="${HEAT_CANARY_TOKEN:?HEAT_CANARY_TOKEN is not set}"
curl_() { curl -sS -m 15 --retry 1 --retry-delay 5 "$@"; }

code=$(curl_ -o /dev/null -w '%{http_code}' \
  "$base/v1/shelly/$token?id=heat-canary&e=test&t=4.0&u=$(date +%s)" || true)
ingest=down
[ "$code" = 204 ] && ingest=up

dispatch=unknown
if answer=$(curl_ -f "$base/v1/canary/$token" 2>/dev/null); then
  dispatch=$(python3 -c 'import json,sys; print(json.load(sys.stdin)["dispatch"])' \
    <<<"$answer" 2>/dev/null || echo unknown)
fi

printf '{"ingest": "%s", "dispatch": "%s"}\n' "$ingest" "$dispatch"
[ "$ingest" = up ] && [ "$dispatch" = up ]
