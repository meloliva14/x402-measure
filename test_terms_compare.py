"""Checks for comparator v2 (terms_compare.py and the two _v2 scripts). Run: python test_terms_compare.py

Offline. The probes are replaced with fixed answers, so nothing here touches the network.
"""
import dialect_agreement as DA1
import dialect_agreement_v2 as DA
import partial_vs_wire as PW1
import partial_vs_wire_v2 as PW
import settlement as S
import terms_compare as T

ok = True


def check(name, cond):
    global ok
    ok &= bool(cond)
    print(("PASS " if cond else "FAIL ") + name)


USDC_BASE = "0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913"
PAY_EVM = "0x4f71b54bda02913833589fcd6edb6e08f4c7c32d"
MINT = "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v"      # Solana USDC
MINT_CASE = "ePjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v"  # one letter's case changed

# The premise: a case change in base58 is a different key, in hex it is the same address.
check("a base58 case change decodes to different bytes", S.b58decode(MINT) != S.b58decode(MINT_CASE))
check("hex addresses fold", T.canon_address(USDC_BASE) == T.canon_address(USDC_BASE.lower()))
check("base58 does not fold", T.canon_address(MINT) != T.canon_address(MINT_CASE))
check("an upper-case 0X prefix is not folded into the 0x spelling",
      T.canon_address("0X" + USDC_BASE[2:]) != T.canon_address(USDC_BASE))
check("whitespace around an address is ignored", T.canon_address(f" {MINT} ") == MINT)
check("an empty address is absent, not a value", T.canon_address("  ") is None)
SOL_NET = "solana:5eykt4UsFv8P8NJdTREpY1vzqKqZKvdp"
check("a Solana CAIP-2 id differing only in case is a different network",
      T.canon_network(SOL_NET) != T.canon_network(SOL_NET.replace("5eykt4Us", "5EYKT4US")))
check("v1 network names still map to CAIP-2, whatever their case",
      T.canon_network("Base") == T.canon_network("base") == T.canon_network("eip155:8453") == "eip155:8453")
check("v1 lowercasing did hide the Solana network difference (the bug this fixes)",
      DA1._canon_network(SOL_NET) == DA1._canon_network(SOL_NET.replace("5eykt4Us", "5EYKT4US")))
check("v1 lowercasing did hide the base58 difference (the bug this fixes)",
      DA1._norm({"payTo": MINT})["payTo"] == DA1._norm({"payTo": MINT_CASE})["payTo"])


def v2body(**k):
    return {"x402Version": 2, "accepts": [k]}


def dialect(hdr, body):
    DA1.probe = lambda url: (hdr, body)
    return DA.check({"host": "h.example", "url": "https://h.example/pay"})


SOL = "solana:5eykt4UsFv8P8NJdTREpY1vzqKqZKvdp"
full = dict(network=SOL, amount="10000", asset=MINT, payTo="FmC5pYspDdjBntYdyjcaTmHknVjNvLPUA8cqY5fvCuKk")
r = dialect(v2body(**full), v2body(**full))
check("all four equal is agree", r["verdict"] == "agree" and r["compared"] == list(DA.FIELDS))
check("agree keeps the terms both sides stated",
      r["terms"]["header"]["asset"] == MINT and r["terms"]["body"]["payTo"] == full["payTo"])

r = dialect(v2body(**full), v2body(**dict(full, asset=MINT_CASE)))
check("a Solana mint differing only in case is DISAGREE",
      r["verdict"] == "DISAGREE" and r["diffs"] == [{"field": "asset", "header": MINT, "body": MINT_CASE}])

evm = dict(network="eip155:8453", amount="10000", asset=USDC_BASE, payTo=PAY_EVM)
r = dialect(v2body(**evm), {"x402Version": 1, "accepts": [dict(network="base", maxAmountRequired="10000",
                                                                 asset=USDC_BASE.lower(), payTo=PAY_EVM.upper().replace("0X", "0x"))]})
check("v1 body and v2 header spelling one Base offer differently is agree", r["verdict"] == "agree")

r = dialect(v2body(amount="10000"), v2body(amount="10000", asset=USDC_BASE))
check("amount alone is agree-partial, not agree (the agents.freederia.com case)",
      r["verdict"] == "agree-partial" and r["compared"] == ["amount"]
      and r["not_compared"] == ["asset", "payTo", "network"])

r = dialect(v2body(scheme="exact"), v2body(scheme="exact"))
check("no field on both sides is unknown", r["verdict"] == "unknown")
check("a response without both dialects is not-both", dialect(None, v2body(**evm))["verdict"] == "not-both")


def manifest(offer, wire):
    PW1._offer_with_url = lambda host: (offer, "https://h.example/pay")
    PW1.challenge = lambda url: wire
    return PW.check({"host": "h.example"})


r = manifest({"network": "base", "payTo": PAY_EVM}, v2body(**evm))
check("manifest 'base' against wire eip155:8453 agrees (v1 counted it as a difference)",
      r["verdict"] == "agrees" and r["compared"] == ["payTo", "network"])

r = manifest({"asset": "USDC", "network": "base"}, v2body(**evm))
check("a symbol where the contract address belongs still disagrees",
      r["verdict"] == "disagrees" and [d["field"] for d in r["diffs"]] == ["asset"])

r = manifest({"payTo": full["payTo"].lower(), "network": SOL}, v2body(**full))
check("a Solana payTo differing only in case disagrees", r["verdict"] == "disagrees")

r = manifest({"payTo": PAY_EVM, "network": "base"}, v2body(network="eip155:8453", amount="1"))
check("a claimed field missing from the wire is agrees-partial",
      r["verdict"] == "agrees-partial" and r["not_compared"] == ["payTo"])
check("the manifest and wire terms are kept", r["terms"]["manifest"]["payTo"] == PAY_EVM
      and r["terms"]["wire"]["network"] == "eip155:8453")

check("no readable 402 is unknown", manifest({"payTo": PAY_EVM}, None)["verdict"] == "unknown")
check("no payment field in the manifest is nothing-actionable",
      manifest({"description": "x"}, v2body(**evm))["verdict"] == "nothing-actionable")

print("ALL PASS" if ok else "SOME FAILED")
