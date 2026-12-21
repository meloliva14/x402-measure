"""dialect_agreement.py with comparator v2 (terms_compare.py). Same probe, same population.

The question is unchanged: when one 402 carries both a v1 body and a v2 PAYMENT-REQUIRED header,
do they state the same asset, amount, payTo and network? What changed is how the answer is
filed. See terms_compare.py for the three changes and why.

  agree          all four fields present on both sides and equal
  agree-partial  every field compared was equal, but not all four could be compared
  DISAGREE       at least one compared field differs
  unknown        one side unparseable, or no field on both sides
  not-both       the response did not carry both dialects
  error          the probe itself failed

v1's output, dialect_agreement.json, stays as published on #2953. This one writes
dialect_agreement_v2.json and keeps the terms both sides stated.

Read-only. One unpaid request per host.
"""
import json
import sys
from collections import Counter
from concurrent.futures import ThreadPoolExecutor

import terms_compare as T
from dialect_agreement import FIELDS, HERE, SWEEP, WORKERS, _canon_amount, _canon_network, _first_offer
import dialect_agreement as v1

OUT = HERE / "dialect_agreement_v2.json"

_VERDICT = {"agree": "agree", "agree-partial": "agree-partial", "disagree": "DISAGREE",
            "unknown": "unknown"}


def norm(offer):
    """v1's _norm with comparator v2's address rule. Amount and network are canonicalised as in v1."""
    if not isinstance(offer, dict):
        return None
    amount = offer.get("amount")
    if amount is None:
        amount = offer.get("maxAmountRequired")
    asset = offer.get("asset") or offer.get("assetAddress") or offer.get("token")
    return {
        "asset": T.canon_address(asset),
        "amount": _canon_amount(amount),
        "payTo": T.canon_address(offer.get("payTo") or offer.get("payto") or offer.get("recipient")),
        "network": _canon_network(offer.get("network") or offer.get("chain")),
    }


def check(row):
    host = row["host"]
    try:
        hdr, body = v1.probe(row.get("url") or f"https://{host}/")
    except Exception as e:  # noqa: BLE001
        return {"host": host, "verdict": "error", "reason": type(e).__name__}
    if hdr is None or body is None:
        return {"host": host, "verdict": "not-both"}

    ho, bo = _first_offer(hdr), _first_offer(body)
    kept = {"header": T.terms(ho), "body": T.terms(bo)}
    h, b = norm(ho), norm(bo)
    if not h or not b:
        return {"host": host, "verdict": "unknown", "reason": "one side had no readable offer",
                "terms": kept}
    verdict, compared, not_compared, diffs = T.compare(h, b, FIELDS, ("header", "body"))
    out = {"host": host, "verdict": _VERDICT[verdict], "compared": compared,
           "not_compared": not_compared, "diffs": diffs, "terms": kept}
    if verdict == "unknown":
        out["reason"] = "no overlapping fields"
    return out


def main(argv):
    limit = int(argv[0]) if argv else 400
    rows = json.loads(SWEEP.read_text(encoding="utf-8"))
    hosts = [r for r in rows if r.get("verdict") in ("OK", "V1") and r.get("url")][:limit]
    print(f"  comparator v{T.VERSION}: probing {len(hosts)} live payment-gated hosts for BOTH dialects\n")

    with ThreadPoolExecutor(max_workers=WORKERS) as ex:
        res = list(ex.map(check, hosts))
    OUT.write_text(json.dumps({"comparator": T.VERSION, "checked": len(res), "results": res},
                              indent=1), encoding="utf-8")

    c = Counter(r["verdict"] for r in res)
    for v in ("agree", "agree-partial", "DISAGREE", "unknown", "not-both", "error"):
        print(f"   {c.get(v, 0):>5}  {v}")
    partial = Counter(tuple(r["compared"]) for r in res if r["verdict"] == "agree-partial")
    if partial:
        print("\n  agree-partial, by the fields that could be compared:")
        for f, n in partial.most_common():
            print(f"   {n:>4}x  {', '.join(f)}")
    print(f"\n  wrote {OUT.name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
