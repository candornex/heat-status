#!/usr/bin/env bash
# SOURCE: candornex/heat-line@8f5ac04 scripts/canary-probe.sh (unchanged below the header)
# The external canary's one run (ADR-014 §2): a test reading through the real
# ingest URL, then the status answer. `make canary-probe` runs it against the local
# ingest host; candornex/heat-status runs the same steps every 5 min.
#
#   HEAT_CANARY_TOKEN=<token> scripts/canary-probe.sh https://ingest.uzemnaplo.hu
#
# Prints one JSON line {"ingest": "up|down", "dispatch": "up|down|unknown"} and
# exits 1 when either is not up. The token comes only from the environment and is
# never printed; curl's own errors name the host, not the path.
# CANARY_CURL_OPTS adds curl options (locally: -k for the cluster's own CA).
set -euo pipefail

base="${1:?usage: canary-probe.sh <ingest base URL>}"
token="${HEAT_CANARY_TOKEN:?HEAT_CANARY_TOKEN is not set}"
read -r -a extra <<<"${CANARY_CURL_OPTS:-}"
curl_() { curl -sS -m 15 --retry 1 --retry-delay 5 "${extra[@]}" "$@"; }

# `u` is the clock in seconds: it always advances, so the reading is never taken
# for a replay or a reboot (ADR-012 §5).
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
