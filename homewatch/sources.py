"""Network calls: RentCast listings and the FEMA flood hazard layer."""
import json
import urllib.parse
import urllib.request

RENTCAST_URL = "https://api.rentcast.io/v1/listings/sale"
FEMA_URL = "https://hazards.fema.gov/arcgis/rest/services/public/NFHL/MapServer/28/query"


def _get_json(url, headers=None, timeout=45):
    req = urllib.request.Request(url, headers=headers or {})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def fetch_rentcast(crit, api_key):
    """One request covering James Island and Folly Beach.

    The price ceiling is padded so homes just above budget are tracked and can
    be flagged the day a reduction brings them into range.
    """
    s = crit["search"]
    ceiling = int(crit["price_max"] * s["price_ceiling_buffer"])
    params = {
        "latitude": s["latitude"], "longitude": s["longitude"], "radius": s["radius_miles"],
        "status": "Active", "propertyType": "Single Family",
        "bedrooms": str(crit["beds_min"]) + ":*",
        "price": str(crit["price_min"]) + ":" + str(ceiling),
        "limit": 500,
    }
    url = RENTCAST_URL + "?" + urllib.parse.urlencode(params)
    data = _get_json(url, {"X-Api-Key": api_key, "Accept": "application/json"})
    if not isinstance(data, list):
        raise ValueError("Unexpected RentCast response: " + str(data)[:200])
    return data


def send_ntfy(topic, title, body, click_url):
    """Push one alert to the family's phones through ntfy.sh."""
    req = urllib.request.Request(
        "https://ntfy.sh/" + topic, data=body.encode("utf-8"), method="POST",
        headers={"Title": title, "Click": click_url, "Tags": "house"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        resp.read()


def fetch_flood(lat, lon):
    """FEMA flood hazard attributes at one point, or None when FEMA has no polygon there."""
    params = {
        "geometry": str(lon) + "," + str(lat), "geometryType": "esriGeometryPoint",
        "inSR": 4326, "spatialRel": "esriSpatialRelIntersects",
        "outFields": "FLD_ZONE,ZONE_SUBTY,SFHA_TF,STATIC_BFE",
        "returnGeometry": "false", "f": "json",
    }
    data = _get_json(FEMA_URL + "?" + urllib.parse.urlencode(params), timeout=60)
    if "error" in data:
        raise ValueError("FEMA error: " + str(data["error"])[:200])
    features = data.get("features") or []
    return features[0]["attributes"] if features else None
