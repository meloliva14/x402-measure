# Can x402 payments land?

A settlement census of every payment option the CDP Bazaar listed on 2026-12-28.

Every x402 census asks whether a seller answers with a valid payment challenge. This asks the next question: could a payment built from that challenge reach the seller? A challenge can be perfectly formed and still be unpayable, and the buyer's client can't tell. The chain can. Every check here reads public chain data only. Nothing was signed and nothing was paid.

## Findings

1. **2,664 of the 129,835 payment options checked can't receive a payment (2.1%).** They are listed by 105 of 3,706 hosts (2.8%). The Bazaar listed 147,298 options on 60,120 resources; 129,835 (88.1%) were on a network and scheme this census checks.

2. **Most broken options sit next to a working one, so whether a buyer can pay depends on its client.** 2,592 resources list a broken option beside one that works, and 2 of the 2,594 resources with a broken option list it first. A buyer that can only pay on that network, or whose client takes the first option it supports, fails; another buyer pays the same resource without trouble. 2 resources have no checked option that works at all.

3. **Why they can't receive:**

- **2,510 options on 94 hosts:** the seller's Solana wallet has no account for that token, and the payment will not create one.
- **96 options on 4 hosts:** the signing name or version differs from the token's own, so every signature fails.
- **48 options on 4 hosts:** the token has no transferWithAuthorization, the transfer method the option asks for.
- **6 options on 1 host:** the signing name or version is missing, so the official client refuses to sign.
- **2 options on 2 hosts:** the payTo is the zero address.
- **1 option on 1 host:** there is no contract at the asset address on that chain.
- **1 option on 1 host:** Permit2 or the x402 Permit2 proxy is not deployed on that chain.

4. **The largest cases:**

- api.grid904.com on solana:5eykt4UsFv8P8NJdTREpY1vzqKqZKvdp: 1,329 options, the seller's Solana wallet has no account for that token, and the payment will not create one. The account the payment would go to, HPinz9zFynQeBggoUTg2KPXDoo1qHnTZgcaRxE8sC8EJ, does not exist.
- coinsbridge.online on solana:5eykt4UsFv8P8NJdTREpY1vzqKqZKvdp: 354 options, the seller's Solana wallet has no account for that token, and the payment will not create one. The account the payment would go to, 6md8UhEyDfAbaKqNTVEuPH2qrFuXtxjHPnJN3kDBqZq, does not exist.
- x402.quantumatlas.xyz on solana:5eykt4UsFv8P8NJdTREpY1vzqKqZKvdp: 154 options, the seller's Solana wallet has no account for that token, and the payment will not create one. The account the payment would go to, HWhzxUqFARpSmX66ArcvMteUHExbEFQ2cYipzFx4EYyt, does not exist.
- rengi.dev on solana:5eykt4UsFv8P8NJdTREpY1vzqKqZKvdp: 92 options, the seller's Solana wallet has no account for that token, and the payment will not create one. The account the payment would go to, 9CtEpXNo9FCUYYaLMns6bb2w3opVcTozZ4or1ic4tTNz, does not exist.
- api.gadgethumans.com on solana:5eykt4UsFv8P8NJdTREpY1vzqKqZKvdp: 75 options, the seller's Solana wallet has no account for that token, and the payment will not create one. The account the payment would go to, HuWehkuWj8vyxmpwGdcNCbobJ8LjxyXWH2mFNoxjVyNs, does not exist.
- risk-api-production-af85.up.railway.app on solana:5eykt4UsFv8P8NJdTREpY1vzqKqZKvdp: 49 options, the seller's Solana wallet has no account for that token, and the payment will not create one. The account the payment would go to, H7diCnYGL9qYw4DTPa4PaNkXC1PT2iMhbF2GSLBktF4p, does not exist.
- api.carbon-cashmere.de on eip155:480: 43 options, the signing name or version differs from the token's own, so every signature fails. The listing says to sign for "USD Coin"; the token signs as "USDC".
- x402.asterpay.io on eip155:1187947933: 34 options, the signing name or version differs from the token's own, so every signature fails. The listing says to sign for "USDC"; the token signs as "Bridged USDC (SKALE Bridge)".

## How to check one yourself

- All of them at once: `python recheck_settlement.py settlement/settlement_2026-12-28.json` reads the chain again for every failing verdict, independently of the script that made it.
- A signing mismatch: call DOMAIN_SEPARATOR() on the token at the pinned block and compare it with the signing domain built from the listing's extra.name, extra.version, the chain id and the token address.
- A missing Solana account: derive the associated token account from the payTo and the mint, and call getAccountInfo on it. Null means the account does not exist.

settlement_2026-12-28.json beside this file has every failing option with its evidence, the block or slot it was read at, and the RPC that answered.

## What this does not show

- It reads the Bazaar's listing, not each seller's live payment challenge. A seller can serve different terms live.
- A receivable option passed every check here. That is not proof a payment would settle: a facilitator can still refuse it for reasons the chain does not show.
- 17,463 options were not checked: other schemes and transfer methods, networks without a public RPC, and XRPL, Stellar, Algorand and other networks. The JSON counts each reason.

## Reproduce

```
python settlement.py --out-dir settlement
```

The listing changes daily, so a rerun reads a newer one; every failing verdict above can be rechecked against the chain at the block or slot recorded beside it.
