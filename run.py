"""Refresh the leaderboard: pull listings, track changes, check flood zones, score, publish.

Usage:
  python3 run.py              pull from RentCast (needs RENTCAST_API_KEY)
  python3 run.py --offline    re-score stored data without calling RentCast
  python3 run.py --fixture F  use a saved RentCast response file instead of the API
"""
import json
import os
import statistics
import sys
from datetime import datetime, timedelta

from homewatch import core, sources

ROOT = os.path.dirname(os.path.abspath(__file__))
STATE = os.path.join(ROOT, "data", "properties.json")
HISTORY = os.path.join(ROOT, "data", "history.json")
DIGEST = os.path.join(ROOT, "data", "digest.json")
BOARD = os.path.join(ROOT, "site", "data", "leaderboard.json")
FLOOD_RECHECK_DAYS = 30
SITE_URL = "https://formlyspencer.github.io/charleston-home-watch/"
PUBLIC_FIELDS = [
    "street", "address", "city", "zip", "lat", "lon", "beds", "baths", "sqft", "lot_sqft",
    "year_built", "price", "original_price", "listed_date", "days_on_market", "mls_number",
    "listing_office", "hoa_fee", "price_history", "events", "first_seen", "last_verified",
    "tracking", "flood", "photo", "rank", "scores", "total", "total_max", "pct",
    "neighborhood", "price_per_sqft", "why", "yard_verified", "fenced", "user_note",
]


def load(path, default):
    try:
        with open(path) as f:
            return json.load(f)
    except FileNotFoundError:
        return default


def save(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        json.dump(data, f, indent=1, sort_keys=True)
        f.write("\n")


def config(name):
    return load(os.path.join(ROOT, "config", name), None)


def add_flood(props, run_time, log):
    """Look up FEMA zones for eligible homes that have none or a stale one."""
    cutoff = (datetime.strptime(run_time[:10], "%Y-%m-%d")
              - timedelta(days=FLOOD_RECHECK_DAYS)).strftime("%Y-%m-%d")
    for rec in props.values():
        if not rec.get("eligible") or rec.get("lat") is None:
            continue
        old = rec.get("flood") or {}
        if old.get("zone", "Unverified") != "Unverified" and old.get("checked", "") >= cutoff:
            continue
        try:
            result = core.classify_flood(sources.fetch_flood(rec["lat"], rec["lon"]))
        except Exception as exc:  # FEMA outage: keep whatever we had
            log.append("FEMA lookup failed for " + str(rec.get("street")) + ": " + str(exc)[:120])
            if not old:
                rec["flood"] = {"zone": "Unverified", "sfha": None, "bfe": None}
            continue
        result["checked"] = run_time[:10]
        result["source"] = "FEMA National Flood Hazard Layer, queried at the home's coordinates"
        rec["flood"] = result


def add_photos(props):
    """Attach the photo from the realtor's Flexmls digest, matched by MLS number."""
    digest = load(DIGEST, {}).get("listings", {})
    for rec in props.values():
        for mls in rec.get("mls_numbers", []):
            if mls in digest and digest[mls].get("photo"):
                rec["photo"] = digest[mls]["photo"]


def main(argv):
    crit, cfg = config("criteria.json"), config("scoring.json")
    overrides = (config("overrides.json") or {}).get("homes", {})
    state = load(STATE, {"properties": {}})
    board = load(BOARD, {"meta": {}, "homes": []})
    run_time = core.now_iso()
    log = []
    source_ok = True
    offline = "--offline" in argv
    first_run = not state["properties"]

    if not offline:
        try:
            if "--fixture" in argv:
                with open(argv[argv.index("--fixture") + 1]) as f:
                    raw = json.load(f)
            else:
                key = os.environ.get("RENTCAST_API_KEY")
                if not key:
                    raise ValueError("RENTCAST_API_KEY is not set")
                raw = sources.fetch_rentcast(crit, key)
            listings = [core.from_rentcast(r) for r in raw]
            core.update_state(state, listings, run_time, crit, overrides)
        except Exception as exc:
            source_ok = False
            log.append("Listing source failed: " + str(exc)[:200])

    props = state["properties"]
    if offline or source_ok:
        # Config or overrides may have changed, so re-check every tracked home.
        for rec in props.values():
            if rec.get("tracking") in ("active", "stale"):
                rec["ineligible_reasons"] = core.check_eligibility(
                    rec, crit, overrides.get(rec.get("street")))
                rec["eligible"] = not rec["ineligible_reasons"]
        if "--no-flood" not in argv:
            add_flood(props, run_time, log)
        add_photos(props)
        eligible = [r for r in props.values() if r.get("eligible")]
        ranked = core.rank_homes(eligible, cfg, crit, overrides)
        board["homes"] = [{k: h.get(k) for k in PUBLIC_FIELDS} for h in ranked]
        if not offline:
            alerts = core.build_alerts(props, run_time[:10])
            topic = os.environ.get("NTFY_TOPIC")
            if alerts and topic and not first_run:
                title = "Home Watch: " + str(len(alerts)) + (" update" if len(alerts) == 1 else " updates")
                try:
                    sources.send_ntfy(topic, title, "\n".join(alerts), SITE_URL)
                except Exception as exc:
                    log.append("Phone alert failed: " + str(exc)[:120])
        save(STATE, state)

    meta = board["meta"]
    meta["last_attempt"] = run_time
    meta["source_ok"] = source_ok
    meta["log"] = log
    meta["weights"] = cfg["weights"]
    meta["criteria"] = {k: crit[k] for k in ("price_min", "price_max", "beds_min", "sqft_min")}
    if source_ok and not offline:
        meta["last_success"] = run_time
        meta["source"] = "RentCast (CHS Regional MLS data)"
    homes = board["homes"]
    if homes:
        meta["median_price"] = statistics.median(h["price"] for h in homes)
        meta["median_ppsf"] = statistics.median(h["price_per_sqft"] for h in homes)
    meta["watching_above_budget"] = sum(
        1 for r in props.values()
        if r.get("tracking") in ("active", "stale")
        and r.get("ineligible_reasons") == ["Outside price range"])
    meta["recently_off_market"] = sorted(
        ({"street": r.get("street"), "date": e["date"], "price": r.get("price")}
         for r in props.values() for e in r.get("events", [])
         if e["type"] == "off_market" and r.get("tracking") == "off_market"),
        key=lambda x: x["date"], reverse=True)[:10]
    save(BOARD, board)

    if source_ok and not offline and homes:
        history = load(HISTORY, {"days": {}})
        history["days"][run_time[:10]] = {
            "active": len(homes), "median_price": meta["median_price"],
            "median_ppsf": meta["median_ppsf"],
            "flood_zones": sorted((h.get("flood") or {}).get("zone", "Unverified") for h in homes),
        }
        save(HISTORY, history)

    print("Homes on leaderboard:", len(homes), "| source ok:", source_ok)
    for line in log:
        print("WARNING:", line)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
