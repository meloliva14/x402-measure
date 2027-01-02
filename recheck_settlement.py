#!/usr/bin/env python3
"""Recheck every failing verdict in a settlement file against the chain, independently of settlement.py.

For each failing group in settlement_<day>.json this reads the chain again and reports whether the
failure still holds:
  signing_domain_mismatch   DOMAIN_SEPARATOR() still equals the recorded token value and differs
                            from the recorded listed value
  token_lacks_eip3009       authorizationState() still reverts
  no_token_account          the recorded associated token account still does not exist
  asset_not_a_mint          the asset account still does not exist or is not owned by a token program
  permit2_not_deployed      the recorded addresses still have no code
  asset_not_a_contract      the asset address still has no code
  payto_blacklisted         isBlacklisted(payTo) is still true
  malformed or zero addresses, payTo is the token, domain_fields_missing   need no chain read; restated from the listing
EVM reads use the block recorded in the file when the RPC still serves it, else the latest block,
and the output says which. Solana reads are at the current slot, never the recorded one, because public
Solana RPCs don't serve past state: an account opened after the census ran shows as CHANGED.

Usage: python recheck_settlement.py settlement/settlement_<day>.json
"""
import json
import sys
import time
import urllib.request

UA = {"user-agent": "verity-measure/1.0 (+https://github.com/meloliva14/x402-measure)",
      "content-type": "application/json"}
SOLANA = "https://api.mainnet-beta.solana.com"
TOKEN_PROGRAMS = {"TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA", "TokenzQdBNbLqP5VEhdkAS6EPFLC1PHnBqCXEpPxuEb"}
FROM_LISTING = {"payto_malformed", "asset_malformed", "payto_zero_address", "payto_is_the_token", "domain_fields_missing"}


def rpc(url, method, params):
    req = urllib.request.Request(url, data=json.dumps({"jsonrpc": "2.0", "id": 1, "method": method,
                                                      "params": params}).encode(), headers=UA)
    return json.load(urllib.request.urlopen(req, timeout=30))


def at_block(urls, method, params_without_block, block):
    """(response, block label) at the pinned block if served, else at latest."""
    for url in urls:
        for blk in (hex(block), "latest"):
            try:
                out = rpc(url, method, params_without_block + [blk])
            except Exception:  # noqa: BLE001
                continue
            err = str(out.get("error", "")).lower()
            if "error" in out and blk != "latest" and ("missing trie" in err or "not available" in err
                                                       or "header not found" in err or "pruned" in err
                                                       or "unknown block" in err):
                continue
            return out, ("pinned" if blk != "latest" else "latest")
    return None, None


def solana_owners(keys):
    """address -> (owning program or None when absent, slot), in batches of 100, backing off when the public endpoint rate-limits."""
    out = {}
    for i in range(0, len(keys), 100):
        batch = keys[i:i + 100]
        for attempt in range(6):
            try:
                got = rpc(SOLANA, "getMultipleAccounts", [batch, {"encoding": "base64",
                                                                  "dataSlice": {"offset": 0, "length": 0}}])
                slot, vals = got["result"]["context"]["slot"], got["result"]["value"]
                # a short reply, or an entry that is neither null nor an account, is not an answer
                if len(vals) != len(batch) or not all(v is None or v["owner"] for v in vals):
                    raise ValueError("incomplete getMultipleAccounts reply")
                for k, v in zip(batch, vals):
                    out[k] = (v and v["owner"], slot)
                break
            except Exception:  # noqa: BLE001
                time.sleep(3 * (attempt + 1))
        else:
            sys.exit("  Solana RPC kept refusing; try again later.")
    return out


def main(path):
    F = json.load(open(path, encoding="utf-8"))
    pins = F["pins"]["evm"]
    sol = solana_owners(sorted({g["evidence"]["associated_token_account"] for g in F["failing"]
                                if g["reason"] == "no_token_account"}
                               | {g["asset"] for g in F["failing"] if g["reason"] == "asset_not_a_mint"}))
    held = changed = 0
    for g in F["failing"]:
        reason, net, ev = g["reason"], g["network"], g["evidence"]
        cid = net.split(":")[1] if net.startswith("eip155:") else {"base": "8453"}.get(net)
        note = ""
        if reason == "signing_domain_mismatch":
            out, where = at_block(pins[cid]["rpcs"], "eth_call", [{"to": g["asset"], "data": "0x3644e515"}], ev["block"])
            ok = out is not None and out.get("result", "").lower() == ev["token_domain_separator"] \
                and ev["token_domain_separator"] != ev["listed_domain_separator"]
            note = f"DOMAIN_SEPARATOR read at {where} block"
        elif reason == "token_lacks_eip3009":
            data = "0xe94a0102" + "0" * 63 + "1" + "0" * 64
            out, where = at_block(pins[cid]["rpcs"], "eth_call", [{"to": g["asset"], "data": data}], ev["block"])
            ok = out is not None and "error" in out and ("revert" in str(out["error"]).lower()
                                                          or out["error"].get("code") == 3)
            note = f"authorizationState() reverted at {where} block" if ok else "did not revert"
        elif reason == "no_token_account":
            owner, slot = sol[ev["associated_token_account"]]
            ok = owner is None
            note = f"account still absent at slot {slot}" if ok else "account now exists"
        elif reason == "asset_not_a_mint":
            owner, slot = sol[g["asset"]]
            ok = owner not in TOKEN_PROGRAMS
            note = f"still not a token mint at slot {slot}" if ok else "asset is now owned by a token program"
        elif reason == "payto_blacklisted":
            data = "0xfe575a87" + g["payTo"][2:].lower().rjust(64, "0")
            out, where = at_block(pins[cid]["rpcs"], "eth_call", [{"to": g["asset"], "data": data}], ev["block"])
            ok = out is not None and out.get("result", "")[2:].lstrip("0") == "1"
            note = f"isBlacklisted(payTo) read at {where} block"
        elif reason in ("permit2_not_deployed", "asset_not_a_contract"):
            ok = True
            for addr in ev.get("no_code_at", [g["asset"]]):
                out, where = at_block(pins[cid]["rpcs"], "eth_getCode", [addr], ev["block"])
                ok &= out is not None and out.get("result") in ("0x", "0x0")
            note = "still no code" if ok else "could not confirm there is still no code"
        elif reason in FROM_LISTING:
            ok, note = True, "from the listing itself"
        else:
            ok, note = False, "this script does not know how to recheck this reason"
        held += ok
        changed += not ok
        print(("HOLDS   " if ok else "CHANGED ") + f"{g['host']} {net} {reason} ({g['options']} options): {note}")
    print(f"{held} of {held + changed} failing groups still hold")
    return 0 if not changed else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
