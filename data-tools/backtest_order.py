"""Backtest the compound-order model on every circuit with an earlier edition (2024 onwards).

For each race it rebuilds the forecast from earlier editions plus that weekend's practice, then
compares two ways of ordering compounds: whole-sequence frequencies (the old forecast) and
order_model (start compound x tyre changes, with this season's earlier races). Prints the share of
drivers whose sequence was the most likely one, the mean log probability given to each driver's
actual sequence (floored at 0.001), and the share whose start compound was the most likely one.

    python3 -B data-tools/backtest_order.py --cache /tmp/raceopic-order
"""
import argparse
from collections import Counter
from math import log
from pathlib import Path

import predict_strategy as ps

YEARS = range(2023, 2027)
WEIGHT = .3  # practice weight used by the forecasts


def editions(cache, circuit):
    history = []
    for year in YEARS:
        session = ps.race_session(cache, year, circuit)
        rows = session and ps.strategies(cache, session["session_key"])[0]
        if rows:
            history.append({"year": year, "date": session["date_start"], "session_key": session["session_key"],
                            "laps": ps.race_distance(ps.fetch(cache, "laps", {"session_key": session["session_key"]})),
                            "weight": len(history) + 1, "rows": rows})
    return history


def metrics(sequences, actual):
    best = max(sequences, key=sequences.get)
    return (sum(a == best for a in actual) / len(actual),
            sum(log(max(sequences.get(a, 0), 1e-3)) for a in actual) / len(actual),
            sum(a[0] == best[0] for a in actual) / len(actual))


def main(cache):
    circuits = sorted({s["circuit_short_name"] for year in YEARS[1:]
                       for s in ps.fetch(cache, "sessions", {"year": year, "session_name": "Race"})})
    races = []
    for circuit in circuits:
        history = editions(cache, circuit)
        for i in range(1, len(history)):
            target = history[i]
            earlier = [dict(h, weight=j + 1) for j, h in enumerate(history[:i])]
            old = ps.model(earlier, target["laps"], top=500)
            practice = ps.practice_model(cache, target["year"], circuit, target["laps"], earlier[-1]["session_key"], top=500)
            if practice:
                old = ps.blend(old, practice, WEIGHT, top=500)
            races.append({"circuit": circuit, "year": target["year"], "date": target["date"], "earlier": earlier,
                          "old": old, "actual": [r["sequence"] for r in target["rows"].values()]})
            print(circuit, target["year"], flush=True)
    totals = {"whole sequences": Counter(), "order model": Counter()}
    for race in races:
        season = [r["actual"] for r in races if r["year"] == race["year"] and r["date"] < race["date"]]
        new = ps.order_model(race["earlier"], season, race["old"]["stop_probabilities"], top=500)
        for name, rows in (("whole sequences", race["old"]["top_sequences"]), ("order model", new)):
            sequences = {r["sequence"]: r["probability"] for r in rows}
            for key, value in zip(("hit", "log", "start"), metrics(sequences, race["actual"])):
                totals[name][key] += value / len(races)
    print(f"{len(races)} races")
    for name, t in totals.items():
        print(f"{name:16} most likely right {t['hit']:.3f}  mean log prob {t['log']:.2f}  start compound {t['start']:.3f}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--cache", type=Path, required=True)
    args = parser.parse_args()
    args.cache.mkdir(parents=True, exist_ok=True)
    main(args.cache)
