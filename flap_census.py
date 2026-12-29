#!/usr/bin/env python3
"""Count X -> UNREACHABLE -> X flaps in the observation series.

Why this exists
---------------
A failed fetch can only ever move a host toward UNREACHABLE, never toward OK. That makes
transport failure a ONE-DIRECTIONAL error on any single row. A host that reads X on Monday,
UNREACHABLE on Tuesday and X again on Wednesday shows no change between the two answers it gave,
yet a naive day-over-day diff mints TWO transitions from it, one into UNREACHABLE and one back
out, landing in two different published windows.

Dropping every transition that touches UNREACHABLE is not free either. When a host reads X, goes
unreachable and comes back as Y, that drops a real difference between two answers. An earlier
version of this note said a transport failure can never hide a transition. That was wrong, and
the "gaps" block in the output counts the cases.

What this can and cannot tell you
---------------------------------
The X -> UNREACHABLE -> X pattern is equally consistent with two causes:

  (a) the prober transiently failed, and
  (b) the host was genuinely down at the instant of the probe and up either side of it.

THIS SCRIPT CANNOT DISTINGUISH THEM, and does not try. The correction it supports does not
depend on the cause: under either reading the host holds the same verdict on both sides of
the gap, so counting the pair as two state changes is wrong either way. Cause matters for
whose fault it is; it does not matter for whether the transition is real.

The count is a LOWER BOUND on the false transitions in the series. Not detected:
  - a gap two or more days wide (X -> UN -> UN -> X)
  - a flap on the first or last day of the series, which has no bracketing day
  - a flap that straddles a genuine state change (X -> UN -> Y)

Reproduce:  python flap_census.py           (writes flap_census.json)
"""
from __future__ import annotations

import glob
import json
import os
from collections import Counter

HERE = os.path.dirname(os.path.abspath(__file__))
SNAPSHOTS = os.path.join(HERE, "snapshots")


def load_series() -> dict[str, dict[str, str]]:
    """{date: {host: verdict}} for every snapshot that carries an observation."""
    series = {}
    for path in sorted(glob.glob(os.path.join(SNAPSHOTS, "2026-*"))):
        obs = os.path.join(path, "observation.json")
        if not os.path.isfile(obs):
            continue
        with open(obs, encoding="utf-8") as fh:
            doc = json.load(fh)
        series[os.path.basename(path)] = {
            r["host"]: r["verdict"] for r in doc.get("observations", [])
        }
    return series


def find_flaps(series: dict[str, dict[str, str]]) -> list[dict]:
    """Every host that read UNREACHABLE on day D and the SAME other verdict on D-1 and D+1."""
    days = sorted(series)
    flaps = []
    for i in range(1, len(days) - 1):
        prev, day, nxt = days[i - 1], days[i], days[i + 1]
        for host, verdict in series[day].items():
            if verdict != "UNREACHABLE":
                continue
            before = series[prev].get(host)
            after = series[nxt].get(host)
            if before is None or after is None:
                continue  # host not in the cohort on both sides; cannot judge
            if before == "UNREACHABLE" or before != after:
                continue
            flaps.append({"date": day, "host": host, "verdict": before,
                          "window_in": f"{prev}->{day}", "window_out": f"{day}->{nxt}"})
    return flaps


def find_gaps(series: dict[str, dict[str, str]]) -> list[dict]:
    """Every unbroken run of UNREACHABLE days per host, with the verdict on either side.

    `before` or `after` is None when there is no row on that side: the series starts or ends, or
    the host is not in that day's cohort. None means not observed, never "unchanged".
    """
    days = sorted(series)
    gaps = []
    for host in sorted({h for rows in series.values() for h in rows}):
        run = 0
        for i in range(len(days) + 1):
            verdict = series[days[i]].get(host) if i < len(days) else None
            if verdict == "UNREACHABLE":
                run += 1
                continue
            if run:
                start = i - run
                before = series[days[start - 1]].get(host) if start else None
                gaps.append({"host": host, "first": days[start], "last": days[i - 1],
                             "days": run, "before": before, "after": verdict})
            run = 0
    return gaps


def summarise_gaps(gaps: list[dict]) -> dict:
    """Sort the gaps by what was seen on either side. The transitions sum to every recorded
    transition that touches UNREACHABLE."""
    def kind(g: dict) -> str:
        if g["before"] is None or g["after"] is None:
            return ("never_seen_answering" if g["before"] is g["after"] else
                    "start_not_seen" if g["before"] is None else "end_not_seen")
        side = "same_verdict" if g["before"] == g["after"] else "different_verdict"
        return ("one_day_" if g["days"] == 1 else "multi_day_") + side

    out = {}
    for name in ("one_day_same_verdict", "multi_day_same_verdict", "one_day_different_verdict",
                 "multi_day_different_verdict", "start_not_seen", "end_not_seen",
                 "never_seen_answering"):
        rows = [g for g in gaps if kind(g) == name]
        out[name] = {"gaps": len(rows), "host_days": sum(g["days"] for g in rows),
                     "transitions": sum((g["before"] is not None) + (g["after"] is not None)
                                        for g in rows)}
    return out


def transitions(series: dict[str, dict[str, str]], a: str, b: str) -> list[tuple[str, str, str]]:
    """Hosts present both days whose verdict differs."""
    A, B = series[a], series[b]
    return sorted((h, A[h], B[h]) for h in A if h in B and A[h] != B[h])


def main() -> None:
    series = load_series()
    days = sorted(series)
    flaps = find_flaps(series)

    per_window = []
    for i in range(1, len(days)):
        a, b = days[i - 1], days[i]
        moved = transitions(series, a, b)
        involving_unreachable = [t for t in moved if "UNREACHABLE" in (t[1], t[2])]
        # Transitions this window contributed by a detected flap, either leg.
        flap_hosts_in = {f["host"] for f in flaps if f["window_in"] == f"{a}->{b}"}
        flap_hosts_out = {f["host"] for f in flaps if f["window_out"] == f"{a}->{b}"}
        from_flap = [t for t in moved if t[0] in flap_hosts_in or t[0] in flap_hosts_out]
        per_window.append({
            "window": f"{a}->{b}",
            "raw": len(moved),
            "from_detected_flap": len(from_flap),
            "involving_unreachable": len(involving_unreachable),
            "excluding_unreachable": len(moved) - len(involving_unreachable),
        })

    gaps = summarise_gaps(find_gaps(series))

    by_date = Counter(f["date"] for f in flaps)
    out = {
        "schema": "x402-measure/flap-census/1",
        "series": {"first": days[0], "last": days[-1], "days": len(days)},
        "definition": "host reads UNREACHABLE on day D and the same non-UNREACHABLE verdict "
                      "on D-1 and D+1; each such flap mints two transitions that are not "
                      "state changes, one in each adjacent window",
        "cause_is_not_determined": "the pattern is equally consistent with a transient prober "
                                   "failure and with the host being down only at the probe "
                                   "instant; the transition is unreal under either reading",
        "is_a_lower_bound": "gaps two or more days wide, flaps on the first or last day, and "
                            "flaps straddling a real state change are all undetected",
        "flap_events": len(flaps),
        "distinct_hosts": len({f["host"] for f in flaps}),
        "false_transitions_minted": len(flaps) * 2,
        "worst_day": {"date": by_date.most_common(1)[0][0],
                      "events": by_date.most_common(1)[0][1]} if flaps else None,
        "gaps": gaps,
        "per_window": per_window,
        "flaps": flaps,
    }

    path = os.path.join(HERE, "flap_census.json")
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(out, fh, indent=2, sort_keys=False)
        fh.write("\n")

    print(f"series {days[0]} .. {days[-1]}  ({len(days)} days)")
    print(f"flap events            {out['flap_events']}")
    print(f"distinct hosts         {out['distinct_hosts']}")
    print(f"false transitions      {out['false_transitions_minted']}  (lower bound)")
    if out["worst_day"]:
        print(f"worst single day       {out['worst_day']['date']}  "
              f"{out['worst_day']['events']} events")
    print()
    print(f"  {'unreachable gaps':<30}{'gaps':>6}{'transitions':>13}{'host days':>11}")
    for name, g in gaps.items():
        print(f"  {name:<30}{g['gaps']:>6}{g['transitions']:>13}{g['host_days']:>11}")
    print()
    print(f"  {'window':<24}{'raw':>6}{'from flap':>11}{'incl UNREACH':>14}{'excl UNREACH':>14}")
    for w in per_window:
        print(f"  {w['window']:<24}{w['raw']:>6}{w['from_detected_flap']:>11}"
              f"{w['involving_unreachable']:>14}{w['excluding_unreachable']:>14}")
    print(f"\nwrote {path}")


if __name__ == "__main__":
    main()
