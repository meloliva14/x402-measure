"""Checks for settlement.py. Run: python test_settlement.py

Offline. The hashing and address derivation are checked against values read from the chain, not
against the script's own output, and every verdict path is checked against a fake chain.
"""
import sys

import settlement as S

ok = True


def check(name, cond):
    global ok
    ok &= bool(cond)
    print(("PASS " if cond else "FAIL ") + name)


# keccak-256 test vectors (Ethereum's keccak, not NIST SHA3)
check("keccak256('')", S.keccak256(b"").hex() == "c5d2460186f7233c927e7db2dcc703c0e500b653ca82273b7bfad8045d85a470")
check("keccak256('abc')", S.keccak256(b"abc").hex() == "4e03657aea45a94fc7d47ba826c8d667c0d1e6e33a64a036ec44f58fa12d6c45")

# Base USDC's DOMAIN_SEPARATOR(), read from the chain at block 58,703,550 on 2026-11-17
BASE_USDC = "0x833589fcd6edb6e08f4c7c32d4f71b54bda02913"
check("EIP-712 domain of Base USDC matches the chain",
      S.domain_separator("USD Coin", "2", 8453, BASE_USDC)
      == "0x02fa7265e7c5d81118673727957699e4d68f74cd74b7db77da710fe8a2c7834f")
check("a different signing name gives a different domain",
      S.domain_separator("USDC", "2", 8453, BASE_USDC) != S.domain_separator("USD Coin", "2", 8453, BASE_USDC))

# A seller's USDC account on Solana, confirmed to exist and be owned by that wallet at slot 470,592,356
OWNER, USDC = "4syngecZXG1XeiVffWC1vLxpwxHyZnZj8gtBZyJt5DRX", "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v"
ATA = S.associated_token_account(S.solana_key(OWNER), S.solana_key(USDC), "TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA")
check("associated token account derivation matches the chain", ATA == "9epgxNUwS4k3dZYVmwWh4wtjVkFKr825PNHA4bR9qpFJ")
check("the ed25519 base point is on the curve", S.on_ed25519_curve(bytes.fromhex("58" + "66" * 31)))
check("y = 0 is on the curve (x squared is -1, a square because p is 1 mod 4)", S.on_ed25519_curve(bytes(32)))
check("a derived account address is off the curve", not S.on_ed25519_curve(S.solana_key(ATA)))
check("base58 round trip", S.b58encode(S.b58decode(USDC)) == USDC)
check("a key that decodes to more than 32 bytes is refused", S.solana_key("z" * 44) is None)
check("a short string is refused", S.solana_key("abc") is None)

nets = {"eip155:8453": ("evm", 8453), "base": ("evm", 8453), S.SOL_MAINNET: ("solana", None),
        "solana": ("solana", None), "solana:5eykt4UsFv8P8NJdTREpY1vzqKqWZvdp": ("unknown", None),
        "solana:EtWTRABZaYq6iMfeYKouRu166VU2xqa1": ("other", None), "xrpl:0": ("other", None),
        "nonsense": ("unknown", None)}
for net, want in nets.items():
    check(f"network {net} reads as {want[0]}", S.network_of(net) == want)


class FakeChain:
    """A chain where every listed contract exists, with switches for each failure."""
    chain_id, block = 8453, hex(100)

    def __init__(self, domain=None, eip3009=True, permit2=True, blacklisted=False, codeless=()):
        self.domain = domain or S.domain_separator("USD Coin", "2", 8453, BASE_USDC)
        self.eip3009, self.permit2, self.blacklisted, self.codeless = eip3009, permit2, blacklisted, codeless

    def code(self, addr):
        if addr in self.codeless:
            return False
        if addr in (S.PERMIT2, S.PERMIT2_PROXY["exact"], S.PERMIT2_PROXY["upto"]):
            return self.permit2
        return True

    def call(self, to, data):
        if data.startswith(S.SEL["authorizationState"]):
            return "0x" + "0" * 64 if self.eip3009 else None
        if data.startswith(S.SEL["DOMAIN_SEPARATOR"]):
            return self.domain
        if data.startswith(S.SEL["isBlacklisted"]):
            return "0x" + "0" * 63 + ("1" if self.blacklisted else "0")
        if data.startswith(S.SEL["name"]):
            return None
        return None


PAY = "0x1111111111111111111111111111111111111111"


def opt(**kw):
    o = {"scheme": "exact", "asset": BASE_USDC, "payTo": PAY, "extra": {"name": "USD Coin", "version": "2"}}
    o.update(kw)
    return o


def verdict(o, chain=None):
    v, reason, _ = S.judge_evm(o, chain or FakeChain())
    return reason or v


check("a correct option is receivable", verdict(opt()) == "RECEIVABLE")
check("wrong signing name", verdict(opt(extra={"name": "USDC", "version": "2"})) == "signing_domain_mismatch")
check("missing version", verdict(opt(extra={"name": "USD Coin"})) == "domain_fields_missing")
check("zero payTo", verdict(opt(payTo="0x" + "0" * 40)) == "payto_zero_address")
check("payTo is the token", verdict(opt(payTo=BASE_USDC)) == "payto_is_the_token")
check("malformed payTo", verdict(opt(payTo="0x123")) == "payto_malformed")
check("asset with no code", verdict(opt(), FakeChain(codeless=(BASE_USDC,))) == "asset_not_a_contract")
check("token without EIP-3009", verdict(opt(), FakeChain(eip3009=False)) == "token_lacks_eip3009")
check("blacklisted payTo", verdict(opt(), FakeChain(blacklisted=True)) == "payto_blacklisted")
check("permit2 option, Permit2 deployed", verdict(opt(extra={"assetTransferMethod": "permit2"})) == "RECEIVABLE")
check("permit2 option, Permit2 missing",
      verdict(opt(extra={"assetTransferMethod": "permit2"}), FakeChain(permit2=False)) == "permit2_not_deployed")
check("upto uses Permit2 even with no method named", verdict(opt(scheme="upto", extra={}), FakeChain(permit2=False))
      == "permit2_not_deployed")
check("Circle Gateway is not judged", verdict(opt(extra={"name": "GatewayWalletBatched", "version": "1"}))
      == "circle_gateway")
check("an unknown transfer method is not judged", verdict(opt(extra={"assetTransferMethod": "erc7710"}))
      == "transfer_method_not_covered")


class ErrChain(S.Evm):
    """A real Evm whose RPC answers with a rate-limit error object: must raise, never read as absent."""

    def __init__(self):
        self.chain_id, self.block, self.cache, self.urls, self.url = 8453, hex(1), {}, ["x"], "x"

    def rpc(self, method, params):
        return {"jsonrpc": "2.0", "id": 1, "error": {"code": -32005, "message": "rate limited"}}


try:
    ErrChain().call(BASE_USDC, S.SEL["authorizationState"])
    check("an RPC error is never read as a missing function", False)
except RuntimeError:
    check("an RPC error is never read as a missing function", True)


class RevertChain(ErrChain):
    def rpc(self, method, params):
        return {"jsonrpc": "2.0", "id": 1, "error": {"code": 3, "message": "execution reverted"}}


check("a revert is read as absent", RevertChain().call(BASE_USDC, S.SEL["authorizationState"]) is None)

# The head-block read must survive one RPC answering with an error object, and fail loudly if none answers.
_post, _sleep, _rpcs = S.post, S.time.sleep, S.EVM_RPCS
S.time.sleep = lambda s: None
S.EVM_RPCS = {8453: ["a", "b"]}
_heads = []


def _fake_post(url, body):
    if body["method"] == "eth_chainId":
        return {"jsonrpc": "2.0", "id": 1, "result": hex(8453)}
    _heads.append(url)
    if len(_heads) == 1:
        return {"jsonrpc": "2.0", "id": 1, "error": {"code": -32005, "message": "rate limited"}}
    return {"jsonrpc": "2.0", "id": 1, "result": hex(1000)}


S.post = _fake_post
check("a rate-limited head-block read is retried on the next RPC", S.Evm(8453).block == hex(995) and _heads == ["a", "b"])
S.post = lambda url, body: ({"jsonrpc": "2.0", "id": 1, "result": hex(8453)} if body["method"] == "eth_chainId"
                            else {"jsonrpc": "2.0", "id": 1, "error": {"code": -32005, "message": "rate limited"}})
try:
    S.Evm(8453)
    check("no RPC answering the head block ends the run loudly", False)
except RuntimeError:
    check("no RPC answering the head block ends the run loudly", True)
S.post, S.time.sleep, S.EVM_RPCS = _post, _sleep, _rpcs

# Solana reads: each account keeps its own batch's slot, and only an explicit null reads as absent.
import contextlib
import hashlib
import io
import json
import tempfile
from pathlib import Path

import recheck_settlement as R

TOKEN = "TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA"
ACC = {"owner": TOKEN, "lamports": 1, "data": ["", "base64"]}


def _reply(slot, vals):
    return {"jsonrpc": "2.0", "id": 1, "result": {"context": {"slot": slot}, "value": vals}}


def _solana(replies, keys):
    """solana_accounts(keys) with post() answering from `replies`, one function of the batch per call."""
    calls = []

    def post(url, body):
        calls.append(url)
        return replies[min(len(calls), len(replies)) - 1](body["params"][0])
    saved, S.post, S.time.sleep = S.post, post, lambda s: None
    try:
        return S.solana_accounts(keys), calls
    except RuntimeError:
        return None, calls
    finally:
        S.post, S.time.sleep = saved, _sleep


_good = lambda slot: lambda b: _reply(slot, [ACC] * len(b))
_keys = [f"k{i:03}" for i in range(250)]
_res, _calls = _solana([_good(900), _good(700), _good(800)], _keys)
check("each Solana account keeps the slot of its own batch",
      _res and isinstance(_res[1], dict)
      and [_res[1][k] for k in ("k000", "k099", "k100", "k199", "k200", "k249")] == [900, 900, 700, 700, 800, 800])
BAD = {"a short reply": lambda b: _reply(5, [ACC] * (len(b) - 1)),
       "an empty reply": lambda b: _reply(5, []),
       "a reply that is too long": lambda b: _reply(5, [ACC] * (len(b) + 1)),
       "an empty object in place of an account": lambda b: _reply(5, [ACC] * (len(b) - 1) + [{}]),
       "an account with no owner": lambda b: _reply(5, [ACC] * (len(b) - 1) + [{"owner": None}]),
       "a reply with no slot": lambda b: _reply(None, [ACC] * len(b)),
       "an RPC error object": lambda b: {"jsonrpc": "2.0", "id": 1, "error": {"code": 429}}}
for what, bad in BAD.items():
    _res, _calls = _solana([bad, _good(900)], _keys[:3])
    check(f"{what} is read again, and nothing of it is kept",
          _res == ({k: {"owner": TOKEN} for k in _keys[:3]}, {k: 900 for k in _keys[:3]}) and len(_calls) == 2)
    _res, _calls = _solana([bad], _keys[:3])
    check(f"{what} every time ends the run, never a verdict", _res is None and len(_calls) == 6)
_res, _ = _solana([lambda b: _reply(900, [ACC, None, ACC])], _keys[:3])
check("an explicit null reads as absent", _res and _res[0] == {"k000": {"owner": TOKEN}, "k001": None, "k002": {"owner": TOKEN}})
_res, _calls = _solana([_good(900)], [])
check("no keys: no read and no slot", _res == ({}, {}) and _calls == [])

# The same through a whole run: 1,000 Solana options, 250 sellers, so the accounts take three batches.
_key = lambda s: S.b58encode(hashlib.sha256(s.encode()).digest())
NOT_MINT = _key("not a mint")
_list = [{"resource": f"https://h{i}.example/x", "x402Version": 2, "accepts": [
    {"scheme": "exact", "network": S.SOL_MAINNET, "asset": USDC if i else NOT_MINT, "payTo": _key(f"seller {i % 250}")}]}
    for i in range(1000)]
_slots, _absent = {}, set()


def _chain(url, body):
    batch = body["params"][0]
    slot = 1000 - 10 * len({tuple(b) for b in _slots.values()})     # every batch reads a lower slot than the last
    for k in batch:
        _slots[k] = batch
    if USDC in batch:
        return _reply(slot, [None if k == NOT_MINT else ACC for k in batch])
    _absent.update((k, slot) for k in batch[::2])
    return _reply(slot, [None if i % 2 == 0 else ACC for i in range(len(batch))])


with tempfile.TemporaryDirectory() as _tmp:
    Path(_tmp, "listing.json").write_text(json.dumps(_list), encoding="utf-8")
    S.post = _chain
    with contextlib.redirect_stdout(io.StringIO()):
        S.main(["--listing", str(Path(_tmp, "listing.json")), "--out-dir", _tmp])
    S.post = _post
    _out = json.loads(next(Path(_tmp).glob("settlement_*.json")).read_text(encoding="utf-8"))
    _md = next(Path(_tmp).glob("settlement_*.md")).read_text(encoding="utf-8")
_got = {(g["evidence"]["associated_token_account"], g["evidence"]["slot"])
        for g in _out["failing"] if g["reason"] == "no_token_account"}
check("a whole run writes each missing account with the slot it was really read at",
      _got == _absent and len({s for _, s in _got}) == 3)
check("a mint verdict carries the slot of the mint read",
      [g["evidence"] for g in _out["failing"] if g["reason"] == "asset_not_a_mint"] == [{"slot": 1000}])
check("the run's lowest slot is still recorded", _out["pins"]["solana_min_slot"] == min(s for _, s in _absent))
check("the report does not promise a Solana recheck at a past slot",
      "at the block or slot recorded beside it" not in _md and "Solana reads are always current" in _md)


def _recheck(replies):
    calls = []

    def rpc(url, method, params):
        calls.append(url)
        return replies[min(len(calls), len(replies)) - 1](params[0])
    saved, R.rpc, R.time.sleep = R.rpc, rpc, lambda s: None
    try:
        return R.solana_owners(_keys[:3]), len(calls)
    except (SystemExit, KeyError):
        return None, len(calls)
    finally:
        R.rpc, R.time.sleep = saved, _sleep


for what in ("a short reply", "an empty reply", "an empty object in place of an account"):
    check(f"recheck: {what} is read again", _recheck([BAD[what], _good(900)]) == ({k: (TOKEN, 900) for k in _keys[:3]}, 2))
    check(f"recheck: {what} every time stops it", _recheck([BAD[what]]) == (None, 6))



def _holds(reason, answer, network="eip155:8453", **ev):
    """What recheck_settlement.main says about one failing group when the chain answers `answer`."""
    F = {"pins": {"evm": {"8453": {"rpcs": ["x"]}}}, "failing": [
        {"host": "h", "network": network, "asset": BASE_USDC if network != S.SOL_MAINNET else USDC, "payTo": PAY,
         "reason": reason, "options": 1, "evidence": {"block": 100, **ev}}]}
    saved, R.rpc = R.rpc, lambda url, method, params: answer
    try:
        with tempfile.TemporaryDirectory() as tmp, contextlib.redirect_stdout(io.StringIO()) as said:
            Path(tmp, "f.json").write_text(json.dumps(F), encoding="utf-8")
            R.main(str(Path(tmp, "f.json")))
        return said.getvalue().startswith("HOLDS")
    finally:
        R.rpc = saved


_word = lambda x: {"result": "0x" + "0" * 63 + x}
for reason, same, moved, net in (
        ("asset_not_a_mint", _reply(9, [None]), _reply(9, [ACC]), S.SOL_MAINNET),
        ("asset_not_a_mint", _reply(9, [{"owner": "1" * 32}]), _reply(9, [ACC]), S.SOL_MAINNET),
        ("asset_not_a_contract", {"result": "0x"}, {"result": "0x6001"}, "eip155:8453"),
        ("payto_blacklisted", _word("1"), _word("0"), "eip155:8453")):
    check(f"recheck: {reason} is read from the chain, not assumed",
          _holds(reason, same, net) and not _holds(reason, moved, net))
check("recheck: an unanswered blacklist read does not hold", not _holds("payto_blacklisted", {"error": {"code": 429}}))
check("recheck: every reason settlement.py can give is known to the recheck",
      all(f'"{r}"' in Path(R.__file__).read_text(encoding="utf-8") for r in S.REASONS_UNRECEIVABLE))

# The verdict cache: same key must mean same verdict. "0X" fails HEX20 and "0x" passes it.
_PAY = "0x4f71b54bda02913833589fcd6edb6e08f4c7c32d"
_o = lambda pay: {"scheme": "exact", "asset": BASE_USDC, "payTo": pay, "extra": {"name": "USD Coin", "version": "2"}}
check("an upper-case 0X payTo is judged malformed", S.judge_evm(_o("0X" + _PAY[2:]), None)[1] == "payto_malformed")
check("an upper-case 0X payTo does not share a cache entry with the 0x spelling",
      S.cache_key(_o("0X" + _PAY[2:])) != S.cache_key(_o(_PAY)))
check("checksummed and lower-case spellings of one valid address share a cache entry",
      S.cache_key(_o(_PAY.upper().replace("0X", "0x"))) == S.cache_key(_o(_PAY)))
check("a base58 string is never case-folded into another key",
      S.cache_key(_o("FmC5pYspDdjBnt")) != S.cache_key(_o("fmc5pyspddjbnt")))

# The report guard: a host name with hyphenated digits is a name, a stray number is still refused.
from monthly_report import unbacked_numbers
_F = {"hosts": 43, "share": 12.5}
check("a host built from an IP address is not read as figures",
      unbacked_numbers("- agents.204-168-199-108.sslip.io: 43 options", _F) == [])
check("a host that starts with digits is not read as figures",
      unbacked_numbers("- 204-168-199-108.sslip.io: 43 options", _F) == [])
check("a number the JSON does not carry is still refused", unbacked_numbers("43 options on 168 hosts", _F) == ["168"])
check("a decimal is still a figure", unbacked_numbers("12.5% and 12.6%", _F) == ["12.6"])

print("ALL PASS" if ok else "SOME FAILED")
sys.exit(0 if ok else 1)
