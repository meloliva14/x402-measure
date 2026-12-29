"""Does a host's 402 body list the same payment options as its PAYMENT-REQUIRED header?

Written for vet402/vet402#439. It takes every host the 2026-12-05 census graded OK, fetches its free
402 once more, and compares header and body the way vet402's challengeFinger did at 9512107 (before
vet402 PR 726). The comparison is a Python port of src/lib/diagnose/parse.ts from vet402 (MIT License,
Copyright (c) 2026 vet402), not vet402 itself.

It uses preflight.py's own fetch: GET, then POST if needed, public addresses only. No wallet, no key,
no payment.

    python header_body_match.py snapshots/2026-12-05/observation.json out.json    # fetches the hosts
    python header_body_match.py --count header_body_match_2026-12-05.json         # offline recount

A live run reads what hosts serve today, so its counts will move. header_body_match_2026-12-05.json
holds what they served on 2026-12-05, with both sides' terms for every host that did not match, so
those counts can be checked without fetching anything.
"""
import base64
import collections
import json
import sys
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlsplit

import preflight

# v1 network names to CAIP-2, for vet402's normNetwork. A name that isn't here is compared as served.
ALIAS = {
    "base": "eip155:8453", "base-sepolia": "eip155:84532", "polygon": "eip155:137", "polygon-amoy": "eip155:80002",
    "avalanche": "eip155:43114", "avalanche-fuji": "eip155:43113", "sei": "eip155:1329", "sei-testnet": "eip155:1328",
    "iotex": "eip155:4689", "peaq": "eip155:3338", "ethereum": "eip155:1", "mainnet": "eip155:1",
    "sepolia": "eip155:11155111", "optimism": "eip155:10", "arbitrum": "eip155:42161",
    "arbitrum-sepolia": "eip155:421614", "abstract": "eip155:2741", "abstract-testnet": "eip155:11124",
    "story": "eip155:1514", "xlayer": "eip155:196", "skale-base-sepolia": "eip155:324705682",
    "solana": "solana:5eykt4UsFv8P8NJdTREpY1vzqKqZKvdp", "solana-devnet": "solana:EtWTRABZaYq6iMfeYKouRu166VU2xqa1",
}


def decode_header(v):  # vet402 decodeHeader: raw JSON if it starts with "{", else base64url with padding
    t = v.strip()
    if not t:
        return None
    if t.startswith("{"):
        return t
    c = t.replace("-", "+").replace("_", "/")
    c += "=" * (-len(c) % 4)
    try:
        s = base64.b64decode(c).decode("utf-8")
        return s if s.strip() else None
    except Exception:
        return None


def read_resource(v):
    if isinstance(v, str) and v.strip():
        return v.strip()
    if isinstance(v, dict) and isinstance(v.get("url"), str) and v["url"].strip():
        return v["url"].strip()
    return None


def version_ok(v):
    if v is None:
        return True
    if type(v) is int:
        return v in (1, 2)
    if isinstance(v, str) and v.isdigit():
        return int(v) in (1, 2)
    return False


def parse(text):  # vet402 parseChallengeText
    try:
        p = json.loads(text)
    except Exception:
        return None
    if not isinstance(p, dict):
        return None
    acc = p.get("accepts")
    top = read_resource(p.get("resource"))
    if not isinstance(acc, list) or not acc:
        return {"versionOk": False, "accepts": [], "top": top}
    out = []
    for a in acc:
        if not isinstance(a, dict):
            return {"versionOk": False, "accepts": [], "top": top}
        amt = a["amount"] if isinstance(a.get("amount"), str) else a["maxAmountRequired"] if isinstance(a.get("maxAmountRequired"), str) else ""
        s = lambda k: a[k] if isinstance(a.get(k), str) else ""
        out.append({"scheme": s("scheme"), "network": s("network"), "amount": amt, "asset": s("asset"),
                    "payTo": s("payTo"), "resource": read_resource(a.get("resource"))})
    return {"versionOk": version_ok(p.get("x402Version")), "accepts": out, "top": top}


def norm_token(v):
    return v.lower() if v[:2] in ("0x", "0X") else v


def norm_net(v):
    c = ALIAS.get(v, v)
    i = c.find(":")
    return c.lower() if i == -1 else c[:i].lower() + c[i:]


def norm_url(v):
    try:
        u = urlsplit(v)
        if not u.scheme or not u.netloc:
            return v
        path = u.path[:-1] if len(u.path) > 1 and u.path.endswith("/") else (u.path or "/")
        return f"{u.scheme}://{u.netloc}{path}" + (f"?{u.query}" if u.query else "")
    except Exception:
        return v


def terms(ch):
    """What challengeFinger compares: the set of resources, and the options in the order served."""
    top = norm_url(ch["top"]) if ch["top"] else ""
    named = [ch["top"]] + [a["resource"] for a in ch["accepts"]]
    return {
        "resources": sorted({norm_url(u) for u in named if u}),
        "options": [{"scheme": a["scheme"].lower(), "network": norm_net(a["network"]),
                     "asset": norm_token(a["asset"]), "amount": a["amount"], "payTo": norm_token(a["payTo"]),
                     "resource": norm_url(a["resource"]) if a["resource"] else top} for a in ch["accepts"]],
    }


def compare(header, body):
    """Name the difference between two terms() results. "match" is challengeFinger equality."""
    if header == body:
        return "match"

    def keys(side, resource=True):
        return collections.Counter(tuple(v for k, v in sorted(o.items()) if resource or k != "resource")
                                   for o in side["options"])

    if header["resources"] == body["resources"] and keys(header) == keys(body):
        return "same options, different order"
    if set(body["resources"]) <= set(header["resources"]) and set(keys(body)) <= set(keys(header)):
        return "body lists fewer of the same options"
    if not set(keys(body, False)) <= set(keys(header, False)):
        return "body has an option the header lacks"
    if not body["resources"]:
        return "body names no resource"
    if len(body["options"]) < len(header["options"]):
        return "body lists fewer options and names a different resource"
    return "body names a different resource"


def check(row):
    out = {"host": row["host"], "url": row["url"]}
    try:
        status, headers, body, _ = preflight.get_402_traced(row["url"])
    except Exception as e:  # noqa: BLE001
        return {**out, "result": "unreachable", "error": type(e).__name__}
    if status != 402:
        return {**out, "result": "not a 402", "status": status}
    raw = next((v for k, v in headers.items() if k.lower() == "payment-required"), None)
    if raw is None or not raw.strip():
        return {**out, "result": "no header"}
    header = parse(decode_header(raw) or "")
    if not (header and header["versionOk"]):
        return {**out, "result": "header unreadable"}
    text = body.decode("utf-8", "replace") if isinstance(body, (bytes, bytearray)) else body or ""
    if not text.strip():
        return {**out, "result": "header only, empty body"}
    body = parse(text)
    if not body or not body["accepts"]:
        return {**out, "result": "header only, no accepts in the body"}
    if not body["versionOk"]:
        return {**out, "result": "body version unreadable"}
    h, b = terms(header), terms(body)
    out.update(result=compare(h, b), header_options=len(h["options"]), body_options=len(b["options"]))
    if out["result"] != "match":
        out.update(header=h, body=b)
    return out


def count(rows):
    # Hosts with both sides saved are compared again here, so the total never rests on a stored label.
    results = collections.Counter(compare(r["header"], r["body"]) if "header" in r else r["result"] for r in rows)
    print(f"{len(rows)} hosts")
    for name, n in results.most_common():
        print(f"{n:5d}  {name}")
    shapes = collections.Counter((r["header_options"], r["body_options"]) for r in rows if "header" in r)
    print(f"{sum(shapes.values())} did not match. By options in header, body: "
          + ", ".join(f"{h} and {b}: {n}" for (h, b), n in shapes.most_common(5)))


def main(argv):
    if len(argv) != 2:
        print(__doc__)
        return 2
    if argv[0] == "--count":
        with open(argv[1], encoding="utf-8") as f:
            count(json.load(f)["hosts"])
        return 0
    with open(argv[0], encoding="utf-8") as f:
        census = json.load(f)
    ok = [r for r in census["observations"] if r["verdict"] == "OK"]
    with ThreadPoolExecutor(max_workers=14) as pool:
        rows = list(pool.map(check, ok))
    with open(argv[1], "w", encoding="utf-8", newline="\n") as f:
        json.dump({"census_date": census["date"], "hosts": rows}, f, indent=1)
        f.write("\n")
    count(rows)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
