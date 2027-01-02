"""Day N of a dated, signed, public record of what payment-gated endpoints actually served.

WHY THIS FILE EXISTS. Every other artifact in this repo is a MEASUREMENT — run it today, get
today's answer, overwrite yesterday's. sweep_results.json is even in .gitignore, so every run has
been destroying the only asset here whose input is wall-clock time. A competitor starting in
October can reproduce every script in this repo in a weekend. They can never have August.

WHAT THIS IS NOT. Not a score, not a grade, not a ranking, and it never uses a word like "risk"
or "fraud" or "trust". It records what an endpoint served at a moment, with the method attached,
and stops. Any judgement is the reader's, made with their own policy. That restraint is a design
constraint and not a stylistic one: a wrong public judgement about a named company is the one
mistake that would cost the credibility this whole thing rests on.

RAIL-AGNOSTIC ON PURPOSE. `rail` is a field from the first file rather than an assumption baked
into the schema, because "who am I about to pay" is not an x402 question. x402 is instance one
because that is where the ground truth already exists.

WHAT IS SIGNED. The exact bytes of observation.json, by a key that exists ONLY for this archive.
Deliberately NOT the receipt key: receipts.verify_receipt() rejects anything not signed by the
server's current key, so signing an immutable archive with a rotatable production key would mean
one rotation silently invalidates every historical snapshot. Different lifetime, different key.

    python snapshot.py            # today, UTC
    python snapshot.py --date 2026-08-08
    python snapshot.py --replay 2027-01-04   # re-derive a day's verdicts from its kept bytes, offline
"""
import argparse
import base64
import gzip
import hashlib
import json
import os
import ssl
import sys
import threading
import time
import urllib.error
import urllib.request
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

import preflight

HERE = Path(__file__).parent
SNAPSHOTS = HERE / "snapshots"
KEYFILE = HERE / ".index_key"                 # gitignored; the private seed
PUBKEY = HERE / "index-pubkey.json"           # committed; how a stranger verifies

# Bumped to /2 on 2026-08-15 when manifest.signed_manifests was added. Purely additive: a /1
# reader can ignore the new key, and every /1 file already published stays byte-identical and
# still verifies. The version moves so that a reader diffing two dates can see WHY the shape
# changed instead of guessing.
# Bumped to /3 on 2026-09-13 when each observation row gained a `probe` object: which verb
# produced the answer, how many requests it took, and the UTC time it was taken. Additive: a /2
# reader can ignore the key, and every file already published stays byte-identical. WHY IT WAS
# NEEDED: the census had been described as one probe per host per day, and a comparison against
# an intraday instrument was built on that. The probe is a GET, then a POST when the GET does not
# produce a challenge, plus one retry on transport failure, so it is one to three requests, and it
# runs in one window a day. Neither fact was recorded per row, so the true draw count behind any
# historical verdict is unknowable. From this version it is written down.
# Bumped to /4 on 2027-01-02. Every row whose final answer was HTTP 402 gains `max_timeout`, and the
# manifest gains `max_timeout` (the day's counts) and `raw_evidence` (the sha256 of a second file,
# evidence.json.gz, holding the responses behind every 402 that did not read OK). Additive: no
# verdict or note changes, and every file already published stays byte-identical. WHY IT WAS NEEDED:
# a host marked unreadable could only be told what this repo concluded, never shown the bytes the
# conclusion came from, and nobody else could re-derive it.
SCHEMA = "verity-index-observation/4"
RAIL = "x402"
WORKERS = 14

# A run that only reached a fraction of its targets is not a smaller sweep, it is a different
# and unstated population. Publishing one as if it were the series would silently corrupt every
# comparison made against it later. Abort instead.
MIN_ANSWER_RATE = 0.80

# --- raw evidence bounds ------------------------------------------------------------------
# SECONDARY, like the signed-manifest sweep below: every failure here degrades to a recorded
# status and can never cost the day.
#
# The caps exist because a host chooses how much it sends. GitHub refuses a file over 100 MB, so
# without a total cap a handful of hosts could block the commit and put a hole in the series.
# Compressed because that is a fraction of the size, and because GitHub's push protection reads
# plain text: a host that serves something shaped like an access token would otherwise be able to
# block the commit too.
EVIDENCE_FILE = "evidence.json.gz"
EVIDENCE_SCHEMA = "verity-index-evidence/1"
BODY_CAP = 64 * 1024                  # bytes kept of one body
HEADERS_CAP = 64 * 1024               # characters kept of one response's headers
EVIDENCE_CAP = 8 * 1024 * 1024        # all entries together, before compression
COOKIE_HEADERS = ("set-cookie", "set-cookie2")

# --- signed-manifest census bounds ------------------------------------------------------
# This sweep is SECONDARY. The observation is the asset and it must never be lost to a probe
# that was added later, so every failure mode below degrades to a recorded status rather than
# to a missing day.
#
# The deadline is not decoration. signed_manifest.check() makes two requests per host at a 15s
# timeout each; 972 hosts at 10 workers all timing out is roughly 48 minutes against a 45-minute
# job timeout, which would kill the whole run and put a hole in the series. Bounding the sweep in
# code makes that unreachable by construction instead of unlikely.
SIGNED_WORKERS = 16
SIGNED_DEADLINE_S = 900
SIGNED_MIN_COMPLETION = 0.80

# Verdicts that mean the host actually published a signature document. Anything else did not
# attempt one. Mirrors the grouping in signed_manifest.main().
SIGNED_VERDICTS = ("authentic", "authentic-over-served", "signature-invalid", "canon-mismatch")


# --- key handling ----------------------------------------------------------------------

def load_or_create_key() -> tuple[Ed25519PrivateKey, str, str]:
    """The archive key. Seed from env if present (that is how the cron will supply it),
    otherwise a local file, otherwise generated once and written down."""
    seed_hex = (os.getenv("VERITY_INDEX_KEY") or "").strip()
    if not seed_hex and KEYFILE.exists():
        seed_hex = KEYFILE.read_text(encoding="utf-8").strip()
    if seed_hex:
        priv = Ed25519PrivateKey.from_private_bytes(bytes.fromhex(seed_hex))
        created = "(existing)"
    else:
        priv = Ed25519PrivateKey.generate()
        seed_hex = priv.private_bytes(
            encoding=serialization.Encoding.Raw,
            format=serialization.PrivateFormat.Raw,
            encryption_algorithm=serialization.NoEncryption()).hex()
        KEYFILE.write_text(seed_hex, encoding="utf-8")
        created = datetime.now(timezone.utc).date().isoformat()
        print(f"  generated a new archive key -> {KEYFILE.name} (gitignored)")

    pub_hex = priv.public_key().public_bytes(
        encoding=serialization.Encoding.Raw,
        format=serialization.PublicFormat.Raw).hex()
    key_id = "ed25519:" + hashlib.sha256(bytes.fromhex(pub_hex)).hexdigest()[:16]

    if not PUBKEY.exists():
        PUBKEY.write_text(json.dumps({
            "key_id": key_id,
            "algorithm": "Ed25519",
            "public_key_hex": pub_hex,
            "created": created,
            "purpose": ("Signs Verity Index observation files only. This is NOT the VerityLayer "
                        "receipt key at /.well-known/verity-pubkey.json — that one signs verdicts "
                        "and is rotatable; this one signs an immutable archive and is not."),
        }, indent=1) + "\n", encoding="utf-8")
        print(f"  wrote {PUBKEY.name}")
    return priv, pub_hex, key_id


# --- observation -----------------------------------------------------------------------

def targets() -> tuple[list[dict], dict]:
    """The pinned population, from the committed targets.json.

    Deliberately NOT re-derived from sweep_results.json on each run. That file is gitignored, so
    a scheduled runner would not have it — but the deeper reason is that a target list which moves
    every run makes day-over-day comparison meaningless: the series would be measuring a shifting
    set of hosts rather than a change in their behaviour. Adding or removing targets is a commit.
    """
    src = HERE / "targets.json"
    if src.exists():
        doc = json.loads(src.read_text(encoding="utf-8"))
        return doc.get("targets", []), doc

    legacy = HERE / "sweep_results.json"   # pre-targets.json fallback, local runs only
    if not legacy.exists():
        sys.exit("  targets.json is absent and there is no sweep_results.json to fall back to")
    rows = json.loads(legacy.read_text(encoding="utf-8"))
    out, seen = [], set()
    for r in rows:
        h, u = r.get("host"), r.get("url")
        if not h or not u or h in seen:
            continue
        seen.add(h)
        out.append({"host": h, "url": u})
    return out, {"source": "sweep_results.json (fallback)"}


def vantage() -> dict:
    """WHERE this sweep was run from, as a CATEGORY and never as an address.

    Walter's point on #wg-domain-discovery: his prober sits on a residential network and this
    series runs from a datacenter, and the same host answered one and refused the other on the
    same morning. A verdict from a single vantage is partly a fact about the vantage, so the
    vantage has to travel with the verdict or a reader cannot tell the two apart.

    Checking this repo's own history found the series had already crossed that boundary silently:
    2026-08-08 was swept from a residential line, everything after from a CI runner.

    CATEGORY ONLY. Never an IP, hostname, ISP, or city. The analytic value is entirely in the
    residential-vs-datacenter axis; an actual address adds nothing to the diff and permanently
    associates a real person's home connection with sweeping activity. Closed vocabulary so a
    free-text field can never quietly become an identifier.
    """
    if os.getenv("GITHUB_ACTIONS", "").lower() == "true":
        return {"class": "ci-runner", "note": "GitHub-hosted runner, datacenter egress"}
    declared = (os.getenv("VERITY_VANTAGE") or "").strip().lower()
    if declared in ("residential", "datacenter", "ci-runner", "vpn", "mobile"):
        return {"class": declared}
    return {"class": "unspecified",
            "note": "set VERITY_VANTAGE to one of residential/datacenter/ci-runner/vpn/mobile"}


def signed_manifest_census() -> dict:
    """How many hosts serve a CRYPTOGRAPHICALLY SIGNED discovery manifest, measured daily.

    WHY THIS IS HERE AND NOT IN ITS OWN FILE. digests.py publishes a per-day digest over that
    day's files, and a counterparty anchors that digest on chain. Adding a fourth file to a day
    would change what an anchored day-digest covers. A field inside observation.json is already
    signed, already digested, already verified and already committed, so this measurement inherits
    every guarantee the archive has without altering the shape anyone else is anchoring.

    WHY IT CAN NEVER FAIL THE DAY. Until 2026-08-15 the repo claimed this check ran daily. It did
    not: nothing called signed_manifest.py and it had been run once, ever, against a single host.
    A draft submission quoted "1 of a 61-host sample" off the back of that, and the 61 was
    supported by nothing. The fix is to actually run it, and the discipline that comes with it is
    that a probe added later must not be able to destroy the series that already exists. Every
    failure here degrades to a status string.

    SEPARATE, SMALLER POPULATION. The observation sweeps 1,521 pinned targets. This sweeps the
    subset that was serving a manifest at all, pinned in manifest_hosts.json with its own digest.
    Both counts are recorded so that a zero here can never be read against the wrong denominator.
    """
    src = HERE / "manifest_hosts.json"
    if not src.exists():
        return {"status": "skipped", "note": "manifest_hosts.json is absent"}
    try:
        doc = json.loads(src.read_text(encoding="utf-8"))
        hosts = list(doc.get("hosts") or [])
    except Exception as e:  # noqa: BLE001
        return {"status": "error", "note": f"{type(e).__name__} reading manifest_hosts.json"}
    if not hosts:
        return {"status": "skipped", "note": "manifest_hosts.json carries no hosts"}

    base = {
        "population": len(hosts),
        "population_source": "manifest_hosts.json",
        "population_sha256": hashlib.sha256(src.read_bytes()).hexdigest(),
        "method": ("signed_manifest.check(host) — GET /.well-known/x402 and /.well-known/x402.sig, "
                   "then a DNS TXT lookup ONLY when a real signature document is present. Nothing "
                   "signed, nothing paid. A 200 at the .sig path is not counted as a signature "
                   "unless the body carries both a signature and a key id."),
        "method_sha256": hashlib.sha256((HERE / "signed_manifest.py").read_bytes()).hexdigest(),
        "denominator_note": ("Counted against manifest_hosts.json, NOT against the 1,521-host "
                             "target list and NOT against the whole network. Reference hosts "
                             "outside the pinned target list are not in this population."),
    }

    try:
        import signed_manifest as sm
    except Exception as e:  # noqa: BLE001
        return {**base, "status": "error", "note": f"{type(e).__name__} importing signed_manifest"}

    print(f"\n  signed-manifest census: {len(hosts)} hosts, {SIGNED_DEADLINE_S}s deadline")
    t0 = time.time()
    results: list[dict] = []
    ex = ThreadPoolExecutor(max_workers=SIGNED_WORKERS)
    try:
        def _second_chance(h):
            # Same one-directional-bias fix as observe(): a transport failure gets one immediate
            # retry, an answer never does, and a policy refusal ("refused" verdict) never does.
            r = sm.check(h)
            if r.get("verdict") == "unreachable":
                r2 = sm.check(h)
                r2["retried"] = True
                return r2
            return r

        futures = [ex.submit(_second_chance, h) for h in hosts]
        try:
            for f in as_completed(futures, timeout=SIGNED_DEADLINE_S):
                try:
                    results.append(f.result())
                except Exception:  # noqa: BLE001, S110
                    pass                      # one host failing is a datum, not an outage
        except TimeoutError:
            pass                              # deadline hit; report what finished, flag it
    except Exception as e:  # noqa: BLE001
        ex.shutdown(wait=False, cancel_futures=True)
        return {**base, "status": "error", "note": f"{type(e).__name__} during the sweep"}
    finally:
        # cancel_futures is what makes the deadline real. Without it, leaving the executor would
        # block until every outstanding 15s request drained, and the bound would be theatre.
        ex.shutdown(wait=False, cancel_futures=True)

    counts = Counter(r.get("verdict", "error") for r in results)
    completion = len(results) / len(hosts)
    out = {
        **base,
        "checked": len(results),
        "completion_rate": round(completion, 4),
        "elapsed_s": round(time.time() - t0, 1),
        "verdicts": dict(counts.most_common()),
        "carrying_a_signature": sum(counts.get(v, 0) for v in SIGNED_VERDICTS),
        "authentic": counts.get("authentic", 0),
    }
    if completion < SIGNED_MIN_COMPLETION:
        out["status"] = "incomplete"
        out["note"] = (f"only {completion*100:.1f}% of the population finished before the "
                       f"{SIGNED_DEADLINE_S}s deadline, floor is "
                       f"{SIGNED_MIN_COMPLETION*100:.0f}%. These counts are a partial run over an "
                       "unstated subset and must not be quoted as the census.")
    else:
        out["status"] = "ok"
    print(f"    {out['status']}: {out['checked']}/{len(hosts)} checked in {out['elapsed_s']}s, "
          f"{out['carrying_a_signature']} carrying a signature "
          f"({out['authentic']} authentic)")
    return out


def _probe(url: str):
    """One attempt, exceptions folded into the UNREACHABLE shape classify_both already uses.
    Returns the probe trace as a fifth element so the row can say what the attempt did."""
    try:
        verdict, notes, _ch, v1, v1_notes, trace = preflight.classify_both_traced(url)
        return verdict, list(notes), v1, list(v1_notes), dict(trace)
    except Exception as e:  # noqa: BLE001
        # Raised past the fetch, inside decide()/v1_verdict(), so the request count is not
        # recoverable here. None means "not recorded", never "zero".
        return ("UNREACHABLE", [f"{type(e).__name__} during classify"],
                "V1_NO_BODY", [f"{type(e).__name__} during classify"],
                {"verb": None, "get_status": None, "requests": None})


def observe(t: dict) -> dict:
    """One host, both dialect verdicts, and one immediate retry when the only thing the first
    attempt observed was a transport failure.

    WHY THE RETRY EXISTS, added 2026-08-23. A failed fetch can only ever push a host TOWARD
    UNREACHABLE, never toward OK, so transient failures inflate day-over-day churn in exactly one
    direction. Measured on this series before the fix: five hosts across 08-16..08-23 read
    X -> UNREACHABLE -> X, each minting two transitions that were about my network, not the host.
    Two of them landed inside a transition count I had already published. The known_limits note
    used to document this as a limitation; documenting a bias you can remove is not a limit, it
    is a decision, and it was the wrong one.

    THE RETRY IS FOR TRANSPORT FAILURES ONLY. A verdict that answered (OK, NO_402, V1, ...) is
    never re-probed, because retrying answers would be a different measurement. A policy refusal
    is never re-probed either: the fence refused once and asking again is exactly what the fence
    exists to prevent. Every retried row says so on the row, so a reader can tell a first-try
    verdict from a second-chance one.

    `verdict` is the running v2 series and its meaning has not changed. `v1` is additive, added
    2026-08-19: can the deprecated-but-installed x402-fetch 1.2.0 read the BODY. A host can be OK
    on one and unreadable on the other, which is the whole reason to record both.
    """
    at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    verdict, notes, v1, v1_notes, trace = _probe(t["url"])
    if verdict == "UNREACHABLE" and not any(n.startswith("refused by prober policy") for n in notes):
        first = "; ".join(notes) or "no detail"
        first_requests = trace.get("requests")
        verdict, notes, v1, v1_notes, trace = _probe(t["url"])
        if verdict == "UNREACHABLE":
            notes = [f"unreachable on both attempts (first: {first})"] + notes
        else:
            notes = [f"first attempt unreachable ({first}); answered on immediate retry"] + notes
        # The row's request count is the TOTAL across both attempts. Unknown on either side
        # makes the total unknown; it is never silently treated as zero.
        total = (None if first_requests is None or trace.get("requests") is None
                 else first_requests + trace["requests"])
        probe = {"verb": trace.get("verb"), "get_status": trace.get("get_status"),
                 "requests": total, "at_utc": at, "attempts": 2}
        return {"host": t["host"], "url": t["url"], "verdict": verdict, "notes": notes,
                "v1": v1, "v1_notes": v1_notes, "retried": True, "probe": probe}
    probe = {"verb": trace.get("verb"), "get_status": trace.get("get_status"),
             "requests": trace.get("requests"), "at_utc": at, "attempts": 1}
    return {"host": t["host"], "url": t["url"], "verdict": verdict, "notes": notes,
            "v1": v1, "v1_notes": v1_notes, "probe": probe}


# --- raw evidence ------------------------------------------------------------------------
#
# preflight.py is the published method and its sha256 is the series' method_sha256, so it is not
# touched. Its fetch() is wrapped for the length of the sweep and the last response each thread saw
# is kept. That is always the response the verdict came from: decide() reads the last fetch, and a
# fetch that raises clears what came before it.

_seen = threading.local()


@contextmanager
def capturing():
    """Keep the last response each thread fetched, for the length of the sweep only."""
    real = preflight.fetch

    def fetch(url, method):
        _seen.response = None
        _seen.response = real(url, method)
        return _seen.response

    preflight.fetch = fetch
    try:
        yield
    finally:
        preflight.fetch = real


def read_max_timeout(headers: dict, body: bytes) -> dict:
    """accepts[0].maxTimeoutSeconds, from the same challenge and the same entry decide() reads.

    valid    a positive whole number
    invalid  present and anything else, strings such as "300" included
    missing  absent or null
    no_entry there is no accepts[0] object to read it from

    WHY WHOLE AND POSITIVE. The v2 spec makes the field a required number. The reference client adds
    it to the clock and hands the sum to BigInt: absent or fractional throws, a string is glued on
    instead of added, and zero or less has expired before it is signed.
    """
    hdr, bod = preflight.parse_challenge(headers, body)
    ch = hdr if isinstance(hdr, dict) else bod
    accepts = ch.get("accepts") if isinstance(ch, dict) else None
    if not isinstance(accepts, list) or not accepts or not isinstance(accepts[0], dict):
        return {"state": "no_entry"}
    v = accepts[0].get("maxTimeoutSeconds")
    if v is None:
        return {"state": "missing"}
    # 300.0 and 300 are the same number to a JavaScript client, so they are the same here.
    whole = (isinstance(v, int) and not isinstance(v, bool)) or (isinstance(v, float) and v.is_integer())
    return {"state": "valid" if whole and v > 0 else "invalid", "served": json.dumps(v)[:40]}


def evidence_entry(host: str, headers: dict, body: bytes) -> dict:
    """One response as preflight.fetch() returned it, minus cookies, within the caps."""
    removed = sorted(k for k in headers if k.lower() in COOKIE_HEADERS)
    kept = {str(k): str(v) for k, v in headers.items() if k not in removed}
    if sum(len(k) + len(v) for k, v in kept.items()) > HEADERS_CAP:
        removed = sorted(k for k in headers if k.lower() != "payment-required")
        kept = {k: v for k, v in kept.items() if k not in removed}
    return {"host": host, "status": 402, "headers": kept, "headers_removed": removed,
            "body_base64": base64.b64encode(body[:BODY_CAP]).decode("ascii"),
            "body_bytes": len(body), "body_sha256": hashlib.sha256(body).hexdigest(),
            "complete": len(body) <= BODY_CAP}


def observe_kept(t: dict) -> tuple[dict, dict | None]:
    """observe(), plus what the response behind it adds: the timeout on every 402 row, and an
    evidence entry for every 402 that did not read OK."""
    _seen.response = None
    row = observe(t)
    response, _seen.response = _seen.response, None
    if response is None or response[0] != 402:
        return row, None
    _, headers, body = response
    try:
        row["max_timeout"] = read_max_timeout(headers, body)
    except Exception as e:  # noqa: BLE001
        row["max_timeout"] = {"state": "error", "note": type(e).__name__}
    if row["verdict"] == "OK":
        return row, None
    try:
        return row, evidence_entry(t["host"], headers, body)
    except Exception as e:  # noqa: BLE001
        return row, {"host": t["host"], "complete": False, "error": type(e).__name__}


def pack_evidence(date: str, entries: list[dict]) -> bytes:
    """The evidence file's exact bytes. Past the total cap an entry keeps its hash and length and
    loses its bytes, and says so."""
    kept, size = [], 0
    for e in sorted(entries, key=lambda e: e["host"]):
        n = len(json.dumps(e))
        if size + n > EVIDENCE_CAP:
            e = {k: v for k, v in e.items() if k not in ("headers", "headers_removed", "body_base64")}
            e.update(complete=False, error="over the day's size cap")
        else:
            size += n
        kept.append(e)
    doc = {"schema": EVIDENCE_SCHEMA, "date": date, "entries": kept}
    return gzip.compress(json.dumps(doc, sort_keys=True, separators=(",", ":")).encode("ascii"),
                         mtime=0)


def replay(packed: bytes, rows: list[dict]) -> dict:
    """Re-derive the verdict of every complete entry from the kept bytes alone. No network."""
    by_host = {r["host"]: r for r in rows}
    entries = json.loads(gzip.decompress(packed))["entries"]
    incomplete, mismatched = [], []
    for e in entries:
        if not e["complete"]:
            incomplete.append(e["host"])
            continue
        headers, body, row = e["headers"], base64.b64decode(e["body_base64"]), by_host.get(e["host"])
        try:
            verdict, notes, _ = preflight.decide(402, headers, body)
            v1, v1_notes = preflight.v1_verdict(body)
        except Exception as x:  # noqa: BLE001
            # The shape _probe() records when the same exception is raised during the sweep.
            notes = v1_notes = [f"{type(x).__name__} during classify"]
            verdict, v1 = "UNREACHABLE", "V1_NO_BODY"
        # A retried row carries one extra note in front, about the retry and not the response.
        if row is None or (verdict, notes, v1, v1_notes, read_max_timeout(headers, body)) != (
                row["verdict"], row["notes"][1 if row.get("retried") else 0:],
                row["v1"], row["v1_notes"], row.get("max_timeout")):
            mismatched.append(e["host"])
    return {"entries": len(entries), "matched": len(entries) - len(incomplete) - len(mismatched),
            "mismatched": mismatched, "incomplete": incomplete}


def raw_evidence(date: str, rows: list[dict], entries: list[dict], where: dict) -> tuple[dict, bytes | None]:
    """(what the signed manifest says about the evidence file, the file's bytes or None)."""
    base = {"rule": ("the response behind every row whose final answer was HTTP 402 and whose verdict "
                     "is not OK, as the checker received it, without cookies"),
            "replay_with": "python snapshot.py --replay " + date}
    # A server can repeat the caller's address back in its answer. From the hosted runner that is
    # GitHub's address; from anywhere else it could be a person's, which vantage() promises never
    # to publish.
    if where.get("class") != "ci-runner":
        return {**base, "status": "skipped", "note": "kept only from the hosted runner"}, None
    try:
        packed = pack_evidence(date, entries)
    except Exception as e:  # noqa: BLE001
        return {**base, "status": "error", "note": f"{type(e).__name__} packing the evidence"}, None
    base.update(file=EVIDENCE_FILE, sha256=hashlib.sha256(packed).hexdigest(), bytes=len(packed))
    try:
        result = replay(packed, rows)
        return {**base, "status": "mismatch" if result["mismatched"] else "ok", **result}, packed
    except Exception as e:  # noqa: BLE001
        # The bytes cannot be collected again, so they are kept even when checking them failed.
        return {**base, "status": "error", "note": f"{type(e).__name__} replaying the evidence"}, packed


def replay_day(date: str | None) -> int:
    """Re-derive a recorded day's verdicts from its evidence file. Reads disk only."""
    day = SNAPSHOTS / date if date else max(p.parent for p in SNAPSHOTS.glob("*/observation.json"))
    doc = json.loads((day / "observation.json").read_bytes())
    said = doc["manifest"].get("raw_evidence")
    if said is None:
        print(f"  {day.name}  recorded before raw evidence was kept (it starts with schema /4)")
        return 0
    if "sha256" not in said:
        print(f"  {day.name}  NO EVIDENCE: {said['status']}, {said.get('note')}")
        return 1
    if doc["manifest"]["method_sha256"] != hashlib.sha256((HERE / "preflight.py").read_bytes()).hexdigest():
        print(f"  {day.name}  NOT CHECKED: preflight.py has changed since that day. Check out the "
              "commit that recorded it and run this again.")
        return 1
    packed = (day / EVIDENCE_FILE).read_bytes()
    if hashlib.sha256(packed).hexdigest() != said["sha256"]:
        print(f"  {day.name}  HASH MISMATCH: {EVIDENCE_FILE} is not the file the manifest names")
        return 1
    r = replay(packed, doc["observations"])
    print(f"  {day.name}  {r['matched']} of {r['entries']} re-derived from the kept bytes, "
          f"{len(r['incomplete'])} too large to re-derive, {len(r['mismatched'])} different"
          + "".join(f"\n    {h}" for h in r["mismatched"]))
    return 1 if r["mismatched"] else 0


def build(date: str) -> tuple[dict, bytes | None]:
    """(the observation, the evidence file's bytes or None when none was kept)."""
    tg, tmeta = targets()
    print(f"  probing {len(tg)} hosts (one unauthenticated request each, nothing paid)\n")
    started = datetime.now(timezone.utc)
    t0 = time.time()
    with capturing(), ThreadPoolExecutor(max_workers=WORKERS) as ex:
        rows, kept = zip(*ex.map(observe_kept, tg))
    ended = datetime.now(timezone.utc)

    counts = Counter(r["verdict"] for r in rows)
    answered = sum(v for k, v in counts.items() if k != "UNREACHABLE")
    rate = answered / max(len(rows), 1)
    print(f"  answered {answered}/{len(rows)} ({rate*100:.1f}%) in {time.time()-t0:.0f}s")
    for k, v in counts.most_common():
        print(f"    {k:<16} {v:>5}")
    if rate < MIN_ANSWER_RATE:
        sys.exit(f"\n  ABORT: only {rate*100:.1f}% answered, floor is {MIN_ANSWER_RATE*100:.0f}%. "
                 "A partial run is a different population, not a smaller one. Nothing written.")

    # Deliberately AFTER the answer-rate gate. A day that is about to abort should not spend
    # fifteen minutes probing anybody, and a census attached to a run that was never written
    # would be measuring nothing.
    signed = signed_manifest_census()
    where = vantage()
    said, packed = raw_evidence(date, rows, [e for e in kept if e], where)
    print(f"  raw evidence: {said['status']}, {said.get('entries', 0)} responses, "
          f"{said.get('matched', 0)} re-derived, {said.get('bytes', 0):,} bytes")
    timeouts = Counter(r["max_timeout"]["state"] for r in rows if "max_timeout" in r)

    harvest = json.loads((HERE / "harvest_meta.json").read_text(encoding="utf-8")) \
        if (HERE / "harvest_meta.json").exists() else {}

    doc = {
        "schema": SCHEMA,
        "rail": RAIL,
        "date": date,
        "manifest": {
            "hosts_observed": len(rows),
            "answered": answered,
            "answer_rate": round(rate, 4),
            "verdicts": dict(counts.most_common()),
            # Read straight out of preflight so it can never drift from what the code can
            # actually emit. Walter ported classify() and found the vocabulary is nine, not the
            # six I told him in Slack: WARN, UNPARSEABLE and UNKNOWN_NETWORK are all reachable
            # and my data simply has not produced them yet. A verdict set that lives in a chat
            # message is not a schema, so it lives in the file now. Deliberately NOT folded:
            # WARN is not OK, and UNPARSEABLE is not BLOCKED. Two observers should disagree
            # loudly rather than agree because both flattened the same distinction.
            "verdict_vocabulary": dict(sorted(preflight.VERDICT_NOTE.items())),
            "signed_manifests": signed,
            "raw_evidence": said,
            "max_timeout": {
                "definition": ("accepts[0].maxTimeoutSeconds on every row whose final answer was HTTP "
                               "402. valid: a positive whole number. invalid: present and anything "
                               "else. missing: absent or null. no_entry: no accepts[0] to read. It "
                               "does not change the verdict."),
                "rows": sum(timeouts.values()),
                "states": dict(timeouts.most_common()),
            },
            "vantage": where,
            "sweep_started_utc": started.isoformat(),
            "sweep_ended_utc": ended.isoformat(),
            "method": ("preflight.classify_both(url) — one to three unauthenticated requests per "
                       "host: a GET, then a POST when the GET did not produce a challenge, plus "
                       "one immediate retry when the only thing the "
                       "first attempt observed was a transport failure. Nothing signed, nothing "
                       "paid. A verdict describes what the endpoint served at that moment and "
                       "nothing about the operator."),
            "retry_rule": ("one immediate retry, UNREACHABLE first attempts only, never policy "
                           "refusals, never answers; retried rows carry retried=true"),
            "method_sha256": hashlib.sha256(
                (HERE / "preflight.py").read_bytes()).hexdigest(),
            "snapshot_script_sha256": hashlib.sha256(
                Path(__file__).read_bytes()).hexdigest(),
            "target_list_source": tmeta.get("source", "targets.json"),
            "target_list_count": tmeta.get("count", len(tg)),
            "target_list_sha256": hashlib.sha256(
                (HERE / "targets.json").read_bytes()).hexdigest()
            if (HERE / "targets.json").exists() else None,
            "target_list_collected_at_utc": (tmeta.get("collected_at_utc")
                                             or harvest.get("collected_at_utc")),
            "target_list_caveat": tmeta.get("source_caveat") or harvest.get("caveat"),
            "known_limits": [
                "A host whose first probe fails at the transport layer gets one immediate "
                "retry, because a failed fetch can only bias toward UNREACHABLE, never toward "
                "OK. A host down for both attempts still reads UNREACHABLE, and UNREACHABLE is "
                "recorded and never treated as a state change. Retried rows say so on the row.",
                "Verdicts are point-in-time. Comparing two dates measures the pair of "
                "observations, not an operator's intent.",
                "Each verdict is ONE sample from a window of about three minutes per day, not a "
                "uniform draw over the day. The window is whenever the scheduler delivers the "
                "04:17 UTC job, which it has done from half an hour to more than six hours late, "
                "and it is recorded in this manifest as sweep_started_utc and sweep_ended_utc: "
                "read those, never the schedule. Each verdict is also one to three requests, not "
                "one (GET, POST fallback, transport retry), and the row's `probe` object records "
                "which verb answered, how many requests it took, and when. Against an instrument "
                "with intraday resolution, compare inside that window and with that draw count; a "
                "whole-day rate is the wrong comparator and will make this census look better "
                "than it is on a flapping host.",
                "A 5xx is recorded NO_402, because the probe obtained no payment challenge, "
                "but its note says the origin failed rather than that the endpoint is not "
                "payment-gated: a server erroring says nothing about how a route is configured. "
                "Corrected 2026-09-14; before that date those rows carry the old note. Read the "
                "status out of the note to separate them, and see origin_error_history.py, which "
                "reports the 14-day not-gated census both ways. The verdict is deliberately "
                "unchanged, so no published count moves.",
                "An HTTP 429 is recorded RATE_LIMITED and is NOT counted as not-payment-gated. "
                "A rate-limit response describes the conversation, not whether the endpoint "
                "sells anything. Before 2026-09-13 it was filed NO_402: 39 host-days on two "
                "hosts, both of which served a readable 402 on the days their 429 lifted. The "
                "signed files are never rewritten, so those rows still read NO_402 and carry "
                "the status in the note; rate_limited_history.py lists them and derived scripts "
                "read the status rather than the label. From 2026-09-13 a 429 on the GET also "
                "stops the POST fallback, so a host that says slow down is asked once, not twice.",
                "The target list is itself a snapshot of a live registry and shifts between runs.",
                "manifest.signed_manifests is a SECOND sweep over a SMALLER, separately pinned "
                "population (manifest_hosts.json), not over the target list above. Read its counts "
                "against its own population field and never against hosts_observed. Its status "
                "field says whether that day's run is quotable at all.",
                "Raw responses are kept only for a 402 that did not read OK, from schema /4 on. For "
                "every other row the verdict, the notes and the probe trace are all there is. Repeated "
                "headers are kept once, because the checker reads them once. A response over the size "
                "cap keeps its full length and sha256 but cannot be re-derived, and "
                "manifest.raw_evidence lists it under incomplete.",
            ],
        },
        "observations": sorted(rows, key=lambda r: r["host"]),
    }
    return doc, packed


def canonical(obj: dict) -> bytes:
    # backslashreplace only ever touches a lone surrogate, which UTF-8 cannot carry and JSON writes
    # as \ud800. A host can put one in its network name, and without this that one host would crash
    # the save and lose the day.
    return json.dumps(obj, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=False).encode("utf-8", "backslashreplace")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--date", default=datetime.now(timezone.utc).date().isoformat())
    ap.add_argument("--skip-if-exists", action="store_true",
                    help="exit 0 instead of erroring when the date is already recorded. For the "
                         "scheduler, which fires several times a day on purpose so that one "
                         "delayed or dropped run cannot put a hole in the series.")
    ap.add_argument("--replay", nargs="?", const="", metavar="DATE",
                    help="offline: re-derive a recorded day's verdicts from its kept responses "
                         "(the newest day when no date is given)")
    a = ap.parse_args(argv)
    if a.replay is not None:
        return replay_day(a.replay)

    out = SNAPSHOTS / a.date
    if (out / "observation.json").exists():
        if a.skip_if_exists:
            print(f"  {a.date} already recorded — nothing to do.")
            return 0
        sys.exit(f"  {a.date} already exists. The archive is append-only; refusing to overwrite.")

    priv, pub_hex, key_id = load_or_create_key()

    doc, packed = build(a.date)
    out.mkdir(parents=True, exist_ok=True)
    if packed is not None:
        # Written first: the signed observation must never name a file that is not there.
        try:
            (out / EVIDENCE_FILE).write_bytes(packed)
        except OSError as e:
            (out / EVIDENCE_FILE).unlink(missing_ok=True)      # never leave half a file behind
            doc["manifest"]["raw_evidence"] = {"status": "error",
                                               "note": f"{type(e).__name__} writing {EVIDENCE_FILE}"}
    payload = canonical(doc)
    sig = priv.sign(payload).hex()

    (out / "observation.json").write_bytes(payload)
    # write_bytes, never write_text. On Windows write_text translates newlines, so this file's
    # hash would depend on which OS produced it. Third parties digest these exact bytes and an
    # anchored digest is permanent. Caught 2026-08-12 when GitHub served 591 bytes for a file
    # that was 603 locally.
    (out / "signature.json").write_bytes((json.dumps({
        "schema": "verity-index-signature/1",
        "signs": "observation.json",
        "payload_sha256": hashlib.sha256(payload).hexdigest(),
        "payload_bytes": len(payload),
        "algorithm": "Ed25519",
        "key_id": key_id,
        "public_key_hex": pub_hex,
        "signature_hex": sig,
        "signed_at_utc": datetime.now(timezone.utc).isoformat(),
        "verify": "python verify_snapshot.py " + a.date,
    }, indent=1) + "\n").encode("utf-8"))

    print(f"\n  wrote snapshots/{a.date}/observation.json  ({len(payload):,} bytes)")
    print(f"  signed with {key_id}")
    print(f"  verify: python verify_snapshot.py {a.date}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
