"""One canary run: update the state, decide what to page and publish, render the pages.

    python3 scripts/status.py --state state.json --site site \
        --probe '{"ingest": "up", "dispatch": "down"}'   # or --probe '' when not set up

Reads `state.json` (the `state` branch's copy, or nothing on the first run) and
`keys.json`, writes the new `state.json`, the site (`index.html`, one page per
product, `status.json`), and `pages.jsonl`: one Pushover message per line. Prints
`publish=true|false` for `$GITHUB_OUTPUT`.

Rules (heat-line ADR-014 §4–§5):
- A component is `up`, `down` or `unknown` (the status read failed), or `pending`
  while the canary is not set up for it. `down` and `unknown` are bad.
- Two bad runs in a row page once; the first good run after a page pages
  "recovered". One bad run is a blip.
- The monthly ingest availability counts only runs that happened: up / total. A
  month with fewer than 80 % of its possible runs (one per 5 min since the month or
  the measurement began) is "nem mérhető".
- Publish (a commit to `gh-pages`) when a state changes, once a day (heartbeat), and
  when this script or `keys.json` changed. Every run's state goes to the `state`
  branch, so the counts survive between publishes.

Standard library only. No customer, device or count is ever written.
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import html
import json
import math
from pathlib import Path
from zoneinfo import ZoneInfo

TZ = ZoneInfo("Europe/Budapest")
RUN_EVERY = dt.timedelta(minutes=5)
MIN_COVERAGE = 0.8
PAGE_AFTER = 2  # bad runs in a row
KEEP_MONTHS = 13
HERE = Path(__file__).resolve().parent
ROOT = HERE.parent

# Product pages. `probe` names the components the canary measures today; the rest
# show "Mérés hamarosan" (ADR-014 §6: Hőségnapló's dispatch comes in step 3).
PRODUCTS = {
    "hutesnaplo": {
        "name": "Hűtésnapló",
        "keys": "haccp",  # the signing key's product (heat-line `signing_keys`)
        "keys_name": "Üzemnapló és Hűtésnapló",
        "verify": "https://uzemnaplo.hu/pdf-ellenorzes",
        "components": {"ingest": True, "dispatch": True},
    },
    "hosegnaplo": {
        "name": "Hőségnapló",
        "keys": "hoseg",
        "keys_name": "Hőségnapló",
        "verify": "https://hosegnaplo.hu/pdf-ellenorzes",
        "components": {"dispatch": False},
    },
}
LABELS = {
    "ingest": "Mérések fogadása az érzékelőktől",
    "dispatch": "Riasztások kiküldése",
}
STATES = {
    "up": ("Működik", "up"),
    "down": ("Zavar", "down"),
    "unknown": ("Nem ellenőrizhető", "down"),
    "pending": ("Mérés hamarosan", "pending"),
}
BAD = {"down", "unknown"}


def site_version() -> str:
    """What the pages are made from, besides the state: this script and the keys."""
    digest = hashlib.sha256((HERE / "status.py").read_bytes())
    keys = ROOT / "keys.json"
    if keys.exists():
        digest.update(keys.read_bytes())
    return digest.hexdigest()[:16]


def iso(at: dt.datetime) -> str:
    return at.astimezone(dt.UTC).isoformat(timespec="seconds")


def parse(text: str) -> dt.datetime:
    return dt.datetime.fromisoformat(text)


def local(at: dt.datetime) -> dt.datetime:
    return at.astimezone(TZ)


def month_key(at: dt.datetime) -> str:
    return local(at).strftime("%Y-%m")


def month_bounds(key: str) -> tuple[dt.datetime, dt.datetime]:
    year, month = map(int, key.split("-"))
    start = dt.datetime(year, month, 1, tzinfo=TZ)
    end = dt.datetime(year + month // 12, month % 12 + 1, 1, tzinfo=TZ)
    return start, end


# --- the state ---------------------------------------------------------------------


def new_state() -> dict:
    return {"version": 1, "components": {}, "months": {}, "heartbeat": "", "site": ""}


def probe_values(probe: str) -> dict[str, str]:
    """The probe's JSON line; anything unreadable is `unknown` for both."""
    if not probe.strip():
        return {}
    try:
        data = json.loads(probe)
    except ValueError:
        return {"ingest": "unknown", "dispatch": "unknown"}
    return {
        k: data.get(k) if data.get(k) in {"up", "down", "unknown"} else "unknown"
        for k in ("ingest", "dispatch")
    }


def step(state: dict, values: dict[str, str], now: dt.datetime) -> tuple[list, bool]:
    """Apply one run. Returns the Pushover messages and whether a state changed."""
    messages, changed = [], False
    for slug, product in PRODUCTS.items():
        for component, measured in product["components"].items():
            key = f"{slug}/{component}"
            value = values.get(component, "pending") if measured else "pending"
            row = state["components"].setdefault(
                key, {"state": "pending", "since": iso(now), "bad": 0, "paged": False}
            )
            if value != row["state"]:
                row["state"], row["since"], changed = value, iso(now), True
            if value in BAD:
                row["bad"] += 1
                if row["bad"] >= PAGE_AFTER and not row["paged"]:
                    row["paged"] = True
                    messages.append(message(product, component, value, row, now))
            else:
                if row["paged"] and value == "up":
                    messages.append(message(product, component, value, row, now))
                row["bad"], row["paged"] = 0, False
            if component == "ingest" and value != "pending":
                tally(state, key, value, now)
    return messages, changed


def tally(state: dict, key: str, value: str, now: dt.datetime) -> None:
    month = state["months"].setdefault(month_key(now), {})
    count = month.setdefault(key, {"up": 0, "total": 0, "from": iso(now)})
    count["total"] += 1
    count["up"] += value == "up"
    for old in sorted(state["months"])[:-KEEP_MONTHS]:
        del state["months"][old]


def message(product: dict, component: str, value: str, row: dict, now: dt.datetime):
    since = local(parse(row["since"])).strftime("%Y-%m-%d %H:%M")
    if value == "up":
        title, text, priority = "helyreállt", f"Újra működik ({since} óta).", 0
    else:
        title = "zavar" if value == "down" else "nem ellenőrizhető"
        text, priority = f"{STATES[value][0]} {since} óta.", 1
    return {
        "title": f"{product['name']}: {LABELS[component]} {title}",
        "message": text,
        "priority": priority,
    }


def availability(count: dict, key: str, now: dt.datetime) -> str:
    """`99,97 %`, or `nem mérhető` below the coverage floor. Rounded down, so a
    number never reads better than it was."""
    start, end = month_bounds(key)
    begin = max(start, parse(count["from"]))
    possible = max(1, math.floor((min(end, now) - begin) / RUN_EVERY))
    if count["total"] / possible < MIN_COVERAGE or not count["total"]:
        return "nem mérhető"
    value = math.floor(count["up"] * 10000 / count["total"]) / 100
    return f"{value:.2f} %".replace(".", ",")


def should_publish(state: dict, changed: bool, now: dt.datetime) -> bool:
    today = local(now).date().isoformat()
    version = site_version()
    publish = changed or state["heartbeat"] != today or state["site"] != version
    if publish:
        state["heartbeat"], state["site"] = today, version
    return publish


# --- the pages ---------------------------------------------------------------------

STYLE = """
body{font-family:system-ui,-apple-system,"Segoe UI",Roboto,sans-serif;max-width:44rem;
margin:2rem auto;padding:0 1rem;color:#1b1f24;line-height:1.5}
h1{font-size:1.5rem}h2{font-size:1.15rem;margin-top:2rem}
table{border-collapse:collapse;width:100%}td,th{text-align:left;padding:.4rem .5rem;
border-bottom:1px solid #d0d7de;vertical-align:top}
.up{color:#116329;font-weight:600}.down{color:#a40e26;font-weight:600}
.pending{color:#57606a}small,.note{color:#57606a}code{word-break:break-all}
"""


def page(title: str, body: str) -> str:
    return (
        '<!DOCTYPE html>\n<html lang="hu">\n<head>\n<meta charset="utf-8">\n'
        '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
        f"<title>{html.escape(title)}</title>\n<style>{STYLE}</style>\n</head>\n"
        f"<body>\n{body}\n</body>\n</html>\n"
    )


def when(text: str) -> str:
    return local(parse(text)).strftime("%Y. %m. %d. %H:%M")


def product_page(slug: str, state: dict, keys: list, now: dt.datetime) -> str:
    product = PRODUCTS[slug]
    rows = []
    for component in product["components"]:
        row = state["components"].get(f"{slug}/{component}", {"state": "pending"})
        label, css = STATES[row["state"]]
        since = (
            "" if row["state"] == "pending" else f"<small>{when(row['since'])} óta</small>"
        )
        rows.append(
            f"<tr><td>{LABELS[component]}</td>"
            f'<td><span class="{css}">{label}</span><br>{since}</td></tr>'
        )
    parts = [
        f"<h1>{product['name']} – a szolgáltatás állapota</h1>",
        f"<table>{''.join(rows)}</table>",
    ]
    months = [
        (key, state["months"][key][f"{slug}/ingest"])
        for key in sorted(state["months"], reverse=True)
        if f"{slug}/ingest" in state["months"][key]
    ]
    if months:
        lines = "".join(
            f"<tr><td>{key.replace('-', '. ')}.</td>"
            f"<td>{availability(count, key, now)}</td></tr>"
            for key, count in months
        )
        parts += [
            "<h2>Havi rendelkezésre állás: mérések fogadása</h2>",
            f"<table><tr><th>Hónap</th><th>Mért érték</th></tr>{lines}</table>",
            '<p class="note">A sikeres ellenőrzések aránya az adott hónapban. Ha egy '
            "hónapban az ellenőrzések kevesebb mint 80 %-a futott le, az érték "
            "„nem mérhető”.</p>",
        ]
    own = [k for k in keys if k.get("product") == product["keys"]]
    parts.append("<h2>A PDF-ek aláírásának nyilvános kulcsai</h2>")
    if own:
        items = "".join(
            f"<tr><td>{html.escape(k['kid'])}</td>"
            f"<td><code>{html.escape(k['public_key_hex'])}</code></td></tr>"
            for k in own
        )
        parts.append(
            f"<p>A(z) {product['keys_name']} minden tárolt PDF-et Ed25519 kulccsal ír "
            "alá. A kulcsok itt, a szolgáltatástól független helyen is olvashatók, "
            f'így egy PDF-et bárki ellenőrizhet: <a href="{product["verify"]}">'
            f"{product['verify']}</a>.</p>"
            f"<table><tr><th>Kulcs</th><th>Nyilvános kulcs (hex)</th></tr>{items}"
            "</table>"
        )
    else:
        parts.append("<p>A kulcsok a szolgáltatás indulásával jelennek meg itt.</p>")
    parts.append(
        '<h2>Hogyan mérünk?</h2><p class="note">Egy a szolgáltatástól független, '
        "külső ellenőrző ötpercenként próbamérést küld a rendszernek, és lekérdezi, "
        "hogy a riasztások kiküldése halad-e. Az oldal állapotváltozáskor és naponta "
        "legalább egyszer frissül. Ügyféladatot, érzékelőt vagy darabszámot nem "
        f"mutat, sütit nem használ.</p><p><small>Frissítve: {when(iso(now))} · "
        '<a href="../">Minden szolgáltatás</a> · Candor Nex Kft.</small></p>'
    )
    return page(f"{product['name']} – állapot", "\n".join(parts))


def index_page(state: dict, now: dt.datetime) -> str:
    items = []
    for slug, product in PRODUCTS.items():
        values = [
            state["components"].get(f"{slug}/{c}", {}).get("state", "pending")
            for c in product["components"]
        ]
        bad = [v for v in values if v in BAD]
        overall = bad[0] if bad else ("up" if "up" in values else "pending")
        label, css = STATES[overall]
        items.append(
            f'<tr><td><a href="{slug}/">{product["name"]}</a></td>'
            f'<td><span class="{css}">{label}</span></td></tr>'
        )
    body = (
        "<h1>A szolgáltatások állapota</h1>"
        f"<table>{''.join(items)}</table>"
        f"<p><small>Frissítve: {when(iso(now))} · Candor Nex Kft.</small></p>"
    )
    return page("A szolgáltatások állapota", body)


def public_status(state: dict, now: dt.datetime) -> dict:
    return {
        "updated": iso(now),
        "components": {
            key: {"state": row["state"], "since": row["since"]}
            for key, row in sorted(state["components"].items())
        },
    }


def render(site: Path, state: dict, keys: list, now: dt.datetime) -> None:
    site.mkdir(parents=True, exist_ok=True)
    (site / ".nojekyll").write_text("")
    (site / "index.html").write_text(index_page(state, now))
    for slug in PRODUCTS:
        (site / slug).mkdir(exist_ok=True)
        (site / slug / "index.html").write_text(product_page(slug, state, keys, now))
    status = json.dumps(public_status(state, now), indent=2, ensure_ascii=False)
    (site / "status.json").write_text(status + "\n")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--state", type=Path, required=True)
    parser.add_argument("--site", type=Path, required=True)
    parser.add_argument("--probe", default="")
    parser.add_argument("--pages", type=Path, default=Path("pages.jsonl"))
    parser.add_argument("--now", help="ISO time (tests)")
    args = parser.parse_args()
    now = parse(args.now) if args.now else dt.datetime.now(dt.UTC)

    state = json.loads(args.state.read_text()) if args.state.exists() else new_state()
    messages, changed = step(state, probe_values(args.probe), now)
    publish = should_publish(state, changed, now)
    keys_file = ROOT / "keys.json"
    keys = json.loads(keys_file.read_text()) if keys_file.exists() else []
    render(args.site, state, keys, now)
    args.state.write_text(json.dumps(state, indent=2, ensure_ascii=False) + "\n")
    args.pages.write_text("".join(json.dumps(m, ensure_ascii=False) + "\n" for m in messages))
    print(f"publish={'true' if publish else 'false'}")


if __name__ == "__main__":
    main()
