# heat-status

The external canary and the public status page of Hűtésnapló and Hőségnapló (Candor Nex Kft.). The design is ADR-014 in `candornex/heat-line`.

Every 5 minutes, [`canary.yml`](.github/workflows/canary.yml) does the following:
1. Posts one test reading through the real ingest URL and reads the canary's status answer (`scripts/probe.sh`, a copy of heat-line's `scripts/canary-probe.sh`).
2. Updates the state: each component is `up`, `down`, `unknown` (the status read failed) or `pending` (not measured yet). It also keeps this month's ingest availability count (`scripts/status.py`).
3. After **two bad runs in a row**, sends one Pushover message to the operator, and one more when the component recovers. It never uses a customer channel.
4. Saves the state to the `state` branch: one commit, overwritten every run.
5. Publishes the pages to `gh-pages` when a state changes, and once a day. The history of state changes is that branch's log.

The pages show only "up"/"down" per component, the monthly ingest availability (the measurement clause K2 refers to) and the public keys that sign the PDFs (`keys.json`). They show no customer, device or count, use no JavaScript and no outside resources, and set no cookies.

## Setup
Under Settings → Secrets and variables → Actions:

| Kind | Name | Value |
|---|---|---|
| Variable | `HEAT_HACCP_INGEST_URL` | `https://ingest.uzemnaplo.hu` (prod). Empty: the components stay `pending`, nothing is measured and nothing pages |
| Secret | `HEAT_CANARY_TOKEN` | the token printed by `make canary-token` in heat-line (runbook `canary.md` §1) |
| Secret | `HEAT_PUSHOVER_TOKEN` | the Pushover application token `heat-status` |
| Secret | `HEAT_PUSHOVER_USER` | the operator's Pushover user key. Without both Pushover secrets, a page due is only a warning in the run's log |

Pages: Settings → Pages → Deploy from branch `gh-pages`, folder `/`.

## Signing keys
`keys.json` lists the public half of every report-signing key, by heat-line product (`haccp`, `hoseg`):
```json
[{"product": "haccp", "kid": "k2027", "public_key_hex": "<64 hex>"}]
```
Add a key by PR at each rotation (heat-line runbook `report-signing.md` §2). Never remove one: old PDFs keep verifying against it.

## Tests
```bash
python3 -m unittest discover -s tests -v
```

## Limits
- GitHub may start a scheduled run late or skip it. A skipped run counts as neither up nor down, and a month with fewer than 80 % of its runs is "nem mérhető".
- If GitHub stops running the canary, nothing pages. The page's "Frissítve" time then goes stale. The daily `gh-pages` commit and a daily "enable" call to the Actions API keep the schedule from GitHub's 60-day idle shut-off.
