"""Unit tests for the pure functions in the data tools. Run: python3 -m unittest discover -s data-tools/tests"""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from build_dataset import distance_along, interp, neutral_periods, solve  # noqa: E402
from build_season_lab import NS, group_by_window, timed  # noqa: E402
import predict_strategy as P  # noqa: E402
from build_teammates import lap_seconds, official_gap, round_gaps  # noqa: E402
from add_weather import lap_weather  # noqa: E402
import refresh  # noqa: E402


def message(time, text, flag=None, scope=None):
    return {"date": f"2025-01-01T00:{time:02d}:00+00:00", "message": text, "flag": flag, "scope": scope}


class Interpolation(unittest.TestCase):
    def test_linear_between_points(self):
        self.assertAlmostEqual(interp([0, 10], [0, 100], 2.5), 25)

    def test_clamps_outside_range(self):
        self.assertEqual(interp([0, 10], [5, 7], -3), 5)
        self.assertEqual(interp([0, 10], [5, 7], 30), 7)

    def test_distance_along_path(self):
        points = [(0, 0, 0), (1, 3, 4), (2, 3, 4)]
        self.assertEqual(distance_along(points), [0, 5, 5])


class LinearSolve(unittest.TestCase):
    def test_two_by_two(self):
        x = solve([[2, 1], [1, 3]], [3, 5])
        self.assertAlmostEqual(x[0], .8)
        self.assertAlmostEqual(x[1], 1.4)

    def test_singular_returns_none(self):
        self.assertIsNone(solve([[1, 2], [2, 4]], [1, 2]))


class NeutralPeriods(unittest.TestCase):
    def test_safety_car_until_green(self):
        periods = neutral_periods([
            message(5, "SAFETY CAR DEPLOYED"),
            message(9, "TRACK CLEAR", flag="CLEAR", scope="Track"),
        ])
        self.assertEqual(len(periods), 1)
        start, end = periods[0]
        self.assertEqual(end - start, 4 * 60)

    def test_sector_clear_does_not_end_neutralisation(self):
        periods = neutral_periods([
            message(5, "VSC DEPLOYED"),
            message(6, "CLEAR IN SECTOR 3", flag="CLEAR", scope="Sector"),
            message(8, "OVERTAKE ENABLED"),
        ])
        self.assertEqual(periods[0][1] - periods[0][0], 3 * 60)

    def test_unfinished_period_runs_to_end(self):
        periods = neutral_periods([message(5, "RED FLAG - RACE SUSPENDED", flag="RED")])
        self.assertEqual(periods[0][1], float("inf"))


class SeasonLab(unittest.TestCase):
    def lap(self, **change):
        lap = {"start_ns": 0, "end_ns": 90 * NS, "lap_time_ns": 90 * NS,
               "s1_ns": 30 * NS, "s2_ns": 30 * NS, "s3_ns": 30 * NS,
               "deleted": False, "pit_in_ns": None, "pit_out_ns": None}
        lap.update(change)
        return lap

    def test_clean_lap_is_timed(self):
        self.assertTrue(timed(self.lap()))

    def test_deleted_or_pit_laps_are_not(self):
        self.assertFalse(timed(self.lap(deleted=True)))
        self.assertFalse(timed(self.lap(pit_in_ns=80 * NS)))

    def test_sectors_must_add_up(self):
        self.assertFalse(timed(self.lap(s3_ns=20 * NS)))

    def test_windows_hold_at_most_six_drivers(self):
        laps = [{"driver": str(d), "start_ns": d * NS, "end_ns": d * NS + 90 * NS} for d in range(9)]
        groups = list(group_by_window(laps))
        self.assertEqual([len(g) for g in groups], [6, 3])


class Forecast(unittest.TestCase):
    rows = {1: {"stops": 1, "sequence": "M-H", "first_stop": 20},
            2: {"stops": 1, "sequence": "M-H", "first_stop": 22},
            3: {"stops": 2, "sequence": "M-H-H", "first_stop": 12}}

    def test_race_conditions(self):
        dry = {1: {"sequence": "M-H"}, 2: {"sequence": "H-M"}}
        mixed = {1: {"sequence": "I-M"}, 2: {"sequence": "H-M"}}
        wet = {1: {"sequence": "I-I"}, 2: {"sequence": "W-I"}}
        self.assertEqual([P.race_conditions(r) for r in (dry, mixed, wet)], ["dry", "mixed", "wet"])

    def test_weighted_quantile(self):
        pairs = [(1, 1), (2, 1), (3, 2)]
        self.assertEqual(P.weighted_quantile(pairs, .5), 2)
        self.assertEqual(P.weighted_quantile(pairs, .9), 3)

    def test_history_model_frequencies(self):
        history = [{"weight": 1, "laps": 50, "rows": self.rows}]
        p = P.model(history, 50)
        self.assertEqual(p["most_likely_stops"], 1)
        self.assertAlmostEqual(p["stop_probabilities"]["1"], .667, places=3)
        self.assertEqual(p["top_sequences"][0]["sequence"], "M-H")

    def test_perfect_forecast_scores_perfectly(self):
        prediction = {"most_likely_stops": 1, "stop_probabilities": {"1": 1.},
                      "top_sequences": [{"sequence": "M-H", "probability": 1.}],
                      "first_stop_window": {"from": 20, "median": 21, "to": 22}}
        result = P.score(prediction, {k: v for k, v in self.rows.items() if k != 3})
        self.assertEqual(result["stop_count_hit_rate"], 1)
        self.assertEqual(result["top_sequence_hit_rate"], 1)
        self.assertEqual(result["first_stop_in_window"], 1)
        self.assertEqual(result["stop_count_brier"], 0)

    def test_simulation_prefers_fewer_stops_when_tyres_do_not_wear(self):
        pace = {c: {"offset": 0., "slope": .001} for c in P.COMPOUNDS}
        plans = P.simulate(50, pace, 21., P.TYRE_LIFE)
        prediction = P.plans_to_prediction(plans, 50)
        self.assertGreater(prediction["stop_probabilities"]["1"], .9)

    def test_simulation_adds_a_stop_when_tyres_wear_fast(self):
        pace = {c: {"offset": 0., "slope": .2} for c in P.COMPOUNDS}
        plans = P.simulate(50, pace, 21., P.TYRE_LIFE)
        prediction = P.plans_to_prediction(plans, 50)
        self.assertGreater(prediction["stop_probabilities"]["2"], .5)

    def test_every_plan_uses_two_compounds_and_respects_tyre_life(self):
        pace = {c: {"offset": 0., "slope": .05} for c in P.COMPOUNDS}
        for sequence, stops, _ in P.simulate(50, pace, 21., P.TYRE_LIFE):
            self.assertGreaterEqual(len(set(sequence)), 2)
            edges = [0, *stops, 50]
            for compound, a, b in zip(sequence, edges, edges[1:]):
                self.assertLessEqual(b - a, P.TYRE_LIFE[compound])

    def test_blend_keeps_probabilities_normalised(self):
        history = P.model([{"weight": 1, "laps": 50, "rows": self.rows}], 50)
        pace = {c: {"offset": 0., "slope": .001} for c in P.COMPOUNDS}
        practice = P.plans_to_prediction(P.simulate(50, pace, 21., P.TYRE_LIFE), 50)
        mixed = P.blend(history, practice, .3)
        self.assertAlmostEqual(sum(mixed["stop_probabilities"].values()), 1, places=2)

    def test_implausible_race_fit_offsets_are_rejected(self):
        # Qatar 2025's soft fit: 38 laps extrapolated to "239 s a lap faster than the hard".
        self.assertFalse(P.plausible_offset("SOFT", {"offset": -238.8, "slope": -2.5, "laps": 38}, 0.))
        self.assertFalse(P.plausible_offset("MEDIUM", {"offset": -23.6, "slope": -.1, "laps": 587}, 0.))
        self.assertFalse(P.plausible_offset("SOFT", {"offset": -.6, "slope": .1, "laps": 40}, 0.))
        self.assertTrue(P.plausible_offset("SOFT", {"offset": -.7, "slope": .1, "laps": 240}, 0.))
        self.assertTrue(P.plausible_offset("MEDIUM", {"offset": -.35, "slope": .05, "laps": 400}, 0.))

    def test_race_distance_ignores_a_stray_lap(self):
        laps = [{"driver_number": d, "lap_number": n} for d, last in ((1, 57), (12, 58), (16, 57), (44, 56))
                for n in range(1, last + 1)]
        self.assertEqual(P.race_distance(laps), 57)

    def test_archive_strategies_split_stints_at_out_laps(self):
        import build_season_lab
        season = {"events": [{"slug": "x", "sessions": [{"kind": "race", "slug": "race"}]}]}

        def lap(driver, n, compound, out=False):
            return {"driver": str(driver), "lap": n, "compound": compound, "pit_out_ns": 1 if out else None}
        laps = ([lap(1, n, "SOFT" if n <= 20 else "MEDIUM", out=n == 21) for n in range(1, 51)]
                + [lap(2, n, None if n == 5 else "MEDIUM" if n <= 30 else "HARD", out=n == 31) for n in range(1, 51)]
                + [lap(4, n, "HARD") for n in range(1, 51)]
                + [lap(3, n, "SOFT") for n in range(1, 11)])  # retired: not counted
        routes = {"/seasons/2026": season, "/sessions/2026/x/race/laps": laps}
        original = build_season_lab.get
        build_season_lab.get = lambda cache, route, **_: routes[route]
        try:
            rows, total = P.archive_strategies(None, 2026, "x")
        finally:
            build_season_lab.get = original
        self.assertEqual(total, 50)
        self.assertEqual(rows[1], {"stops": 1, "sequence": "S-M", "first_stop": 20, "laps": 50})
        self.assertEqual(rows[2]["sequence"], "M-H")  # one unlabelled lap does not hide the compound
        self.assertNotIn(3, rows)

    def test_degradation_is_fuel_corrected(self):
        # Lap times flat on fuel-corrected terms: raw times fall by the fuel gain each lap.
        laps = [(age, 10 + age, 90 - P.FUEL_PER_LAP * age) for age in range(8)]
        result = P.degradation_from_runs([{"compound": "MEDIUM", "laps": laps}])
        self.assertAlmostEqual(result["MEDIUM"]["slope"], 0, places=6)


class CompoundOrder(unittest.TestCase):
    @staticmethod
    def race(weight, *sequences):
        return {"weight": weight, "rows": {i: {"sequence": seq} for i, seq in enumerate(sequences)}}

    def test_unseen_sequences_get_probability_and_stop_counts_are_kept(self):
        history = [self.race(1, "M-H", "M-H", "H-M"), self.race(2, "M-H", "M-H-H")]
        top = P.order_model(history, [], {"1": .75, "2": .25}, top=500)
        probs = {r["sequence"]: r["probability"] for r in top}
        self.assertEqual(top[0]["sequence"], "M-H")
        self.assertGreater(probs["S-H"], 0)                 # never run here, still possible
        self.assertNotIn("M-M", probs)                      # dry races need two compounds
        one_stop = sum(v for k, v in probs.items() if k.count("-") == 1)
        self.assertAlmostEqual(one_stop, .75, places=2)

    def test_this_season_moves_the_start_compound(self):
        history = [self.race(1, "M-H", "M-H", "M-H")]
        season = [["S-M"] * 18, ["S-M"] * 18, ["S-H"] * 18]
        without = P.order_model(history, [], {"1": 1.})[0]["sequence"]
        with_season = P.order_model(history, season, {"1": 1.})[0]["sequence"]
        self.assertEqual(without, "M-H")
        self.assertTrue(with_season.startswith("S"))

    def test_season_sequences_read_only_earlier_archived_races(self):
        import json
        import tempfile
        with tempfile.TemporaryDirectory() as folder:
            dist = Path(folder)
            (dist / "season-2027").mkdir()
            (dist / "archive-2027.json").write_text(json.dumps([{"key": 1, "date": "2027-03-07"},
                                                                {"key": 2, "date": "2027-03-14"}]))
            laps = [{"driver_number": d, "lap_number": n} for d in (1, 2, 3) for n in range(1, 11)]
            stints = [{"driver_number": d, "stint_number": i + 1, "lap_start": a, "lap_end": b, "compound": c}
                      for d in (1, 2, 3) for i, (a, b, c) in enumerate(((1, 4, "SOFT"), (5, 10, "HARD")))]
            for key in (1, 2):
                (dist / "season-2027" / f"{key}.json").write_text(json.dumps({"laps": laps, "stints": stints}))
            self.assertEqual(P.season_sequences(dist, 2027, "2027-03-14T13:00:00+00:00"), [["S-H"] * 3])
            self.assertEqual(P.season_sequences(dist, 2026, "2027-03-14T13:00:00+00:00"), [])


class Teammates(unittest.TestCase):
    @staticmethod
    def driver(number, code, team, times, excluded=()):
        return {"id": number, "code": code, "team": team,
                "laps": [{"lap": n, "time": t, "excluded": "pit" if n in excluded else None} for n, t in enumerate(times, 1)]}

    def test_gaps_for_a_pair(self):
        a = self.driver(1, "AAA", "Team", [90.0] * 12)
        b = self.driver(2, "BBB", "Team", [90.3] * 12, excluded={5})
        event = {"drivers": [b, a], "telemetry": {"laps": {"1": [{"time": 80.1}, {"time": 80.0}], "2": [{"time": 80.2}]}}}
        row = round_gaps(event)[0]
        self.assertEqual(row["drivers"], ["AAA", "BBB"])
        self.assertAlmostEqual(row["quali"], -.2)
        self.assertAlmostEqual(row["race"], -.3)
        self.assertEqual(row["paired_laps"], 11)

    def test_too_few_paired_laps_gives_no_race_gap(self):
        event = {"drivers": [self.driver(1, "AAA", "Team", [90.0] * 5), self.driver(2, "BBB", "Team", [90.3] * 5)],
                 "telemetry": {"laps": {}}}
        row = round_gaps(event)[0]
        self.assertIsNone(row["race"])
        self.assertIsNone(row["quali"])

    def test_official_gap_uses_last_shared_session(self):
        a = {"q1": "1:30.000", "q2": "1:29.500", "q3": "1:29.000"}
        b = {"q1": "1:30.200", "q2": "1:29.300", "q3": None}
        self.assertEqual(official_gap(a, b)[:2], (.2, "Q2"))
        self.assertAlmostEqual(official_gap(a, b)[2], 100 * .2 / 89.3, places=3)
        self.assertEqual(lap_seconds("1:27.470"), 87.47)
        self.assertIsNone(lap_seconds(""))

    def test_official_times_win_over_telemetry(self):
        a = self.driver(1, "AAA", "Team", [90.0] * 12)
        b = self.driver(2, "BBB", "Team", [90.3] * 12)
        event = {"drivers": [a, b], "telemetry": {"laps": {"1": [{"time": 80.0}], "2": [{"time": 80.5}]}}}
        official = {"AAA": {"q1": "1:20.400"}, "BBB": {"q1": "1:20.300"}}
        row = round_gaps(event, official)[0]
        self.assertAlmostEqual(row["quali"], .1)
        self.assertEqual(row["quali_session"], "Q1")

    def test_teams_without_two_drivers_are_skipped(self):
        event = {"drivers": [self.driver(1, "AAA", "Solo", [90.0] * 12)], "telemetry": {"laps": {}}}
        self.assertEqual(round_gaps(event), [])


class Weather(unittest.TestCase):
    def test_each_lap_takes_the_nearest_sample(self):
        laps = [{"lap_number": 1, "date_start": "2025-01-01T12:00:00+00:00"},
                {"lap_number": 1, "date_start": "2025-01-01T12:00:10+00:00"},
                {"lap_number": 2, "date_start": "2025-01-01T12:01:40+00:00"}]
        weather = [{"date": "2025-01-01T11:59:00+00:00", "track_temperature": 30, "air_temperature": 20, "rainfall": 0},
                   {"date": "2025-01-01T12:02:00+00:00", "track_temperature": 28, "air_temperature": 19, "rainfall": 1}]
        rows = lap_weather(laps, weather)
        self.assertEqual([r["track"] for r in rows], [30, 28])
        self.assertEqual([r["rain"] for r in rows], [False, True])

    def test_no_weather_gives_nothing(self):
        self.assertEqual(lap_weather([{"lap_number": 1, "date_start": "2025-01-01T12:00:00+00:00"}], []), [])


class Refresh(unittest.TestCase):
    def test_timestamp_only_change_is_undone(self):
        import json
        import tempfile
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "season.json"
            before = json.dumps({"updated": "a", "rounds": [1]})
            path.write_text(json.dumps({"updated": "b", "rounds": [1]}))
            refresh.keep_timestamp_if_unchanged(path, before)
            self.assertEqual(path.read_text(), before)
            path.write_text(json.dumps({"updated": "b", "rounds": [1, 2]}))
            refresh.keep_timestamp_if_unchanged(path, before)
            self.assertIn("[1, 2]", path.read_text())

    def test_plan_finds_new_rounds_and_due_forecasts(self):
        import json
        import tempfile
        from datetime import datetime, timezone
        with tempfile.TemporaryDirectory() as folder:
            dist = Path(folder)
            (dist / "lab-2026").mkdir()
            (dist / "predictions").mkdir()
            (dist / "season-2026.json").write_text(json.dumps({"snapshots": {"1": {}, "2": {}, "3": {}}}))
            (dist / "lab-2026" / "r01.json").write_text("{}")
            race = lambda start, result: json.dumps({"race": {"date_start": start}, "result": result})
            (dist / "predictions" / "done.json").write_text(race("2026-01-01T12:00:00+00:00", None))
            (dist / "predictions" / "scored.json").write_text(race("2026-01-01T12:00:00+00:00", {"x": 1}))
            (dist / "predictions" / "soon.json").write_text(race("2026-01-02T11:00:00+00:00", None))
            (dist / "predictions" / "index.json").write_text("[]")
            self.assertEqual(refresh.missing_rounds(dist, 2026), [2, 3])
            self.assertEqual(refresh.missing_rounds(dist, 2027), [])  # no 2027 data yet
            now = datetime(2026, 1, 2, 12, tzinfo=timezone.utc)
            self.assertEqual([p.name for p in refresh.forecasts_to_score(dist, now)], ["done.json"])


class AutomaticForecasts(unittest.TestCase):
    def test_slug_matches_existing_forecast_files(self):
        self.assertEqual(refresh.slug("Abu Dhabi Grand Prix"), "abu-dhabi")
        self.assertEqual(refresh.slug("Las Vegas Grand Prix"), "las-vegas")
        self.assertEqual(refresh.slug("São Paulo Grand Prix"), "sao-paulo")

    def test_races_in_the_next_days_are_forecast_unless_written_by_hand(self):
        import json
        import tempfile
        from datetime import datetime, timezone
        with tempfile.TemporaryDirectory() as folder:
            dist = Path(folder)
            (dist / "predictions").mkdir()
            race = lambda n, name, day: {"round": n, "name": name, "date": day, "time": "13:00:00Z"}
            (dist / "season-2027.json").write_text(json.dumps({"rounds": [
                race(1, "Past Grand Prix", "2027-03-07"), race(2, "Next Grand Prix", "2027-03-14"),
                race(3, "Manual Grand Prix", "2027-03-15"), race(4, "Later Grand Prix", "2027-03-28")]}))
            (dist / "predictions" / "2027-manual.json").write_text(json.dumps({"automatic": False}))
            now = datetime(2027, 3, 12, 9, tzinfo=timezone.utc)
            due = refresh.races_to_forecast(dist, 2027, now)
            self.assertEqual([(r["round"], p.name) for r, p in due], [(2, "2027-next.json")])
            # Inside the last hour before the start, nothing is rewritten.
            late = datetime(2027, 3, 14, 12, 30, tzinfo=timezone.utc)
            self.assertEqual(refresh.races_to_forecast(dist, 2027, late), [])

    def test_forecast_is_rewritten_only_after_a_new_practice_session(self):
        import json
        import tempfile
        with tempfile.TemporaryDirectory() as folder:
            output = Path(folder) / "f.json"
            self.assertTrue(refresh.needs_forecast(output, {"sessions_run": []}))
            output.write_text(json.dumps({"practice_status": {"sessions_run": ["Practice 1"]}}))
            self.assertFalse(refresh.needs_forecast(output, {"sessions_run": ["Practice 1"]}))
            self.assertTrue(refresh.needs_forecast(output, {"sessions_run": ["Practice 1", "Practice 2"]}))


class Seasons(unittest.TestCase):
    def test_new_year_takes_over_a_week_before_its_first_race(self):
        from datetime import date
        import seasons
        first = date(2027, 3, 14)
        self.assertEqual(seasons.choose_year(2026, date(2026, 12, 20), first), 2026)
        self.assertEqual(seasons.choose_year(2026, date(2027, 2, 1), first), 2026)   # winter break
        self.assertEqual(seasons.choose_year(2026, date(2027, 3, 7), first), 2027)   # race week
        self.assertEqual(seasons.choose_year(2026, date(2027, 3, 7), None), 2026)    # no calendar yet
        self.assertEqual(seasons.choose_year(2027, date(2027, 6, 1), first), 2027)

    def test_switch_keeps_earlier_seasons_in_the_manifest(self):
        import json
        import tempfile
        from datetime import date
        with tempfile.TemporaryDirectory() as folder:
            dist = Path(folder)
            (dist / "seasons.json").write_text(json.dumps({"current": 2026, "seasons": [2026]}))
            original = refresh.first_race
            refresh.first_race = lambda year: date(year, 3, 14)
            try:
                self.assertEqual(refresh.follow_season(dist, date(2027, 1, 10), dry_run=False), 2026)
                self.assertEqual(refresh.follow_season(dist, date(2027, 3, 10), dry_run=False), 2027)
            finally:
                refresh.first_race = original
            self.assertEqual(json.loads((dist / "seasons.json").read_text()), {"current": 2027, "seasons": [2027, 2026]})


class ClassicsTest(unittest.TestCase):
    """F1Archive race payloads become the OpenF1-shaped source build() reads."""

    def payloads(self):
        def lap(driver, number, time, start, out=False, sectors=True, finished=True):
            return {"driver": driver, "lap": number, "lap_time_ns": time, "start_ns": start,
                    "end_ns": start + 90 * NS if finished else start + 20 * NS,
                    "s1_ns": 30 * NS if sectors else None, "s2_ns": 30 * NS if sectors else None,
                    "s3_ns": 30 * NS if sectors and finished else None,
                    "pit_in_ns": None, "pit_out_ns": start if out else None, "compound": "HARD" if out else "MEDIUM",
                    "tyre_age": 1 if out else number + 2}
        base = 1000 * NS
        laps = [lap("1", 1, 90 * NS, base), lap("1", 2, None, base + 90 * NS), lap("1", 3, 90 * NS, base + 180 * NS, out=True),
                lap("1", 4, None, base + 270 * NS, finished=False),
                lap("44", 1, 91 * NS, base), lap("44", 2, 90 * NS, base + 91 * NS)]
        season = {"events": [{"slug": "abu-dhabi", "round": 22, "location": "Yas Island", "sessions": [
            {"kind": "race", "slug": "race", "key": "2021-abu-dhabi-race", "start_utc": "2021-12-12T13:00:00Z"},
            {"kind": "qualifying", "slug": "qualifying", "key": "2021-abu-dhabi-qualifying"}]}]}
        return {
            "/seasons/2021": season,
            "/sessions/2021/abu-dhabi/race/laps": laps,
            "/sessions/2021/abu-dhabi/race/drivers": [
                {"number": "1", "abbreviation": "AAA", "full_name": "Ann AARON", "team_name": "T", "team_colour": "#0600EF"},
                {"number": "44", "abbreviation": "BBB", "full_name": "Ben BAKER", "team_name": "U", "team_colour": "00D2BE"}],
            "/sessions/2021/abu-dhabi/race/pit-stops": [{"driver_number": "1", "lap": 2, "duration_ns": 22 * NS}],
            "/sessions/2021/abu-dhabi/race/race-control": [{"ts_ns": base, "message": "GREEN LIGHT - PIT EXIT OPEN", "flag": "GREEN"}],
            "/sessions/2021/abu-dhabi/race/weather": [{"ts_ns": base, "air_temp_c": 25, "track_temp_c": 30, "rainfall": False}],
            "/sessions/2021/abu-dhabi/race/results": [],
        }

    def test_source_from_archive(self):
        import build_classics
        data = self.payloads()
        original = build_classics.get
        build_classics.get = lambda cache, route, **params: data[route]
        try:
            source, quali_route, weather, _, _ = build_classics.source_from_archive(None, 2021, "abu-dhabi")
        finally:
            build_classics.get = original
        laps = {(r["driver_number"], r["lap_number"]): r for r in source["laps"]}
        # A completed lap without a lap time takes end - start; an unfinished lap stays empty.
        self.assertEqual(laps[(1, 2)]["lap_duration"], 90.0)
        self.assertIsNone(laps[(1, 4)]["lap_duration"])
        self.assertTrue(laps[(1, 3)]["is_pit_out_lap"])
        stints = [(s["stint_number"], s["compound"], s["lap_start"], s["lap_end"], s["tyre_age_at_start"])
                  for s in source["stints"] if s["driver_number"] == 1]
        self.assertEqual(stints, [(1, "MEDIUM", 1, 2, 2), (2, "HARD", 3, 4, 0)])
        self.assertEqual(source["pit"], [{"driver_number": 1, "lap_number": 2, "pit_duration": 22.0}])
        roster = {d["driver_number"]: d for d in source["drivers"]}
        self.assertEqual((roster[1]["full_name"], roster[1]["last_name"], roster[1]["team_colour"]), ("Ann Aaron", "Aaron", "0600EF"))
        self.assertEqual(source["race"]["circuit_short_name"], "Yas Island")
        self.assertEqual(quali_route, "/sessions/2021/abu-dhabi/qualifying")
        self.assertEqual(weather[0], {"lap": 1, "track": 30, "air": 25, "rain": False})
        # Race-control and lap times share one clock, so neutral periods line up with laps.
        self.assertEqual(laps[(1, 1)]["date_start"][:19], source["race_control"][0]["date"][:19])

    def test_red_flag_restart(self):
        from build_classics import restart_signals
        messages = [{"ts_ns": 100 * NS, "message": "RED FLAG", "flag": "RED"},
                    {"ts_ns": 900 * NS, "message": "RACE WILL RESUME AT 15:56 - STANDING START"},
                    {"ts_ns": 1000 * NS, "message": "SAFETY CAR WILL ENTER PITS: STANDING START"}]
        laps = [{"start_ns": 50 * NS, "end_ns": 1005 * NS}, {"start_ns": 1010 * NS, "end_ns": 1150 * NS},
                {"start_ns": 1011 * NS, "end_ns": 1152 * NS}, {"start_ns": 1150 * NS, "end_ns": 1240 * NS}]
        added = [m for m in restart_signals(messages, laps) if m.get("category") == "Synthetic"]
        # Green once the first car completes the restart lap that starts after the last start message.
        self.assertEqual([(m["ts_ns"] // NS, m["message"]) for m in added], [(1150, "SESSION STARTED"), (1150, "STANDING START")])
        dated = [{"date": f"2000-01-01T00:{m['ts_ns'] // NS // 60:02d}:{m['ts_ns'] // NS % 60:02d}+00:00", **m}
                 for m in restart_signals(messages, laps)]
        start, end = neutral_periods(dated)[0]
        self.assertEqual(end - start, 1050)


if __name__ == "__main__":
    unittest.main()
