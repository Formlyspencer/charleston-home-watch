"""Pure logic for Charleston Home Watch: eligibility, tracking and scoring.

Nothing in this module touches the network, so all of it is unit tested.
Unknown values are kept as None and never guessed.
"""
import math
import re
from datetime import datetime, timezone

SUFFIXES = {
    "street": "st", "road": "rd", "drive": "dr", "court": "ct", "lane": "ln",
    "avenue": "ave", "circle": "cir", "boulevard": "blvd", "place": "pl",
    "terrace": "ter", "highway": "hwy", "extension": "ext", "parkway": "pkwy",
    "trail": "trl", "north": "n", "south": "s", "east": "e", "west": "w",
}


def now_iso():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def norm_address(street, zip_code=""):
    """Stable key for one property across sources and relistings."""
    words = re.sub(r"[^a-z0-9 ]", " ", (street or "").lower()).split()
    words = [SUFFIXES.get(w, w) for w in words]
    return (" ".join(words) + "|" + str(zip_code or "")).strip()


def miles_between(lat1, lon1, lat2, lon2):
    p1, p2 = math.radians(lat1), math.radians(lat2)
    a = (math.sin((p2 - p1) / 2) ** 2
         + math.cos(p1) * math.cos(p2) * math.sin(math.radians(lon2 - lon1) / 2) ** 2)
    return 3958.8 * 2 * math.asin(math.sqrt(a))


def point_in_polygon(lat, lon, polygon):
    inside = False
    n = len(polygon)
    for i in range(n):
        y1, x1 = polygon[i]
        y2, x2 = polygon[(i + 1) % n]
        if (y1 > lat) != (y2 > lat):
            if lon < (x2 - x1) * (lat - y1) / (y2 - y1) + x1:
                inside = not inside
    return inside


def from_rentcast(r):
    """Map one RentCast sale listing to our record shape."""
    hoa = r.get("hoa") or {}
    return {
        "street": r.get("addressLine1"),
        "address": r.get("formattedAddress"),
        "city": r.get("city"),
        "zip": r.get("zipCode"),
        "lat": r.get("latitude"),
        "lon": r.get("longitude"),
        "property_type": r.get("propertyType"),
        "beds": r.get("bedrooms"),
        "baths": r.get("bathrooms"),
        "sqft": r.get("squareFootage"),
        "lot_sqft": r.get("lotSize"),
        "year_built": r.get("yearBuilt"),
        "price": r.get("price"),
        "status": r.get("status"),
        "listed_date": (r.get("listedDate") or "")[:10] or None,
        "days_on_market": r.get("daysOnMarket"),
        "mls_number": r.get("mlsNumber"),
        "mls_name": r.get("mlsName"),
        "listing_type": r.get("listingType"),
        "listing_office": (r.get("listingOffice") or {}).get("name"),
        "hoa_fee": hoa.get("fee"),
        "source": "RentCast",
        "source_seen": r.get("lastSeenDate"),
    }


def check_eligibility(p, crit, override=None):
    """Return a list of reasons the home fails the mandatory rules (empty = eligible)."""
    o = override or {}
    reasons = []
    if o.get("exclude"):
        reasons.append(o.get("exclude_reason") or "Excluded by you")
    if p.get("status") != "Active":
        reasons.append("Not active")
    price = p.get("price")
    if price is None:
        reasons.append("Price unknown")
    elif price < crit["price_min"] or price > crit["price_max"]:
        reasons.append("Outside price range")
    if p.get("beds") is None:
        reasons.append("Bedrooms unknown")
    elif p["beds"] < crit["beds_min"]:
        reasons.append("Too few bedrooms")
    if p.get("sqft") is None:
        reasons.append("Living area unknown")
    elif p["sqft"] < crit["sqft_min"]:
        reasons.append("Living area too small")
    if p.get("property_type") not in crit["property_types"]:
        reasons.append("Not a detached single-family home")
    if p.get("zip") not in crit["zips"]:
        reasons.append("Outside James Island and Folly Beach")
    elif p.get("lat") is None or p.get("lon") is None:
        reasons.append("Location could not be verified")
    elif not point_in_polygon(p["lat"], p["lon"], crit["boundary"]):
        reasons.append("Coordinates fall outside James Island and Folly Beach")
    lot = p.get("lot_sqft")
    if lot is not None and lot < crit["min_lot_sqft"]:
        reasons.append("Lot too small for a usable yard")
    if o.get("yard_verified") is False:
        reasons.append("No usable private yard (marked by you)")
    return reasons


def update_state(state, listings, run_time, crit, overrides=None):
    """Merge a successful source pull into the stored properties.

    Homes missing from the pull are marked stale first and only moved off the
    market after several consecutive misses, so one bad pull removes nothing.
    """
    overrides = overrides or {}
    props = state.setdefault("properties", {})
    day = run_time[:10]
    seen = set()
    for item in listings:
        key = norm_address(item.get("street"), item.get("zip"))
        if key == "|" or not item.get("street"):
            continue
        seen.add(key)
        rec = props.get(key)
        if rec is None:
            rec = dict(item)
            rec.update({"first_seen": run_time, "events": [], "missed_runs": 0,
                        "price_history": [], "mls_numbers": [], "tracking": "new"})
            if item.get("price") is not None:
                rec["price_history"].append({"date": day, "price": item["price"]})
            rec["original_price"] = item.get("price")
            props[key] = rec
        else:
            old_price = rec.get("price")
            if rec.get("tracking") == "off_market":
                rec["events"].append({"date": day, "type": "back_on_market"})
            for field, value in item.items():
                if value is not None:
                    rec[field] = value
            new_price = item.get("price")
            if new_price is not None and old_price is not None and new_price != old_price:
                kind = "price_drop" if new_price < old_price else "price_increase"
                rec["events"].append({"date": day, "type": kind, "from": old_price, "to": new_price})
                rec["price_history"].append({"date": day, "price": new_price})
        mls = item.get("mls_number")
        if mls and mls not in rec["mls_numbers"]:
            rec["mls_numbers"].append(mls)
        was_eligible = rec.get("eligible")
        rec["ineligible_reasons"] = check_eligibility(rec, crit, overrides.get(rec.get("street")))
        rec["eligible"] = not rec["ineligible_reasons"]
        if rec["tracking"] == "new":
            if rec["eligible"]:
                rec["events"].append({"date": day, "type": "new"})
        elif rec["eligible"] and was_eligible is False:
            rec["events"].append({"date": day, "type": "now_qualifies"})
        rec["tracking"] = "active"
        rec["missed_runs"] = 0
        rec["last_verified"] = run_time
    for key, rec in props.items():
        if key in seen or rec.get("tracking") not in ("active", "stale"):
            continue
        rec["missed_runs"] = rec.get("missed_runs", 0) + 1
        if rec["missed_runs"] >= crit["missed_runs_before_removal"]:
            rec["events"].append({"date": day, "type": "off_market",
                                  "was_on_list": bool(rec.get("eligible"))})
            rec["tracking"] = "off_market"
            rec["status"] = "Off market"
            rec["eligible"] = False
        else:
            rec["tracking"] = "stale"
    return state


def build_alerts(props, day):
    """One line per home with a change recorded on the given day that is worth a phone alert.

    Each event is marked once used, so re-running on the same day sends nothing twice.
    """
    order = ["now_qualifies", "back_on_market", "new", "price_drop", "off_market"]
    lines = []
    for rec in props.values():
        fresh = [e for e in rec.get("events", []) if e.get("date") == day and not e.get("alerted")]
        for e in fresh:
            e["alerted"] = True
        kinds = {e["type"]: e for e in fresh}
        kind = next((k for k in order if k in kinds), None)
        if kind is None:
            continue
        street = str(rec.get("street"))
        price = "$" + format(rec["price"], ",") if rec.get("price") else "price unknown"
        if kind == "off_market":
            if kinds[kind].get("was_on_list"):
                lines.append("Off the market: " + street)
        elif not rec.get("eligible"):
            continue
        elif kind == "now_qualifies":
            lines.append("Now in budget: " + street + ", " + price)
        elif kind == "back_on_market":
            lines.append("Back on the market: " + street + ", " + price)
        elif kind == "new":
            lines.append("New listing: " + street + ", " + price)
        else:
            lines.append("Price cut: " + street + ", $" + format(kinds[kind]["from"], ",")
                         + " to $" + format(kinds[kind]["to"], ","))
    return sorted(lines)


def classify_flood(attrs):
    """Turn FEMA flood-hazard attributes into our zone label. None = no data."""
    if not attrs:
        return {"zone": "Unverified", "sfha": None, "bfe": None}
    zone = (attrs.get("FLD_ZONE") or "").strip().upper()
    sub = (attrs.get("ZONE_SUBTY") or "").upper()
    bfe = attrs.get("STATIC_BFE")
    if bfe is None or bfe < -100:
        bfe = None
    if zone == "X":
        shaded = "0.2 PCT" in sub or "LEVEE" in sub
        label = "X (shaded)" if shaded else "X (unshaded)"
    elif zone in ("A", "AE", "AO", "AH", "VE"):
        label = zone
    elif zone == "V":
        label = "VE"
    else:
        return {"zone": "Unverified", "sfha": None, "bfe": None}
    return {"zone": label, "sfha": label[0] in "AV", "bfe": bfe}


def _table(value, table):
    for threshold, points in table:
        if value >= threshold:
            return points
    return table[-1][1]


def neighborhood_for(p, cfg, override=None):
    """Return (name, points, how) for a home. Never invents a named area."""
    n = cfg["neighborhood"]
    o = override or {}
    if o.get("neighborhood"):
        for area in n["areas"]:
            if area["name"].lower() == o["neighborhood"].lower():
                return area["name"], area["points"], "set by you"
        if o["neighborhood"].lower() == "folly beach":
            return "Folly Beach", n["folly_beach_points"], "set by you"
        return o["neighborhood"], n["default_points"], "set by you"
    if p.get("zip") == n["folly_beach_zip"]:
        return "Folly Beach", n["folly_beach_points"], "by ZIP code"
    if p.get("lat") is not None and p.get("lon") is not None:
        for area in n["areas"]:
            d = miles_between(p["lat"], p["lon"], area["latitude"], area["longitude"])
            if d <= area["radius_miles"]:
                return area["name"], area["points"], "approximate area match"
    return n["default_name"], n["default_points"], "no named area matched"


def score_home(p, cfg, crit, ppsf_rank, override=None):
    """Score one eligible home. ppsf_rank is 0 (best value) to 1 (worst), or None."""
    o = override or {}
    w = cfg["weights"]
    out = {}

    name, pts, how = neighborhood_for(p, cfg, o)
    bonus = cfg["neighborhood"]["beach_bonus"]
    note = name if how.startswith("no named") else name + " (" + how + ")"
    if p.get("lat") is not None and name != "Folly Beach":
        d = miles_between(p["lat"], p["lon"], bonus["latitude"], bonus["longitude"])
        if d <= bonus["within_miles"]:
            pts = min(10, pts + bonus["points"])
            note += "; close to Folly Beach"
    out["neighborhood"] = {"points": pts, "max": 10, "note": note}

    span = crit["price_max"] - crit["price_min"]
    afford = 5 * (crit["price_max"] - p["price"]) / span
    ppsf = p["price"] / p["sqft"]
    value = 2.5 if ppsf_rank is None else 5 * (1 - ppsf_rank)
    note = "$" + format(round(ppsf), ",") + " per sq ft"
    if ppsf_rank is None:
        note += " (too few homes to compare)"
    out["price"] = {"points": round(afford + value, 1), "max": 10, "note": note}

    lot = o.get("usable_yard_sqft") or p.get("lot_sqft")
    if lot is None:
        out["yard"] = {"points": cfg["yard_unknown_points"], "max": 5, "note": "Lot size unknown"}
    else:
        acres = lot / 43560
        kind = "usable yard" if o.get("usable_yard_sqft") else "lot"
        note = format(acres, ".2f") + " acre " + kind
        if o.get("fenced"):
            note += ", fenced"
        out["yard"] = {"points": _table(lot, cfg["lot_points"]), "max": 5, "note": note}

    out["sqft"] = {"points": _table(p["sqft"], cfg["sqft_points"]), "max": 5,
                   "note": format(p["sqft"], ",") + " sq ft"}

    year = p.get("year_built")
    if year is None:
        out["year"] = {"points": 1, "max": 5, "note": "Year built unknown"}
    else:
        pts = _table(year, cfg["year_points"])
        note = "Built " + str(year)
        if o.get("renovated_year"):
            pts = min(5, pts + 1)
            note += ", renovated " + str(o["renovated_year"])
        out["year"] = {"points": pts, "max": 5, "note": note}

    flood = p.get("flood") or {}
    zone = flood.get("zone") or "Unverified"
    fp = cfg["flood_points"]
    note = "FEMA zone " + zone if zone != "Unverified" else "Flood zone not yet verified"
    out["flood"] = {"points": fp.get(zone, fp["Unverified"]), "max": 5, "note": note}

    total = 0
    for cat, s in out.items():
        s["points"] = round(s["points"] * w[cat] / s["max"], 1)
        s["max"] = w[cat]
        total += s["points"]
    return {"scores": out, "total": round(total, 1),
            "total_max": sum(w.values()),
            "pct": round(100 * total / sum(w.values())),
            "neighborhood": name,
            "price_per_sqft": round(ppsf)}


def rank_homes(homes, cfg, crit, overrides=None):
    """Score and order eligible homes. Returns new dicts with rank and scores."""
    overrides = overrides or {}
    order = sorted(homes, key=lambda h: h["price"] / h["sqft"])
    ranks = {}
    for i, h in enumerate(order):
        ranks[id(h)] = None if len(order) < 3 else i / (len(order) - 1)
    scored = []
    for h in homes:
        o = overrides.get(h.get("street"))
        row = dict(h)
        row.update(score_home(h, cfg, crit, ranks[id(h)], o))
        row["yard_verified"] = bool(o and o.get("yard_verified"))
        row["fenced"] = (o or {}).get("fenced")
        row["user_note"] = (o or {}).get("note")
        scored.append(row)
    scored.sort(key=lambda r: (
        -r["total"], -r["scores"]["yard"]["points"], -(r.get("lot_sqft") or 0),
        -r["sqft"], -(r.get("year_built") or 0), -r["scores"]["flood"]["points"],
        r["address"] or ""))
    for i, row in enumerate(scored):
        row["rank"] = i + 1
        row["why"] = explain(row)
    return scored


def explain(row):
    """One plain sentence on what helps and hurts this home's rank."""
    s = row["scores"]
    labels = {"neighborhood": "location", "price": "price and value", "yard": "yard",
              "sqft": "size", "year": "age", "flood": "flood risk"}
    frac = sorted(s, key=lambda c: s[c]["points"] / s[c]["max"] if s[c]["max"] else 0)
    weak, strong = frac[0], frac[-1]
    text = "Strongest on " + labels[strong] + " (" + s[strong]["note"] + ")"
    if weak != strong:
        text += "; weakest on " + labels[weak] + " (" + s[weak]["note"] + ")"
    return text + "."
