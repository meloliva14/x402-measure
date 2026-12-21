"""Comparator v2, shared by dialect_agreement_v2.py and partial_vs_wire_v2.py. Offline, no network.

Three changes from v1, as promised on #2953 (issuecomment-7859023559):

1. Addresses. v1 lowercased payTo and asset before comparing. That is only safe for EVM hex, where
   mixed case is a checksum over the same 20 bytes. Base58 (Solana) is case-sensitive: two strings
   that differ only in case decode to two different 32-byte keys. v2 folds a value only when it is
   a well-formed 0x address (the same test settlement.py's HEX20 applies) and compares everything
   else exactly as served. Network ids get the same rule: v1 names ("base") still map to CAIP-2,
   and every other id is compared as served, because a Solana CAIP-2 reference is base58 too.

2. Partial comparisons. v1 called a host agree if the fields it could compare matched, even when
   that was one field. agents.freederia.com was compared on amount alone and counted with the 108
   hosts that agreed on all four. v2 says agree only when every field in scope was compared, and
   files the rest as agree-partial with the fields it could not check.

3. Evidence. v1 kept field names only. v2 keeps the terms each side stated, as read, so any
   verdict can be rechecked from the JSON without probing the host again.
"""
import re

from dialect_agreement import _NETWORK_ALIASES

VERSION = 2

_EVM = re.compile(r"^0x[0-9a-fA-F]{40}$")

# The keys a v1 or v2 offer may state terms under. Kept raw in the output, nothing else is.
TERM_KEYS = ("scheme", "network", "chain", "amount", "maxAmountRequired", "asset", "assetAddress",
             "token", "payTo", "payto", "recipient")


def canon_address(v):
    """Fold case only for a well-formed EVM address. Everything else is compared exactly."""
    if v is None:
        return None
    s = str(v).strip()
    if not s:
        return None
    return s.lower() if _EVM.match(s) else s


def canon_network(v):
    """A v1 network name maps to its CAIP-2 id. Anything else is compared as served.

    v1 lowercased every network. A CAIP-2 reference is case-sensitive, and Solana's is the start
    of a base58 genesis hash, so solana:5eykt4Us... and solana:5EYKT4US... are different strings
    that v1 would have called one chain. Only the alias lookup ignores case, because the v1 names
    it maps ("base", "Base") are names, not identifiers.
    """
    if v is None:
        return None
    s = str(v).strip()
    if not s:
        return None
    return _NETWORK_ALIASES.get(s.lower(), s)


def terms(offer):
    """The raw terms an offer stated, for the record. None if there was no offer."""
    if not isinstance(offer, dict):
        return None
    return {k: offer[k] for k in TERM_KEYS if k in offer}


def compare(a, b, fields, labels):
    """Compare two canonicalised offers on `fields`.

    Returns (verdict, compared, not_compared, diffs), verdict one of
      agree          every field in scope was present on both sides and equal
      agree-partial  every field compared was equal, but at least one could not be compared
      disagree       at least one compared field differs
      unknown        no field could be compared
    """
    la, lb = labels
    compared = [f for f in fields if a.get(f) is not None and b.get(f) is not None]
    not_compared = [f for f in fields if f not in compared]
    diffs = [{"field": f, la: a[f], lb: b[f]} for f in compared if a[f] != b[f]]
    if not compared:
        verdict = "unknown"
    elif diffs:
        verdict = "disagree"
    elif not_compared:
        verdict = "agree-partial"
    else:
        verdict = "agree"
    return verdict, compared, not_compared, diffs
