# heat-status

Status page of Hűtésnapló and Hőségnapló.

Every 5 minutes the `canary` workflow sends a test reading, reads the service's status, updates the pages and pages the operator after two failed checks in a row.

## Setup
Settings → Secrets and variables → Actions:

| Kind | Name | Value |
|---|---|---|
| Variable | `HEAT_INGEST_URL` | ingest base URL; empty: nothing is measured |
| Secret | `HEAT_CANARY_TOKEN` | canary token |
| Secret | `HEAT_PUSHOVER_TOKEN` | Pushover application token |
| Secret | `HEAT_PUSHOVER_USER` | Pushover user key |

Settings → Pages: deploy from branch `gh-pages`, folder `/`.

## Signing keys
`keys.json`, one entry per key; never remove one:
```json
[{"product": "hutesnaplo", "kid": "k2027", "public_key_hex": "<64 hex>"}]
```

## Tests
```bash
python3 -m unittest discover -s tests
```
