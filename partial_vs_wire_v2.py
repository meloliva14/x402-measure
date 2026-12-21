"""partial_vs_wire.py with comparator v2 (terms_compare.py). Same probe, same 205-host population.

The question is unchanged (whawk46 on #2979): for a host whose manifest carries partial payment
fields, do those fields agree with what its own 402 demands? What changed is how the answer is
filed. See terms_compare.py for the three changes and why. One more, specific to this file: v1
compared network by lowercasing only, so "base" against "eip155:8453" counted as a difference.
dialect_agreement.py already treated those as one chain, and v2 uses the same alias table here.

  agrees          every payment field the manifest states was on the wire and equal
  agrees-partial  every field compared was equal, but a field the manifest states was not on the wire
  disagrees       at least one compared field differs
  unknown         no readable 402 at the resource url, or nothing to compare
  nothing-actionable  the manifest states none of payTo, asset, network

v1's output, partial_vs_wire.json, stays as published on #2979. This one writes
partial_vs_wire_v2.json and keeps the terms both sides stated.

Read-only. One unpaid probe per host.
"""
import json
import sys
from collections import Counter
from concurrent.futures import ThreadPoolExecutor

import partial_vs_wire as v1
import terms_compare as T
from dialect_agreement import _canon_network
from partial_vs_wire import HERE, MANIFESTS, WORKERS

OUT = HERE / "partial_vs_wire_v2.json"

FIELDS = ("payTo", "asset", "network")

_VERDICT = {"agree": "agrees", "agree-partial": "agrees-partial", "disagree": "disagrees",
            "unknown": "unknown"}


def norm(offer):
    return {
        "payTo": T.canon_address(offer.get("payTo")),
        "asset": T.canon_address(offer.get("asset")),
        "network": _canon_network(offer.get("network")),
    }


def check(row):
    host = row["host"]
    offer, url = v1._offer_with_url(host)
    if not offer or not url:
        return {"host": host, "verdict": "nothing-actionable"}
    claimed = [k for k in FIELDS if offer.get(k)]
    if not claimed:
        return {"host": host, "verdict": "nothing-actionable"}

    ch = v1.challenge(url)
    if not isinstance(ch, dict):
        return {"host": host, "verdict": "unknown", "reason": "no readable 402 at the resource url",
                "url": url, "terms": {"manifest": T.terms(offer), "wire": None}}
    acc = ch.get("accepts") or [{}]
    acc = acc[0] if isinstance(acc, list) and acc and isinstance(acc[0], dict) else {}
    kept = {"manifest": T.terms(offer), "wire": T.terms(acc) if acc else None}
    if not acc:
        return {"host": host, "verdict": "unknown", "reason": "402 has no accepts[]",
                "url": url, "terms": kept}

    verdict, compared, not_compared, diffs = T.compare(norm(offer), norm(acc), claimed,
                                                       ("manifest", "wire"))
    out = {"host": host, "verdict": _VERDICT[verdict], "url": url, "claimed": claimed,
           "compared": compared, "not_compared": not_compared, "diffs": diffs, "terms": kept}
    if verdict == "unknown":
        out["reason"] = "no overlapping fields to compare"
    return out


def safe(row):
    try:
        return check(row)
    except Exception as e:  # noqa: BLE001
        return {"host": row.get("host"), "verdict": "unknown",
                "reason": f"checker error: {type(e).__name__}"}


def main(argv):
    limit = int(argv[0]) if argv else None
    d = json.loads(MANIFESTS.read_text(encoding="utf-8"))
    partial = [r for r in d["results"] if r.get("payable") == "partial"]
    if limit:
        partial = partial[:limit]
    print(f"  comparator v{T.VERSION}: {len(partial)} hosts in the middle state\n")

    with ThreadPoolExecutor(max_workers=WORKERS) as ex:
        res = list(ex.map(safe, partial))
    OUT.write_text(json.dumps({"comparator": T.VERSION, "checked": len(res), "results": res},
                              indent=1), encoding="utf-8")

    c = Counter(r["verdict"] for r in res)
    for v in ("agrees", "agrees-partial", "disagrees", "unknown", "nothing-actionable"):
        print(f"   {c.get(v, 0):>4}  {v}")
    print("\n  which fields disagree:")
    for f, n in Counter(x["field"] for r in res for x in (r.get("diffs") or [])).most_common():
        print(f"   {n:>4}x  {f}")
    print(f"\n  wrote {OUT.name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
