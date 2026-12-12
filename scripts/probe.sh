#!/usr/bin/env bash
# Usage: HEAT_CANARY_TOKEN=<token> scripts/probe.sh [--web] <base URL>
set -euo pipefail

web=false
if [ "${1:-}" = --web ]; then
  web=true
  shift
fi
base="${1:?usage: probe.sh [--web] <base URL>}"
token="${HEAT_CANARY_TOKEN:?HEAT_CANARY_TOKEN is not set}"
curl_() { curl -sS -m 15 --retry 1 --retry-delay 5 "$@"; }

dispatch_at() {
  local answer
  if answer=$(curl_ -f "$1" 2>/dev/null); then
    python3 -c 'import json,sys; print(json.load(sys.stdin)["dispatch"])' \
      <<<"$answer" 2>/dev/null || echo unknown
  else
    echo unknown
  fi
}

if $web; then
  dispatch=$(dispatch_at "$base/canary/$token")
  printf '{"dispatch": "%s"}\n' "$dispatch"
  [ "$dispatch" = up ]
  exit
fi

code=$(curl_ -o /dev/null -w '%{http_code}' \
  "$base/v1/shelly/$token?id=heat-canary&e=test&t=4.0&u=$(date +%s)" || true)
ingest=down
[ "$code" = 204 ] && ingest=up

dispatch=$(dispatch_at "$base/v1/canary/$token")

printf '{"ingest": "%s", "dispatch": "%s"}\n' "$ingest" "$dispatch"
[ "$ingest" = up ] && [ "$dispatch" = up ]
