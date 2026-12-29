"""Every short sequence of verdicts, checked: the gaps must add up to the transitions.

    python test_flap_census.py
"""
from itertools import product

import flap_census as F


def series(*verdicts):
    """One host over consecutive days. None means the host has no row that day."""
    return {f"2026-01-{i + 1:02d}": ({"h": v} if v else {}) for i, v in enumerate(verdicts)}


def test_gaps_add_up_on_every_short_sequence():
    for length in range(1, 7):
        for verdicts in product(["OK", "NO_402", "UNREACHABLE", None], repeat=length):
            s = series(*verdicts)
            days = sorted(s)
            touching = sum("UNREACHABLE" in t[1:] for a, b in zip(days, days[1:])
                           for t in F.transitions(s, a, b))
            gaps = F.summarise_gaps(F.find_gaps(s))
            assert sum(g["transitions"] for g in gaps.values()) == touching, verdicts
            assert sum(g["host_days"] for g in gaps.values()) == verdicts.count("UNREACHABLE")
            assert gaps["one_day_same_verdict"]["gaps"] == len(F.find_flaps(s)), verdicts


def test_each_kind_lands_where_it_should():
    U = "UNREACHABLE"
    for kind, verdicts in {
        "one_day_same_verdict": ("OK", U, "OK"),
        "multi_day_same_verdict": ("OK", U, U, "OK"),
        "one_day_different_verdict": ("OK", U, "NO_402"),
        "multi_day_different_verdict": ("OK", U, U, "NO_402"),
        "start_not_seen": (U, "OK"),
        "end_not_seen": ("OK", U),
        "never_seen_answering": (U, U),
    }.items():
        gaps = F.summarise_gaps(F.find_gaps(series(*verdicts)))
        assert [k for k, g in gaps.items() if g["gaps"]] == [kind], verdicts


if __name__ == "__main__":
    test_gaps_add_up_on_every_short_sequence()
    test_each_kind_lands_where_it_should()
    print("ok")
