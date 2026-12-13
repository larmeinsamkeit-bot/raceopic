"""Refresh every data snapshot the site uses after a race weekend, in order.

0. Pick the season to follow (seasons.json): a new year takes over a week before its first race.
1. Calendar, standings, classifications and race archives (pull_season.py all).
2. Lab files for completed rounds that do not have one yet (build_season_lab.py <rounds>).
3. Per-lap weather on every race file (add_weather.py).
4. Teammate head-to-heads (build_teammates.py).
5. Score forecasts whose race has finished and is not scored yet (predict_strategy.py evaluate);
   a race whose data is not published yet is skipped and tried again next time.
6. Forecast each race in the next few days (predict_strategy.py predict --automatic): once before
   practice, then again after every practice session that adds data, until an hour before the start.
   Forecasts written by hand (no "automatic" flag) are left alone.

    python3 -B data-tools/refresh.py --cache /tmp/raceopic-refresh [--dry-run]
"""
import argparse
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import re
import subprocess
import sys
import unicodedata

import seasons

TOOLS = Path(__file__).resolve().parent
SCORE_AFTER = timedelta(hours=3)  # race start + this before trying to score a forecast
FORECAST_AHEAD = timedelta(days=4)   # first forecast once the race is this close
FORECAST_CUTOFF = timedelta(hours=1)  # no rewrites in the last hour before lights out


def run(step, *args, dry_run=False, required=True):
    command = [sys.executable, "-B", str(TOOLS / step), *map(str, args)]
    print("$", " ".join(command[2:]), flush=True)
    if dry_run:
        return True
    result = subprocess.run(command)
    if result.returncode and required:
        raise SystemExit(f"{step} failed with exit code {result.returncode}")
    return result.returncode == 0


def missing_rounds(dist, year):
    path = seasons.season_file(dist, year)
    if not path.exists():
        return []
    season = json.loads(path.read_text())
    done = {int(r) for r in season["snapshots"]}
    have = {int(p.stem[1:]) for p in seasons.lab_dir(dist, year).glob("r*.json")}
    return sorted(done - have)


def forecasts_to_score(dist, now):
    due = []
    for path in sorted((dist / "predictions").glob("*.json")):
        if path.name == "index.json":
            continue
        forecast = json.loads(path.read_text())
        start = forecast["race"].get("date_start")
        if forecast.get("result") is None and start and datetime.fromisoformat(start) + SCORE_AFTER < now:
            due.append(path)
    return due


def slug(name):
    """File name part for a Grand Prix: "São Paulo Grand Prix" -> "sao-paulo"."""
    plain = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", "-", plain.replace("grand prix", "")).strip("-")


def race_start(race):
    return datetime.fromisoformat(f"{race['date']}T{(race.get('time') or '12:00:00Z').replace('Z', '+00:00')}")


def races_to_forecast(dist, year, now):
    """[(race, forecast path)] for races starting within FORECAST_AHEAD, up to FORECAST_CUTOFF before
    the start, whose forecast is missing or was made by this job."""
    path = seasons.season_file(dist, year)
    if not path.exists():
        return []
    due = []
    for race in json.loads(path.read_text())["rounds"]:
        start = race_start(race)
        if not now + FORECAST_CUTOFF < start <= now + FORECAST_AHEAD:
            continue
        output = dist / "predictions" / f"{year}-{slug(race['name'])}.json"
        if output.exists() and not json.loads(output.read_text()).get("automatic"):
            continue
        due.append((race, output))
    return due


def openf1_circuit(cache, year, start):
    """OpenF1 circuit_short_name of the race starting at `start`, or None when it is not listed."""
    from pull_openf1 import fetch
    folder = cache / f"calendar-{year}"
    folder.mkdir(parents=True, exist_ok=True)
    races = fetch(folder, "sessions", {"year": year, "session_name": "Race"})
    near = [r for r in races if abs(datetime.fromisoformat(r["date_start"]) - start) <= timedelta(days=1)]
    return near[0]["circuit_short_name"] if near else None


def needs_forecast(output, status):
    """A forecast is rewritten only when practice has run a session the last one did not see."""
    if not output.exists():
        return True
    seen = (json.loads(output.read_text()).get("practice_status") or {}).get("sessions_run", [])
    return status["sessions_run"] != seen


def make_forecasts(dist, cache, year, now, dry_run):
    import predict_strategy
    for race, output in races_to_forecast(dist, year, now):
        start = race_start(race)
        if dry_run:
            print(f"would forecast {race['name']} into {output.name} if practice has new data")
            continue
        try:
            circuit = openf1_circuit(cache / "predict", year, start)
        except Exception as error:
            print(f"{race['name']}: OpenF1 calendar unavailable ({error})")
            continue
        if circuit is None:
            print(f"{race['name']}: not listed on OpenF1 yet")
            continue
        status = predict_strategy.practice_status(cache / "predict", year, circuit)
        if not needs_forecast(output, status):
            print(f"{output.name}: up to date ({', '.join(status['sessions_run']) or 'before practice'})")
            continue
        run("predict_strategy.py", "predict", "--automatic", "--circuit", circuit, "--year", year,
            "--race-start", start.isoformat(), "--cache", cache / "predict", "--output", output,
            dry_run=dry_run, required=False)


def keep_timestamp_if_unchanged(path, before):
    """pull_season.py stamps "updated" on every run; undo that when nothing else changed,
    so a frequent schedule does not churn the data with empty commits."""
    if before is None or not path.exists():
        return
    after = json.loads(path.read_text())
    old = json.loads(before)
    if {k: v for k, v in after.items() if k != "updated"} == {k: v for k, v in old.items() if k != "updated"}:
        path.write_text(before)


def first_race(year):
    """Date of the year's first Grand Prix on Jolpica, or None when its calendar is not out yet."""
    import pull_season
    pull_season.YEAR = year
    try:
        races = pull_season.read_jolpica("")["RaceTable"]["Races"]
    except Exception as error:  # an unpublished season or a network failure both mean "not yet"
        print(f"{year} calendar unavailable: {error}")
        return None
    return min((seasons.parse_date(r["date"]) for r in races), default=None)


def follow_season(dist, today, dry_run):
    manifest = seasons.read_manifest(dist)
    current = manifest["current"]
    year = current
    if today.year > current:
        year = seasons.choose_year(current, today, first_race(today.year))
    if year != current:
        print(f"switching the site from {current} to {year}")
        if not dry_run:
            seasons.write_manifest(dist, year, manifest["seasons"])
    return year


def main(dist, cache, dry_run, today=None):
    year = follow_season(dist, today or datetime.now(timezone.utc).date(), dry_run)
    print("season:", year)
    season_path = seasons.season_file(dist, year)
    before = season_path.read_text() if season_path.exists() else None
    run("pull_season.py", "--cache", cache / "season", "--output", dist, "--year", year, "all", dry_run=dry_run)
    if not dry_run:
        keep_timestamp_if_unchanged(season_path, before)
    rounds = missing_rounds(dist, year)
    print("new rounds for the lab:", rounds or "none")
    if rounds:
        run("build_season_lab.py", "--cache", cache / "lab", "--dist", dist, "--year", year, *rounds, dry_run=dry_run)
    run("add_weather.py", "--dist", dist, "--cache", cache / "weather", dry_run=dry_run)
    run("build_teammates.py", dist, year, dry_run=dry_run)
    for path in forecasts_to_score(dist, datetime.now(timezone.utc)):
        ok = run("predict_strategy.py", "evaluate", "--cache", cache / "predict", "--output", path,
                 dry_run=dry_run, required=False)
        print(f"{path.name}: {'scored' if ok else 'not scored yet (race data not published?)'}")
    make_forecasts(dist, cache, year, datetime.now(timezone.utc), dry_run)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--dist", type=Path, default=Path("dist"))
    parser.add_argument("--cache", type=Path, required=True)
    parser.add_argument("--dry-run", action="store_true", help="print the plan without fetching or writing")
    args = parser.parse_args()
    args.cache.mkdir(parents=True, exist_ok=True)
    main(args.dist, args.cache, args.dry_run)
