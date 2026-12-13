"""Which season the site follows, and where each season's files live in dist/.

dist/seasons.json lists the seasons the site has data for and the current one. The current season
moves to a new year a week before that year's first race, so the winter break keeps showing the
season that just ended; refresh.py makes the switch.
"""
from datetime import date, timedelta
import json
from pathlib import Path

MANIFEST = "seasons.json"
FIRST = 2026  # the first season with lab files; earlier years live in dist/past/
SWITCH_BEFORE = timedelta(days=7)


def read_manifest(dist):
    path = Path(dist) / MANIFEST
    if path.exists():
        return json.loads(path.read_text())
    return {"current": FIRST, "seasons": [FIRST]}


def current_year(dist):
    return read_manifest(dist)["current"]


def write_manifest(dist, current, seasons):
    data = {"current": current, "seasons": sorted(set(seasons) | {current}, reverse=True)}
    (Path(dist) / MANIFEST).write_text(json.dumps(data) + "\n")
    return data


def choose_year(current, today, first_race):
    """The season to follow on `today`: a newer year once its first race is a week away or less."""
    if today.year > current and first_race is not None and today >= first_race - SWITCH_BEFORE:
        return today.year
    return current


def season_file(dist, year):
    return Path(dist) / f"season-{year}.json"


def archive_index(dist, year):
    return Path(dist) / f"archive-{year}.json"


def archive_dir(dist, year):
    return Path(dist) / f"season-{year}"


def lab_dir(dist, year):
    return Path(dist) / f"lab-{year}"


def teammates_file(dist, year):
    return Path(dist) / f"teammates-{year}.json"


def parse_date(text):
    return date.fromisoformat(text) if text else None
