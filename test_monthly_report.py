"""Offline checks for the two manifest fixes in monthly_report.py (from 2027-01).

M-01: a day whose signed-manifest sweep did not complete gives no manifest count (null), never a
      smaller number read as fact.
M-02: hosts carrying a signature are reported as a range over complete sweeps, with the days lacking
      one counted, never filled with 0 and never claimed for "every day".

The published issues (2026-11, 2026-12) must still rebuild byte for byte, since their release notes
say "Reproduce: python monthly_report.py --end ...".

Run: python test_monthly_report.py
"""
import copy
import json
import re
import sys
import tempfile
from datetime import date, timedelta
from pathlib import Path

import monthly_report as MR

HERE = Path(__file__).resolve().parent
FAILS = []


def check(name, cond):
    print(("  ok   " if cond else "  FAIL ") + name)
    if not cond:
        FAILS.append(name)


FULL = {"status": "ok", "population": 972, "checked": 972, "carrying_a_signature": 0,
        "verdicts": {"unreachable": 290, "unsigned": 682}}

# --- sweep_complete ------------------------------------------------------------------------
check("complete sweep counts", MR.sweep_complete(FULL))
check("status other than ok does not count", not MR.sweep_complete({**FULL, "status": "partial"}))
check("checked short of population does not count", not MR.sweep_complete({**FULL, "checked": 500}))
check("missing block does not count", not MR.sweep_complete({}))
check("missing population does not count", not MR.sweep_complete({**FULL, "population": None}))

# --- signature_range -----------------------------------------------------------------------
r = MR.signature_range([FULL, {**FULL, "carrying_a_signature": 3}, {**FULL, "status": "error"}, {}])
check("range over complete days only", r == {"complete_days": 2, "days_without_complete_sweep": 2,
                                              "min": 0, "max": 3})
r = MR.signature_range([{}, {**FULL, "checked": 1}])
check("no complete day gives no range, not 0", r == {"complete_days": 0, "days_without_complete_sweep": 2,
                                                     "min": None, "max": None})

# --- signature_phrase ----------------------------------------------------------------------
P = MR.signature_phrase
check("all zero says none", P({"complete_days": 31, "days_without_complete_sweep": 0, "min": 0, "max": 0})
      == "none in any of the 31 complete daily sweeps")
check("flat nonzero says each", P({"complete_days": 30, "days_without_complete_sweep": 0, "min": 2, "max": 2})
      == "2 in each of the 30 complete daily sweeps")
check("varying says between", P({"complete_days": 29, "days_without_complete_sweep": 2, "min": 1, "max": 4})
      == "between 1 and 4 across the 29 complete daily sweeps (no complete sweep on 2 days)")
check("one gap day is singular", P({"complete_days": 30, "days_without_complete_sweep": 1, "min": 0, "max": 0})
      .endswith("(no complete sweep on 1 day)"))
check("no complete sweep says not counted",
      P({"complete_days": 0, "days_without_complete_sweep": 31, "min": None, "max": None})
      == "not counted, because no sweep completed")
check("no phrase claims every day", "every day" not in P({"complete_days": 31, "days_without_complete_sweep": 0,
                                                          "min": 0, "max": 0}))

# --- day_state -----------------------------------------------------------------------------
real = json.loads((HERE / "snapshots" / "2026-12-21" / "observation.json").read_text(encoding="utf-8"))
ds = MR.day_state(real)
check("complete real day keeps its counts", ds["manifest_answered_2xx"] == 678 and
      ds["manifest_carrying_a_signature"] == 0)
bad = copy.deepcopy(real)
bad["manifest"]["signed_manifests"]["checked"] = 600
ds = MR.day_state(bad)
check("incomplete day: answered is null (M-01)", ds["manifest_answered_2xx"] is None)
check("incomplete day: carrying is null", ds["manifest_carrying_a_signature"] is None)

# --- published issues rebuild byte for byte -----------------------------------------------
with tempfile.TemporaryDirectory() as td:
    for end, issue in (("2026-11-16", "2026-11"), ("2026-12-16", "2026-12")):
        MR.main(["--end", end, "--out-dir", td])
        for ext in ("md", "json"):
            f = f"state_of_x402_{issue}.{ext}"
            check(f"{f} rebuilds byte for byte", (Path(td) / f).read_bytes() == (HERE / f).read_bytes())

# --- the new path, end to end, on a simulated 2027-01 issue -------------------------------
# January has no snapshots yet, so each date from 2026-12-22 on replays a real signed day under
# its own date. Everything else (verification order, population checks, rendering, the
# unbacked-number and dash refusals) runs as it will on 2027-01-17.
real_verified = MR.verified
last_real = date(2026, 12, 21)


def run_issue(tamper):
    def fake(d, snaps, pub_hex):
        src = d if date.fromisoformat(d) <= last_real else \
            (last_real - timedelta(days=(date.fromisoformat(d) - last_real).days % 20)).isoformat()
        doc = copy.deepcopy(real_verified(src, snaps, pub_hex))
        doc["date"] = d
        tamper(d, doc["manifest"].setdefault("signed_manifests", {}))
        return doc
    MR.verified = fake
    try:
        with tempfile.TemporaryDirectory() as td:
            MR.main(["--end", "2027-01-16", "--out-dir", td])
            md = (Path(td) / "state_of_x402_2027-01.md").read_text(encoding="utf-8")
            F = json.loads((Path(td) / "state_of_x402_2027-01.json").read_text(encoding="utf-8"))
    finally:
        MR.verified = real_verified
    line8 = next(l for l in md.splitlines() if l.startswith("8. "))
    return md, F, line8


md, F, line8 = run_issue(lambda d, sm: None)
print("   " + line8)
check("2027-01 all complete: range structure", F["manifest_signatures"]["window"] ==
      {"complete_days": 31, "days_without_complete_sweep": 0, "min": 0, "max": 0})
check("2027-01 all complete: wording", "none in any of the 31 complete daily sweeps this month, and none in "
      "any of the 30 complete daily sweeps the month before" in line8)
check("2027-01: no 'every day of the month'", "every day of the month" not in md)
check("2027-01: definition recorded", "manifest_sweep_complete" in F["definitions"])


def gaps(d, sm):
    if d in ("2026-12-25", "2026-12-26"):
        sm["status"] = "error"
    if d == "2027-01-03":
        sm["carrying_a_signature"] = 2
    if d == "2027-01-16":
        sm["checked"] = 400


md, F, line8 = run_issue(gaps)
print("   " + line8)
w = F["manifest_signatures"]["window"]
check("gaps counted, not zero-filled", w == {"complete_days": 28, "days_without_complete_sweep": 3,
                                             "min": 0, "max": 2})
check("incomplete last day: not counted (M-01)", line8.startswith("8. **Discovery manifests: not counted "
                                                                  "for 2027-01-16**"))
check("incomplete last day: prior count spelled out", "did not complete. On 2026-12-16, 680 answered "
      "/.well-known/x402 with a success status." in line8)
check("incomplete last day: answered null in JSON", F["state"]["window_end"]["manifest_answered_2xx"] is None)
check("incomplete last day: change is null", F["change_vs_prior_window_end"]["manifest_answered_2xx"] is None)
check("range wording with gaps", "between 0 and 2 across the 28 complete daily sweeps (no complete sweep "
      "on 3 days) this month" in line8)
check("no dash characters", not re.search("[\u2014\u2013]", md))

print(f"\n{'ALL PASS' if not FAILS else str(len(FAILS)) + ' FAILED'}")
sys.exit(1 if FAILS else 0)
