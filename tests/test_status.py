"""Tests for scripts/status.py."""

import datetime as dt
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import status

T0 = dt.datetime(2027, 5, 10, 8, 0, tzinfo=dt.UTC)
HUTES_UP = {"ingest": "up", "dispatch": "up"}
UP = {"hutesnaplo": HUTES_UP}


def hutes(**values):
    return {"hutesnaplo": {**HUTES_UP, **values}}


def run(state, values, minutes=0):
    return status.step(state, values, T0 + dt.timedelta(minutes=minutes))


class Paging(unittest.TestCase):
    def test_one_bad_run_is_a_blip_two_page_once(self):
        state = status.new_state()
        run(state, UP)
        self.assertEqual(run(state, hutes(ingest="down"), 5)[0], [])
        [page], _ = run(state, hutes(ingest="down"), 10)
        self.assertEqual(page["priority"], 1)
        self.assertIn("Mérések fogadása", page["title"])
        self.assertEqual(run(state, hutes(ingest="down"), 15)[0], [])

    def test_recovery_pages_only_after_a_page(self):
        state = status.new_state()
        run(state, hutes(dispatch="unknown"))
        self.assertEqual(run(state, UP, 5)[0], [])
        run(state, hutes(dispatch="down"), 10)
        run(state, hutes(dispatch="down"), 15)
        [page], _ = run(state, UP, 20)
        self.assertEqual(page["priority"], 0)
        self.assertIn("helyreállt", page["title"])

    def test_not_set_up_is_pending_and_never_pages(self):
        state = status.new_state()
        for minutes in (0, 5, 10):
            self.assertEqual(run(state, {}, minutes)[0], [])
        self.assertEqual(
            {row["state"] for row in state["components"].values()}, {"pending"}
        )
        self.assertEqual(state["months"], {})

    def test_hosegnaplo_is_pending_without_its_probe(self):
        state = status.new_state()
        run(state, UP)
        self.assertEqual(state["components"]["hosegnaplo/dispatch"]["state"], "pending")
        self.assertNotIn("hosegnaplo/ingest", state["components"])

    def test_hosegnaplo_dispatch_pages_on_its_own(self):
        state = status.new_state()
        hosegnaplo_down = {**UP, "hosegnaplo": {"dispatch": "down"}}
        run(state, {**UP, "hosegnaplo": {"dispatch": "up"}})
        self.assertEqual(run(state, hosegnaplo_down, 5)[0], [])
        [page], _ = run(state, hosegnaplo_down, 10)
        self.assertEqual(
            page["title"], "Hőségnapló: Értesítések kiküldése a dolgozóknak zavar"
        )
        self.assertEqual(state["components"]["hutesnaplo/dispatch"]["state"], "up")
        self.assertEqual(set(state["months"]["2027-05"]), {"hutesnaplo/ingest"})

    def test_an_unreadable_probe_is_unknown(self):
        self.assertEqual(
            status.probe_values("hutesnaplo", "not json"),
            {"ingest": "unknown", "dispatch": "unknown"},
        )
        self.assertEqual(
            status.probe_values("hutesnaplo", '{"ingest": "up"}')["dispatch"],
            "unknown",
        )
        self.assertEqual(status.probe_values("hutesnaplo", ""), {})
        self.assertEqual(
            status.probe_values("hosegnaplo", '{"dispatch": "up"}'), {"dispatch": "up"}
        )
        self.assertEqual(
            status.probe_values("hosegnaplo", "[]"), {"dispatch": "unknown"}
        )


class Availability(unittest.TestCase):
    def test_up_over_total_rounded_down(self):
        count = {"up": 9_995, "total": 10_000, "from": "2027-05-01T00:00:00+02:00"}
        now = dt.datetime(2027, 6, 1, 12, tzinfo=dt.UTC)
        self.assertEqual(status.availability(count, "2027-05", now), "99,95 %")
        count["up"] = 9_949
        self.assertEqual(status.availability(count, "2027-05", now), "99,49 %")

    def test_too_few_runs_is_not_measurable(self):
        count = {"up": 100, "total": 100, "from": "2027-05-01T00:00:00+02:00"}
        now = dt.datetime(2027, 6, 1, tzinfo=dt.UTC)
        self.assertEqual(status.availability(count, "2027-05", now), "nem mérhető")

    def test_a_month_counts_from_the_first_run(self):
        state = status.new_state()
        for i in range(12):
            run(state, UP if i else hutes(ingest="down"), 5 * i)
        [count] = state["months"]["2027-05"].values()
        self.assertEqual((count["up"], count["total"]), (11, 12))
        now = T0 + dt.timedelta(minutes=60)
        self.assertEqual(status.availability(count, "2027-05", now), "91,66 %")

    def test_only_the_last_13_months_are_kept(self):
        state = status.new_state()
        for month in range(15):
            at = dt.datetime(2026 + month // 12, month % 12 + 1, 2, tzinfo=dt.UTC)
            status.step(state, UP, at)
        self.assertEqual(len(state["months"]), 13)
        self.assertNotIn("2026-01", state["months"])


class Publishing(unittest.TestCase):
    def test_a_change_the_day_and_the_code_publish(self):
        state = status.new_state()
        _, changed = run(state, UP)
        self.assertTrue(status.should_publish(state, changed, T0))
        _, changed = run(state, UP, 5)
        self.assertFalse(status.should_publish(state, changed, T0))
        self.assertTrue(status.should_publish(state, False, T0 + dt.timedelta(days=1)))
        state["site"] = "old"
        self.assertTrue(status.should_publish(state, False, T0 + dt.timedelta(days=1)))


class Pages(unittest.TestCase):
    def test_the_cli_writes_state_site_and_pages(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            state, site, pages = tmp / "s.json", tmp / "site", tmp / "p.jsonl"
            out = []
            for minutes, probe in enumerate(
                ['{"ingest": "down", "dispatch": "unknown"}'] * 2
            ):
                now = (T0 + dt.timedelta(minutes=5 * minutes)).isoformat()
                out.append(
                    subprocess.run(
                        [
                            sys.executable,
                            str(ROOT / "scripts" / "status.py"),
                            "--state",
                            str(state),
                            "--site",
                            str(site),
                            "--pages",
                            str(pages),
                            "--probe",
                            "hutesnaplo",
                            probe,
                            "--probe",
                            "hosegnaplo",
                            "",
                            "--now",
                            now,
                        ],
                        capture_output=True,
                        text=True,
                        check=True,
                    ).stdout.strip()
                )
            self.assertEqual(out, ["publish=true", "publish=false"])
            self.assertEqual(len(pages.read_text().splitlines()), 2)
            page = (site / "hutesnaplo" / "index.html").read_text()
            self.assertIn("Zavar", page)
            self.assertIn("Nem ellenőrizhető", page)
            self.assertIn(
                "Mérés hamarosan", (site / "hosegnaplo" / "index.html").read_text()
            )
            public = json.loads((site / "hutesnaplo" / "status.json").read_text())
            self.assertEqual(public["components"]["hutesnaplo/ingest"]["state"], "down")
            self.assertTrue((site / ".nojekyll").exists())
            self.assertFalse((site / "status.json").exists())

    def test_no_page_names_the_other_brand(self):
        state = status.new_state()
        run(state, UP)
        names = {slug: p["name"] for slug, p in status.PRODUCTS.items()}
        for slug in status.PRODUCTS:
            page = status.product_page(slug, state, [], T0)
            for other, name in names.items():
                if other != slug:
                    self.assertNotIn(name, page)
                    self.assertNotIn(other, page)
        root = status.index_page()
        for slug, name in names.items():
            self.assertNotIn(name, root)
            self.assertNotIn(slug, root)
        self.assertEqual(
            set(status.public_status("hosegnaplo", state, T0)["components"]),
            {"hosegnaplo/dispatch"},
        )

    def test_each_page_says_how_its_own_product_is_measured(self):
        state = status.new_state()
        run(state, UP)
        hutesnaplo_page = status.product_page("hutesnaplo", state, [], T0)
        hosegnaplo_page = status.product_page("hosegnaplo", state, [], T0)
        self.assertIn("próbamérést", hutesnaplo_page)
        self.assertNotIn("próbamérést", hosegnaplo_page)
        self.assertIn("Értesítések kiküldése a dolgozóknak", hosegnaplo_page)
        self.assertNotIn("Mérések fogadása", hosegnaplo_page)

    def test_pages_hold_no_script_no_outside_resource_and_escape_keys(self):
        state = status.new_state()
        run(state, UP)
        keys = [
            {"product": "hutesnaplo", "kid": "k2027", "public_key_hex": "<b>ab</b>"}
        ]
        page = status.product_page("hutesnaplo", state, keys, T0)
        self.assertNotIn("<script", page)
        self.assertNotIn("<link", page)
        self.assertNotIn("<b>ab</b>", page)
        self.assertIn("k2027", page)
        self.assertNotIn("k2027", status.product_page("hosegnaplo", state, keys, T0))

    def test_no_never_claim_phrase(self):
        never = [
            "NÉBIH-elfogadott",
            "NÉBIH-jóváhagyott",
            "NÉBIH-tanúsított",
            "hatóságilag elismert",
            "hatóság által elfogadott",
            "garantál",
            "kiváltja",
            "jogi tanácsadás",
            "bírságmentes",
            "100%-ban megfelel",
        ]
        state = status.new_state()
        run(state, UP)
        text = status.index_page() + "".join(
            status.product_page(slug, state, [], T0) for slug in status.PRODUCTS
        )
        for phrase in never:
            self.assertNotIn(phrase.lower(), text.lower())


if __name__ == "__main__":
    unittest.main()
