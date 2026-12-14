"""Tests use small made-up records. They are test fixtures, not real listings."""
import json
import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from homewatch import core  # noqa: E402


def cfg(name):
    with open(os.path.join(ROOT, "config", name)) as f:
        return json.load(f)


# Fixed thresholds so the tests do not change when the family edits criteria.json.
CRIT = dict(cfg("criteria.json"), price_min=400000, price_max=800000, beds_min=4, sqft_min=1800)
SCORING = cfg("scoring.json")


def home(**kw):
    base = {"street": "1 Test Rd", "address": "1 Test Rd, Charleston, SC 29412", "zip": "29412",
            "lat": 32.72, "lon": -79.95, "property_type": "Single Family", "beds": 4,
            "baths": 3, "sqft": 2300, "lot_sqft": 12000, "year_built": 2005,
            "price": 700000, "status": "Active", "mls_number": "T1"}
    base.update(kw)
    return base


class Eligibility(unittest.TestCase):
    def test_good_home_passes(self):
        self.assertEqual(core.check_eligibility(home(), CRIT), [])

    def test_mandatory_filters(self):
        for change, text in [({"price": 399999}, "price"), ({"price": 800001}, "price"),
                             ({"beds": 3}, "bedrooms"), ({"sqft": 1799}, "small"),
                             ({"property_type": "Townhouse"}, "single-family"),
                             ({"status": "Inactive"}, "active"),
                             ({"lot_sqft": 2000}, "yard")]:
            reasons = core.check_eligibility(home(**change), CRIT)
            self.assertTrue(any(text in r.lower() for r in reasons), (change, reasons))

    def test_boundaries_are_inclusive(self):
        self.assertEqual(core.check_eligibility(home(price=400000, sqft=1800), CRIT), [])
        self.assertEqual(core.check_eligibility(home(price=800000), CRIT), [])

    def test_missing_data_is_not_guessed(self):
        self.assertTrue(core.check_eligibility(home(beds=None), CRIT))
        self.assertTrue(core.check_eligibility(home(sqft=None), CRIT))
        self.assertTrue(core.check_eligibility(home(lat=None), CRIT))
        self.assertEqual(core.check_eligibility(home(lot_sqft=None), CRIT), [])

    def test_geographic_exclusions(self):
        places = {"West Ashley": ("29407", 32.79, -80.02), "Johns Island": ("29455", 32.70, -80.06),
                  "Mount Pleasant": ("29464", 32.80, -79.86), "North Charleston": ("29405", 32.86, -79.98),
                  "Summerville": ("29483", 33.02, -80.18)}
        for name, (z, lat, lon) in places.items():
            self.assertTrue(core.check_eligibility(home(zip=z, lat=lat, lon=lon), CRIT), name)

    def test_right_zip_but_wrong_coordinates(self):
        reasons = core.check_eligibility(home(lat=32.80, lon=-79.86), CRIT)
        self.assertTrue(any("outside" in r.lower() for r in reasons))

    def test_folly_beach_is_inside(self):
        self.assertEqual(core.check_eligibility(home(zip="29439", lat=32.655, lon=-79.94), CRIT), [])

    def test_overrides(self):
        self.assertTrue(core.check_eligibility(home(), CRIT, {"exclude": True}))
        self.assertTrue(core.check_eligibility(home(), CRIT, {"yard_verified": False}))


class Tracking(unittest.TestCase):
    def run_pull(self, state, listings, day):
        return core.update_state(state, listings, day + "T10:00:00Z", CRIT)

    def events(self, state, street="1 Test Rd"):
        key = core.norm_address(street, "29412")
        return [e["type"] for e in state["properties"][key]["events"]]

    def test_new_listing_and_dedup(self):
        state = self.run_pull({}, [home(), home(street="1 Test Road")], "2026-01-01")
        self.assertEqual(len(state["properties"]), 1)
        self.assertEqual(self.events(state), ["new"])

    def test_price_drop_keeps_history(self):
        state = self.run_pull({}, [home(price=750000)], "2026-01-01")
        self.run_pull(state, [home(price=725000)], "2026-01-02")
        rec = list(state["properties"].values())[0]
        self.assertEqual([h["price"] for h in rec["price_history"]], [750000, 725000])
        self.assertEqual(rec["original_price"], 750000)
        self.assertIn("price_drop", self.events(state))

    def test_newly_qualifies_after_reduction(self):
        state = self.run_pull({}, [home(price=850000)], "2026-01-01")
        self.assertEqual(self.events(state), [])
        self.run_pull(state, [home(price=799000)], "2026-01-02")
        self.assertEqual(self.events(state), ["price_drop", "now_qualifies"])

    def test_one_missed_pull_is_only_stale(self):
        state = self.run_pull({}, [home()], "2026-01-01")
        self.run_pull(state, [], "2026-01-02")
        rec = list(state["properties"].values())[0]
        self.assertEqual(rec["tracking"], "stale")
        self.assertTrue(rec["eligible"])
        self.run_pull(state, [], "2026-01-03")
        self.assertEqual(rec["tracking"], "off_market")
        self.assertFalse(rec["eligible"])

    def test_back_on_market_keeps_history(self):
        state = self.run_pull({}, [home(price=750000)], "2026-01-01")
        self.run_pull(state, [], "2026-01-02")
        self.run_pull(state, [], "2026-01-03")
        self.run_pull(state, [home(price=740000, mls_number="T2")], "2026-02-01")
        rec = list(state["properties"].values())[0]
        self.assertEqual(rec["tracking"], "active")
        self.assertEqual(rec["mls_numbers"], ["T1", "T2"])
        self.assertEqual(len(rec["price_history"]), 2)
        self.assertIn("back_on_market", self.events(state))

    def test_unknown_value_does_not_erase_known_one(self):
        state = self.run_pull({}, [home()], "2026-01-01")
        self.run_pull(state, [home(year_built=None)], "2026-01-02")
        self.assertEqual(list(state["properties"].values())[0]["year_built"], 2005)


class Alerts(unittest.TestCase):
    def pull(self, state, listings, day):
        return core.update_state(state, listings, day + "T10:00:00Z", CRIT)

    def test_new_drop_and_gone(self):
        state = self.pull({}, [home(), home(street="2 Test Rd", price=780000)], "2026-01-01")
        self.assertEqual(len(core.build_alerts(state["properties"], "2026-01-01")), 2)
        self.pull(state, [home(price=690000), home(street="3 Test Rd")], "2026-01-02")
        self.pull(state, [home(price=690000), home(street="3 Test Rd")], "2026-01-03")
        self.assertEqual(core.build_alerts(state["properties"], "2026-01-03"),
                         ["Off the market: 2 Test Rd"])
        self.assertEqual(core.build_alerts(state["properties"], "2026-01-02"),
                         ["New listing: 3 Test Rd, $700,000", "Price cut: 1 Test Rd, $700,000 to $690,000"])

    def test_nothing_is_sent_twice(self):
        state = self.pull({}, [home()], "2026-01-01")
        self.assertEqual(len(core.build_alerts(state["properties"], "2026-01-01")), 1)
        self.assertEqual(core.build_alerts(state["properties"], "2026-01-01"), [])

    def test_ineligible_homes_are_quiet_until_they_qualify(self):
        state = self.pull({}, [home(price=850000)], "2026-01-01")
        self.assertEqual(core.build_alerts(state["properties"], "2026-01-01"), [])
        self.pull(state, [home(price=795000)], "2026-01-02")
        self.assertEqual(core.build_alerts(state["properties"], "2026-01-02"),
                         ["Now in budget: 1 Test Rd, $795,000"])


class Scoring(unittest.TestCase):
    def test_spec_tables(self):
        cases = [("sqft", "sqft", [(1800, 1), (1999, 1), (2000, 2), (2199, 2), (2200, 4), (2400, 5)]),
                 ("year_built", "year", [(1985, 1), (1990, 2), (2000, 3), (2010, 4), (2020, 5)])]
        for field, cat, rows in cases:
            for value, points in rows:
                s = core.score_home(home(**{field: value}), SCORING, CRIT, 0.5)
                self.assertEqual(s["scores"][cat]["points"], points, (field, value))

    def test_flood_points(self):
        for zone, points in [("X (unshaded)", 5), ("X (shaded)", 4), ("AE", 2.5), ("VE", 0.5)]:
            s = core.score_home(home(flood={"zone": zone}), SCORING, CRIT, 0.5)
            self.assertEqual(s["scores"]["flood"]["points"], points)
        s = core.score_home(home(), SCORING, CRIT, 0.5)
        self.assertEqual(s["scores"]["flood"]["points"], 1)

    def test_total_is_out_of_40(self):
        s = core.score_home(home(), SCORING, CRIT, 0.5)
        self.assertEqual(s["total_max"], 40)
        self.assertAlmostEqual(s["total"], sum(c["points"] for c in s["scores"].values()), 1)
        self.assertLessEqual(s["total"], 40)

    def test_cheaper_identical_home_ranks_higher(self):
        a, b = home(street="A St", price=600000), home(street="B St", price=780000)
        ranked = core.rank_homes([b, a], SCORING, CRIT)
        self.assertEqual([r["street"] for r in ranked], ["A St", "B St"])
        self.assertEqual([r["rank"] for r in ranked], [1, 2])

    def test_tiebreak_prefers_bigger_yard(self):
        a = home(street="A St", lot_sqft=11000)
        b = home(street="B St", lot_sqft=14000)
        ranked = core.rank_homes([a, b], SCORING, CRIT)
        self.assertEqual(ranked[0]["total"], ranked[1]["total"])
        self.assertEqual(ranked[0]["street"], "B St")

    def test_neighborhoods(self):
        n = lambda **kw: core.neighborhood_for(home(**kw), SCORING)[0]
        self.assertEqual(n(zip="29439"), "Folly Beach")
        self.assertEqual(n(lat=32.759, lon=-79.990), "Riverland Terrace")
        self.assertEqual(n(lat=32.70, lon=-79.96), "James Island (other)")
        named = core.neighborhood_for(home(), SCORING, {"neighborhood": "Stiles Point"})
        self.assertEqual(named[:2], ("Stiles Point", 10))

    def test_riverland_terrace_scores_lower(self):
        rt = core.score_home(home(lat=32.759, lon=-79.990), SCORING, CRIT, 0.5)
        other = core.score_home(home(lat=32.72, lon=-79.95), SCORING, CRIT, 0.5)
        self.assertLess(rt["scores"]["neighborhood"]["points"], other["scores"]["neighborhood"]["points"])

    def test_unknown_lot_and_year_get_minimum(self):
        s = core.score_home(home(lot_sqft=None, year_built=None), SCORING, CRIT, 0.5)
        self.assertEqual(s["scores"]["yard"]["points"], 1)
        self.assertEqual(s["scores"]["year"]["points"], 1)


class Flood(unittest.TestCase):
    def test_classification(self):
        c = core.classify_flood
        self.assertEqual(c({"FLD_ZONE": "X", "ZONE_SUBTY": "AREA OF MINIMAL FLOOD HAZARD"})["zone"], "X (unshaded)")
        self.assertEqual(c({"FLD_ZONE": "X", "ZONE_SUBTY": "0.2 PCT ANNUAL CHANCE FLOOD HAZARD"})["zone"], "X (shaded)")
        ae = c({"FLD_ZONE": "AE", "ZONE_SUBTY": None, "STATIC_BFE": 9.0})
        self.assertEqual((ae["zone"], ae["sfha"], ae["bfe"]), ("AE", True, 9.0))
        self.assertIsNone(c({"FLD_ZONE": "VE", "STATIC_BFE": -9999})["bfe"])
        self.assertEqual(c(None)["zone"], "Unverified")
        self.assertEqual(c({"FLD_ZONE": "OPEN WATER"})["zone"], "Unverified")


if __name__ == "__main__":
    unittest.main()
