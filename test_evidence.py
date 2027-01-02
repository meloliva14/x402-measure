"""The kept responses must re-derive the published verdicts, and keeping them must never cost a day.

No network: preflight.fetch is a fake and the archive is a temporary folder.

    python test_evidence.py
"""
from __future__ import annotations

import base64
import contextlib
import copy
import gzip
import hashlib
import io
import json
import os
import tempfile
from pathlib import Path

import preflight
import snapshot
import verify_snapshot

EVM = {"scheme": "exact", "network": "eip155:8453", "asset": "0xA", "payTo": "0xB", "amount": "1",
       "maxTimeoutSeconds": 300, "extra": {"name": "USDC", "version": "2"}}


def ch(*accepts, **top):
    return json.dumps({"x402Version": 2, "accepts": list(accepts), **top}).encode()


def hdr(body):
    return {"PAYMENT-REQUIRED": base64.b64encode(body).decode()}


NO_EXTRA = {k: v for k, v in EVM.items() if k != "extra"}
# host -> the answers its fetches give, in order, and what the census must make of them.
HOSTS = {
    "ok": ([(402, hdr(ch(EVM)), b"")], "OK", "valid"),
    "ok-no-timeout": ([(402, hdr(ch({**EVM, "maxTimeoutSeconds": None})), b"")], "OK", "missing"),
    "ok-text-timeout": ([(402, hdr(ch({**EVM, "maxTimeoutSeconds": "300"})), b"")], "OK", "invalid"),
    "blocked": ([(402, {**hdr(ch(NO_EXTRA)), "Set-Cookie": "sid=SECRET", "X-Other": "1"}, b"\x00\xff")],
                "BLOCKED", "valid"),
    "v1-body": ([(402, {}, ch({"network": "base", "maxAmountRequired": "1"}))], "V1", "missing"),
    "solana": ([(402, {}, ch({"network": "solana:x", "maxTimeoutSeconds": 60}))], "NON_EVM", "valid"),
    # UTF-8 cannot carry this character; it must not crash the save.
    "broken-char": ([(402, {}, b'{"accepts":[{"network":"\\ud800"}]}')], "UNKNOWN_NETWORK", "missing"),
    "unreadable": ([(402, {}, b"<html>")], "UNPARSEABLE", "no_entry"),
    "post": ([(200, {}, b"free"), (402, {}, ch(NO_EXTRA))], "BLOCKED", "valid"),
    "retried": ([TimeoutError(), (402, {}, ch(NO_EXTRA))], "BLOCKED", "valid"),
    # accepts[0] is not an object: decide() raises, the row reads UNREACHABLE, the answer was a 402.
    "raises": ([(402, {}, b'{"accepts":["x"]}')] * 2, "UNREACHABLE", "no_entry"),
    "big": ([(402, hdr(ch(NO_EXTRA)), b"x" * (snapshot.BODY_CAP + 1))], "BLOCKED", "valid"),
    "free": ([(200, {}, b"a"), (200, {}, b"b")], "NO_402", None),
    "busy": ([(429, {}, b"")], "RATE_LIMITED", None),
    # The GET was answered, the POST never was: there is no final answer to keep.
    "lost": ([(200, {}, b"free"), TimeoutError()] * 2, "UNREACHABLE", None),
    # The retry got no answer at all, so the first attempt's 402 is not this row's answer.
    "raises-then-lost": ([(402, {}, b'{"accepts":["x"]}'), TimeoutError()], "UNREACHABLE", None),
    "down": ([TimeoutError(), TimeoutError()], "UNREACHABLE", None),
}
KEPT = {h for h, (_, verdict, timeout) in HOSTS.items() if timeout and verdict != "OK"}


def record(day, root, hosts=HOSTS, vantage="true"):
    """One full recorded day through main(): sweep, evidence, signature, files."""
    queues = {h: list(a) for h, (a, *_) in hosts.items()}

    def fetch(url, method):
        a = queues[url].pop(0)
        if isinstance(a, Exception):
            raise a
        return a

    real = preflight.fetch
    preflight.fetch = fetch
    os.environ.update(GITHUB_ACTIONS=vantage, VERITY_INDEX_KEY="11" * 32)
    snapshot.targets = lambda: ([{"host": h, "url": h} for h in hosts], {})
    snapshot.signed_manifest_census = lambda: {"status": "skipped"}
    snapshot.MIN_ANSWER_RATE = 0
    snapshot.SNAPSHOTS = verify_snapshot.SNAPSHOTS = root / "snapshots"
    snapshot.PUBKEY, verify_snapshot.HERE = root / "index-pubkey.json", root
    try:
        assert snapshot.main(["--date", day]) == 0
        assert preflight.fetch is fetch, "the wrapper was left installed"
    finally:
        preflight.fetch = real
    folder = root / "snapshots" / day
    return folder, json.loads((folder / "observation.json").read_bytes())


def test_every_case(root):
    folder, doc = record("2027-01-04", root)
    rows = {r["host"]: r for r in doc["observations"]}
    for h, (_, verdict, timeout) in HOSTS.items():
        assert rows[h]["verdict"] == verdict, (h, rows[h])
        assert rows[h].get("max_timeout", {}).get("state") == timeout, (h, rows[h])
    said = doc["manifest"]["raw_evidence"]
    packed = (folder / "evidence.json.gz").read_bytes()
    entries = {e["host"]: e for e in json.loads(gzip.decompress(packed))["entries"]}
    assert set(entries) == KEPT
    assert said["status"] == "ok" and said["mismatched"] == [] and said["incomplete"] == ["big"], said
    assert said["entries"] == len(KEPT) and said["matched"] == len(KEPT) - 1, said
    assert said["sha256"] == hashlib.sha256(packed).hexdigest() and said["bytes"] == len(packed)
    assert doc["manifest"]["max_timeout"]["rows"] == sum(t is not None for _, _, t in HOSTS.values())
    # exact bytes, no cookie, the cookie's absence declared
    assert base64.b64decode(entries["blocked"]["body_base64"]) == b"\x00\xff"
    assert entries["blocked"]["headers_removed"] == ["Set-Cookie"]
    assert b"SECRET" not in gzip.decompress(packed) and entries["blocked"]["headers"]["X-Other"] == "1"
    big = entries["big"]
    assert big["body_bytes"] == snapshot.BODY_CAP + 1 and not big["complete"]
    assert len(base64.b64decode(big["body_base64"])) == snapshot.BODY_CAP
    assert big["body_sha256"] == hashlib.sha256(b"x" * (snapshot.BODY_CAP + 1)).hexdigest()
    assert verify_snapshot.check(folder) and snapshot.replay_day("2027-01-04") == 0
    assert snapshot.replay_day("") == 0


def test_rows_are_otherwise_what_they_were(root):
    """The same answers through the untouched observe() give the same row, minus the new key."""
    _, doc = record("2027-01-05", root)
    for r in doc["observations"]:
        queue, real = list(HOSTS[r["host"]][0]), preflight.fetch

        def fetch(url, method):
            a = queue.pop(0)
            if isinstance(a, Exception):
                raise a
            return a
        preflight.fetch = fetch
        try:
            plain = snapshot.observe({"host": r["host"], "url": r["host"]})
        finally:
            preflight.fetch = real
        new = {k: v for k, v in r.items() if k != "max_timeout"}
        for row in (plain, new):
            row["probe"].pop("at_utc")
        assert new == plain, (new, plain)


def test_tampering_is_caught(root):
    folder, doc = record("2027-01-06", root)
    ev, good = folder / "evidence.json.gz", (folder / "evidence.json.gz").read_bytes()
    ev.write_bytes(good + b"x")
    assert not verify_snapshot.check(folder) and snapshot.replay_day("2027-01-06") == 1
    ev.unlink()
    assert not verify_snapshot.check(folder)
    ev.write_bytes(good)
    assert verify_snapshot.check(folder)
    # every published field of every complete row is really compared
    for field, value in (("verdict", "OK"), ("v1", "V1_OK"), ("notes", ["other"]),
                         ("v1_notes", ["other"]), ("max_timeout", {"state": "missing"})):
        for host in KEPT - {"big"}:
            rows = copy.deepcopy(doc["observations"])
            row = next(r for r in rows if r["host"] == host)
            if row[field] == value:
                continue
            row[field] = value
            assert snapshot.replay(good, rows)["mismatched"] == [host], (host, field)


def test_a_fault_never_costs_the_day(root):
    def boom(*a, **k):
        raise RuntimeError("x")
    for i, name in enumerate(("read_max_timeout", "evidence_entry", "pack_evidence", "replay")):
        real = getattr(snapshot, name)
        setattr(snapshot, name, boom)
        try:
            folder, doc = record(f"2027-02-0{i + 1}", root)
        finally:
            setattr(snapshot, name, real)
        rows = {r["host"]: r["verdict"] for r in doc["observations"]}
        assert rows == {h: v for h, (_, v, _) in HOSTS.items()}, name
        assert verify_snapshot.check(folder), name
        said = doc["manifest"]["raw_evidence"]
        assert said["status"] == ("ok" if name == "evidence_entry" else "error"), (name, said)
        assert (folder / "evidence.json.gz").exists() == (name != "pack_evidence"), name
        # what the day could not check itself can still be checked later, when the bytes were kept
        assert snapshot.replay_day(folder.name) == (name in ("pack_evidence", "read_max_timeout")), name

    real = Path.write_bytes

    def full(self, data):
        if self.name == snapshot.EVIDENCE_FILE:
            real(self, data[:10])
            raise OSError("disk full")
        return real(self, data)
    Path.write_bytes = full
    try:
        folder, doc = record("2027-02-09", root)
    finally:
        Path.write_bytes = real
    assert doc["manifest"]["raw_evidence"]["status"] == "error" and verify_snapshot.check(folder)
    assert not (folder / "evidence.json.gz").exists()


def test_not_kept_off_the_hosted_runner(root):
    folder, doc = record("2027-03-01", root, vantage="false")
    assert doc["manifest"]["raw_evidence"]["status"] == "skipped"
    assert not (folder / "evidence.json.gz").exists() and verify_snapshot.check(folder)
    assert doc["manifest"]["max_timeout"]["rows"] > 0


def test_a_flood_stays_under_the_cap(root):
    noise = base64.b64encode(os.urandom(48 * 1024))
    hosts = {f"h{i:03d}": ([(402, {"X-Big": "y" * 70_000, **hdr(ch(NO_EXTRA))}, noise)],) for i in range(300)}
    folder, doc = record("2027-04-01", root, hosts=hosts)
    said = doc["manifest"]["raw_evidence"]
    assert said["bytes"] < snapshot.EVIDENCE_CAP * 1.1 and said["status"] == "ok", said["bytes"]
    assert said["matched"] > 50 and len(said["incomplete"]) + said["matched"] == 300
    entries = json.loads(gzip.decompress((folder / "evidence.json.gz").read_bytes()))["entries"]
    assert entries[0]["headers_removed"] == ["X-Big"] and entries[0]["complete"]
    assert entries[-1]["body_sha256"] == hashlib.sha256(noise).hexdigest() and "headers" not in entries[-1]


def test_timeout_states():
    for raw, state in (("300", "valid"), ("300.0", "valid"), ("1e3", "valid"), ("0", "invalid"),
                       ("-5", "invalid"), ("1.5", "invalid"), ('"300"', "invalid"), ("true", "invalid"),
                       ("[]", "invalid"), ("NaN", "invalid"), ("1e999", "invalid"), ("null", "missing"),
                       ('"\\ud800"', "invalid")):
        got = snapshot.read_max_timeout({}, b'{"accepts":[{"maxTimeoutSeconds":%s}]}' % raw.encode())
        assert got["state"] == state, (raw, got)
        snapshot.canonical(got)
    for body in (b"", b"[]", b"{}", b'{"accepts":[]}', b'{"accepts":{}}', b'{"accepts":["x"]}'):
        assert snapshot.read_max_timeout({}, body) == {"state": "no_entry"}, body
    # the header wins over the body, as it does for the verdict
    h = hdr(b'{"accepts":[{"maxTimeoutSeconds":5}]}')
    assert snapshot.read_max_timeout(h, b'{"accepts":[{}]}')["served"] == "5"


if __name__ == "__main__":
    for name, test in list(globals().items()):
        if name.startswith("test_"):
            with contextlib.redirect_stdout(io.StringIO()) as out:
                try:
                    if test.__code__.co_argcount:
                        with tempfile.TemporaryDirectory() as tmp:
                            test(Path(tmp))
                    else:
                        test()
                except BaseException:
                    print(out.getvalue())
                    raise
            print(f"  ok  {name}")
    print("ALL PASS")
