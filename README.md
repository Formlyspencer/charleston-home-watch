# Charleston Home Watch

A private, automatically updated leaderboard of homes for sale on James Island and
Folly Beach that meet our family's requirements, ranked by a 40-point score.

## How it works

Once a day a GitHub Actions job runs `run.py`, which:

1. Pulls active listings from RentCast in a single request (one request a day stays
   inside RentCast's free tier).
2. Applies the mandatory rules in `config/criteria.json`.
3. Tracks changes in `data/properties.json`: new listings, price changes, homes that
   newly fit the budget, homes that left the market and homes that came back.
4. Looks up the FEMA flood zone at each qualifying home's coordinates.
5. Scores and ranks the homes using `config/scoring.json`.
6. Writes `site/data/leaderboard.json` and publishes the `site/` folder.

If RentCast cannot be reached, the last good leaderboard stays up and the site shows a
warning. A home missing from one update is marked "not seen" and is only removed after
two updates in a row, so one bad pull never empties the list.

## Changing things without touching code

| To change | Edit |
|---|---|
| Price range, bedrooms, minimum size, ZIP codes | `config/criteria.json` |
| Points per category, neighborhood points, size/age/lot tables | `config/scoring.json` |
| Confirm or reject a yard, mark a fence, pin a neighborhood, hide a home | `config/overrides.json` |

Example override, keyed by the street address shown on the site:

    "homes": {
      "123 Example Rd": {"yard_verified": true, "fenced": true, "neighborhood": "Stiles Point"},
      "456 Example Ln": {"exclude": true, "exclude_reason": "Backs onto a busy road"}
    }

Saving a change to any file re-scores the list within a few minutes without using a
RentCast request.

## Phone alerts

When a daily update finds a new qualifying home, a price cut, a home that newly fits the
budget, a home back on the market or a listed home that has gone, it sends one push
message through ntfy.sh. Install the free ntfy app and subscribe to the family's topic
name, which is stored in the repository secret NTFY_TOPIC. Days with no change send nothing.

## Known limits

- RentCast has no photos, descriptions or subdivision names. Named neighborhoods are
  approximate circles defined in `config/scoring.json`; correct any home with an override.
- Yards are scored from total lot size and shown as "unverified" until confirmed with
  an override. Lot size can include marsh.
- The flood zone is taken at the home's map point, not from a survey. Coastal A zones
  are not distinguished from AE. Zone X does not mean no flood risk.
- Favorites, notes and slider settings are stored in each person's own browser.
- Photos appear only for homes found in the realtor's Flexmls digest (`data/digest.json`).

## Running it yourself

    python3 -m unittest discover -s tests
    RENTCAST_API_KEY=... python3 run.py
    python3 run.py --offline        # re-score stored data, no RentCast request

The RentCast key lives in the repository secret `RENTCAST_API_KEY`, never in the code.
