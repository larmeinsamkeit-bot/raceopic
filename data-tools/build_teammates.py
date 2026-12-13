"""Summarise teammate head-to-heads across a season's rounds for the season page.

For each round and team: the qualifying gap from the official classification, compared in the last
session both drivers took part in (Q3, else Q2, else Q1), falling back to the fastest telemetry lap
when the classification is missing; and the race-pace gap (median over laps both ran clean).
Pairs are keyed by the two drivers, so a mid-season driver change starts a new pair. Run: python3 -B data-tools/build_teammates.py dist
"""
import json
from pathlib import Path
from statistics import median
import sys
import seasons

MIN_PAIRED_LAPS = 10


def lap_seconds(text):
    """'1:27.470' -> 87.47; None or '' -> None."""
    if not text:
        return None
    minutes, _, seconds = text.rpartition(":")
    return (int(minutes) * 60 if minutes else 0) + float(seconds)


def official_gap(a, b):
    """Gap in the last qualifying session both drivers set a time in, that session, and the gap
    as a percentage of the second driver's time."""
    for session in ("q3", "q2", "q1"):
        ta, tb = lap_seconds(a.get(session)), lap_seconds(b.get(session))
        if ta is not None and tb is not None:
            return round(ta - tb, 3), session.upper(), round(100 * (ta - tb) / tb, 3)
    return None, None, None


def round_gaps(event, qualifying=None):
    telemetry = event["telemetry"]["laps"]
    teams = {}
    for driver in event["drivers"]:
        teams.setdefault(driver["team"], []).append(driver)
    rows = []
    for team, members in teams.items():
        if len(members) != 2:
            continue
        a, b = sorted(members, key=lambda d: d["code"])
        official = qualifying or {}
        quali, session, quali_pct = (official_gap(official[a["code"]], official[b["code"]])
                                     if a["code"] in official and b["code"] in official else (None, None, None))
        if quali is None:
            best = [min((lap["time"] for lap in telemetry.get(str(d["id"]), [])), default=None) for d in (a, b)]
            if None not in best:
                quali, session = round(best[0] - best[1], 3), "telemetry"
                quali_pct = round(100 * (best[0] - best[1]) / best[1], 3)
        clean = [{lap["lap"]: lap["time"] for lap in d["laps"] if lap["time"] is not None and not lap["excluded"]}
                 for d in (a, b)]
        paired = [clean[0][n] - clean[1][n] for n in clean[0] if n in clean[1]]
        race = round(median(paired), 3) if len(paired) >= MIN_PAIRED_LAPS else None
        # Percentages compare across circuits of different length (the "supertime" idea).
        paired_pct = [100 * (clean[0][n] - clean[1][n]) / clean[1][n] for n in clean[0] if n in clean[1]]
        race_pct = round(median(paired_pct), 3) if len(paired_pct) >= MIN_PAIRED_LAPS else None
        rows.append({"team": team, "drivers": [a["code"], b["code"]], "quali": quali, "quali_session": session,
                     "quali_pct": quali_pct, "race": race, "race_pct": race_pct, "paired_laps": len(paired)})
    return rows


def build(dist, year=None):
    year = year or seasons.current_year(dist)
    season = json.loads(seasons.season_file(dist, year).read_text())
    pairs = {}
    for path in sorted(seasons.lab_dir(dist, year).glob("r*.json")):
        event = json.loads(path.read_text())
        snapshot = season["snapshots"].get(str(event["round"]), {})
        qualifying = {row["code"]: row for row in snapshot.get("results", {}).get("qualifying", []) if row.get("code")}
        for row in round_gaps(event, qualifying):
            key = (row["team"], *row["drivers"])
            pair = pairs.setdefault(key, {"team": row["team"], "drivers": row["drivers"], "rounds": []})
            pair["rounds"].append({"round": event["round"], "name": event["name"], "id": event["id"],
                                   "quali": row["quali"], "quali_session": row["quali_session"],
                                   "quali_pct": row["quali_pct"], "race": row["race"], "race_pct": row["race_pct"],
                                   "paired_laps": row["paired_laps"]})
    result = []
    for pair in pairs.values():
        quali = [r["quali"] for r in pair["rounds"] if r["quali"] is not None]
        race = [r["race"] for r in pair["rounds"] if r["race"] is not None]
        pair["summary"] = {
            "quali_ahead": [sum(g < 0 for g in quali), sum(g > 0 for g in quali)],
            "race_ahead": [sum(g < 0 for g in race), sum(g > 0 for g in race)],
            "quali_median": round(median(quali), 3) if quali else None,
            "quali_pct_median": round(median(q), 3) if (q := [r["quali_pct"] for r in pair["rounds"] if r["quali_pct"] is not None]) else None,
            "race_pct_median": round(median(q), 3) if (q := [r["race_pct"] for r in pair["rounds"] if r["race_pct"] is not None]) else None,
            "race_median": round(median(race), 3) if race else None,
        }
        result.append(pair)
    result.sort(key=lambda p: (-len(p["rounds"]), p["team"]))
    return result


if __name__ == "__main__":
    dist = Path(sys.argv[1] if len(sys.argv) > 1 else "dist")
    year = int(sys.argv[2]) if len(sys.argv) > 2 else seasons.current_year(dist)
    data = build(dist, year)
    seasons.teammates_file(dist, year).write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")) + "\n")
    for pair in data:
        s = pair["summary"]
        print(f"{pair['team']:<22} {'/'.join(pair['drivers']):<8} rounds {len(pair['rounds']):>2}  "
              f"quali {s['quali_ahead'][0]}-{s['quali_ahead'][1]} ({s['quali_median']})  "
              f"race {s['race_ahead'][0]}-{s['race_ahead'][1]} ({s['race_median']})")
