# x402-measure

Measure the x402 network from public data. No wallet, no API key, no payment ever sent.

Everything about x402 adoption is currently asserted. These scripts measure it — the
registry, what endpoints actually serve, and what the seller wallets actually received
on-chain. Python standard library only, nothing to install.

---

## Reports

- [State of x402 deployments, 2026-11](state_of_x402_2026-11.md): the monthly report, built only from the
  signed snapshots. It rebuilds byte for byte with `python monthly_report.py --end 2026-11-16`.
- [Where x402 measurements agree, and where they don't](agreement_2026-11.md): figures from ten x402
  measurement publishers, this one included, lined up by what each one actually counts.
- [measurement_card.json](measurement_card.json): this census's own definitions (unit, population,
  probe, verdicts, and where the payment terms are read), checked against the code by
  `test_measurement_card.py`.
- [How long do x402 sellers last?](survival_2026-11-17.md): a survival study of the 1,348 hosts selling
  on 2026-08-19, followed for 91 signed days, by host and by operator. It rebuilds with
  `python survival.py --end 2026-11-17`, and `test_survival.py` recomputes its headline figures.
- [Can x402 payments land?](settlement/settlement_2026-11-17.md): a daily settlement census of every
  payment option the CDP Bazaar lists, asking the chain whether a payment built from it could reach the
  seller. Public chain data only: no key, no signature, no payment. `recheck_settlement.py` rereads the
  chain for every failing verdict (on Solana, the account as it is now, because public RPCs don't serve
  past state), and `.github/workflows/settlement.yml` adds a file to
  [settlement/](settlement/) each day.

A new monthly report is built on the 17th from the window ending on the 16th, held 48 hours for
review, and published on the 19th (`monthly_publish.py`, run by `.github/workflows/monthly.yml`).

## What this has found

Every figure below is dated and recomputable from files committed in this repo. None of it
requires trusting me.

**The network is in better shape than the discourse suggests.** 91.3% of payment-gated hosts
serve a challenge a stock v2 client can actually sign. That is 1,211 of 1,326, on 2026-08-25. It
read 91.6% (1,193 of 1,302) on 2026-08-16, and both reproduce from the snapshots in this repo.

**Nobody signs their discovery manifest.** 972 of the 1,521 hosts publish one. **Zero** serve a
cryptographically signed one. That is checked daily now, so the number is dated rather than
anecdotal, and it will mean something when it moves. The one working implementation I know of is
a reference host outside this target list, so it is deliberately not counted in that denominator.

**Counting sellers per host overstates badly.** 811 gated hosts answered with a payout address,
resolving to 379 distinct addresses. 69 of those addresses are advertised by more than one host,
and the largest is advertised by **144**. A per-host seller count is wrong by 144x in that case
alone. The reverse inference is worse: a shared payout address does not establish a shared
operator, so counting distinct addresses is neither a ceiling nor a floor on distinct parties.

**20 advertised payout addresses have never been paid at all.** Of the 379, 359 have received
USDC on the settlement chain and 20 have received nothing, ever.

**The median seller earns almost nothing.** Over the 30 days to 2026-08-17, with full block
coverage and no sampling (1,296,001 of 1,296,001 blocks), the median advertised payout address
received **$0.57**. 93.4% received under $100, and 56 of 378 received nothing in the window at
all. The gross total was $627,494.90, but 65% of that landed in a single address averaging
$114.73 per payment across 3,316 distinct payers, which is retail-sized rather than agent-sized
and is near-certainly ordinary commerce sharing the same wallet. That is why the medians lead
here and the total does not.

**One host advertises the null address as its payout destination.** `0x0000…0000` appears as a
live `payTo`. Anyone paying it burns the money and the operator never sees it. It also has to be
excluded from any revenue measurement by hand: USDC burns run to billions, so a scan that treats
it as a seller wallet reports the burn pile as network revenue and buries every real number
underneath it.

**The instrument had a one-directional bias, and that is a finding about instruments and not
just about this one.** A fetch that fails can only move a host toward `UNREACHABLE`, never toward
`OK`, so transport failure invents state transitions. A host reading `OK, UNREACHABLE, OK` gave the
same answer both times, but a day-over-day diff mints two transitions from it and drops them in two
different windows. That put two wrong numbers into figures already published on a spec thread.
Counted by script rather than by hand, as of 2026-12-28: **230 one-day flaps across 102 hosts in
143 days, 460 recorded transitions with the same answer on both sides**. Another 52 gaps lasted two
days or more and also came back with the same answer. This section used to say a failed fetch never
hides a change. That was wrong: 20 gaps came back with a different answer, 10 of them one operator
on one day, and leaving out every transition that touches `UNREACHABLE` drops those too. The
committed `flap_census.json` is
regenerated by the daily job, so the artifact and the series never drift apart; run
`python flap_census.py` to recount it from the snapshots yourself. The sweep now retries a
transport failure once, never an answer and never a policy refusal, and retried rows say so.

**67 live hosts absent from the discovery index** (klymax402.com 50, x402.press 11, gedx402.com 6,
each answering a payable 402) is derived by diffing an archived copy of the index's own per-host
listing against the pinned cohort. The listing, with full provenance and a hash of its source,
lives in `thirdparty/`, so the diff no longer depends on an editable comment elsewhere. Run
`python verify_67.py` to reproduce every row, including the limit that runs the other way: 23
hosts the index lists that the frozen cohort cannot see. `python verify_rates.py` does the same for
the host-level and operator-level change rates (0.53% over 6,084 host-days, 0.87% over 2,652
operator-days), including the denominator collapse that makes the operator rate the higher of the two.

**The measurement is itself checkable.** Twenty-three consecutive days as of 2026-08-30, no gaps. Each
day's observation is Ed25519-signed and append-only, and verifies against a published key with a
short, dependency-free verifier:

```bash
python verify_snapshot.py --all
```

A second operator independently runs the same method against the same pinned host list from a
different network, so the two columns can be diffed daily. A verdict from one vantage is partly a
fact about the vantage.

---

## Why this exists

A seller instrumenting their own funnel sees discovery hits, then price quotes, then
settlements. When the last number is zero, the natural conclusion is "nobody wanted it."

That conclusion can be wrong in a way nothing in the funnel reveals. If the 402 challenge
you serve can't be read or signed by a standard client, the buyer never gets far enough to
decline — and a buyer who couldn't pay looks exactly like a buyer who didn't want to. No
error is raised on either side.

`preflight.py` checks that specific failure. The sweep scripts put it in context.

---

## Quickstart

```bash
git clone https://github.com/meloliva14/x402-measure
cd x402-measure

# Is my endpoint payable by a standard v2 client?
python preflight.py https://api.example.com/paid-route

# Check an entire service from its OpenAPI doc
python preflight.py --openapi https://api.example.com/openapi.json

# Measure the whole network
python harvest_bazaar.py     # pull the CDP Bazaar          -> bazaar_all.json, paytos.json
python live_402_sweep.py     # one live request per host    -> sweep_results.json
python manifest_probe.py     # who also self-publishes?     -> manifest_probe.json
python demand_sweep.py 7     # on-chain revenue, 7 days     -> demand_results.json

# One wallet, on its own
python rpc.py 0xYourPayToAddress 30

# The daily signed archive
python snapshot.py           # record + sign today        -> snapshots/<date>/
python verify_snapshot.py --all   # verify every day and the continuity of the series
python snapshot.py --replay <date>   # offline: re-derive a day's verdicts from its kept responses
python digests.py            # publish per-file and per-day digests for external anchoring
python signed_manifest.py    # does a host's signed manifest verify, and over which bytes?
```

`preflight.py` exits non-zero if any endpoint is unpayable, so it drops into CI.

---

## What each script does

| script | what it answers |
|---|---|
| `preflight.py` | Given the 402 you serve, could a stock `@x402/evm` 2.x buyer construct a payment? |
| `harvest_bazaar.py` | What does the CDP Bazaar claim exists? |
| `live_402_sweep.py` | What do those hosts actually serve right now? |
| `manifest_probe.py` | Do registry-listed sellers also publish their own `/.well-known/x402`? |
| `demand_sweep.py` | Which advertised payTo wallets actually received USDC, from how many payers? |
| `rpc.py` | Shared JSON-RPC + USDC log helpers. Also runnable for a single address. |
| `snapshot.py` | Records and signs one day of the census. Append-only; refuses to overwrite a date. |
| `verify_snapshot.py` | Verifies any day without trusting whoever produced it, and checks the series for gaps. |
| `digests.py` | Publishes per-file and per-day digests so a third party can anchor them externally. |
| `signed_manifest.py` | Does a host's signed manifest verify, and over the canonical bytes or the served ones? |

---

## The check `preflight.py` performs

It is grounded in the reference client rather than in spec prose. From `@x402/evm` 2.x:

```js
if (!requirements.extra?.name || !requirements.extra?.version) {
  throw new Error(
    `EIP-712 domain parameters (name, version) are required in payment
     requirements for asset ${requirements.asset}`)
}
```

`signERC3009` builds the EIP-712 domain from `extra.name` / `extra.version`. Absent those,
the buyer throws **before signing**, however well-formed the rest of the challenge is.

It also separates two things that are easy to confuse:

- **v1 vs v2.** v1 puts the challenge in the response body; v2 moved it to the base64
  `PAYMENT-REQUIRED` header. These do not degrade into each other — a v2 client reads the
  header, finds nothing, and never sees your price at all.
- **v1 network naming.** v1 used names (`"base"`); v2 uses CAIP-2 (`"eip155:8453"`). A
  seller on `"base"` is on an EVM chain, not a non-EVM one. An early build of this script
  classified `"base"` as Solana purely because it didn't start with `eip155` — it failed
  open into a confidently wrong label. `V1_EVM_NAMES` is explicit for that reason.

`rpc.token_name()` is included for a related trap: `extra.name` must match what the token
contract's `name()` actually returns, and that legitimately differs per chain — Base
mainnet USDC is `"USD Coin"`, Base Sepolia USDC is `"USDC"`. Copying a mainnet domain to
testnet produces signatures that fail verification with no useful error.

---

## Method, and what it does not cover

- **One to three requests per host, once a day.** A GET, then a POST if the GET produced no
  challenge, then one retry after a transport failure. These scripts are not a crawler. This
  bullet said one request until 2026-09-13; that was wrong, and it mattered the day the census
  was laid beside an intraday instrument. The sweep is also one window of about three minutes
  per day, at whatever time the scheduler delivers the 04:17 UTC job (so far from 02:52 to
  15:16 UTC; most days either 04:24 to 05:47 or 08:22 to 10:53), so a daily verdict is a
  fixed-time sample, not a uniform draw over the day. Each day's manifest records
  sweep_started_utc and sweep_ended_utc, and from schema /3 every row records which verb
  answered, how many requests it took, and when.
- **The responses behind an unreadable 402 are kept.** From schema /4, each day carries
  `evidence.json.gz`: the headers (without cookies) and the body of every 402 that did not read
  `OK`, so a verdict can be re-derived instead of trusted. Its sha256 is inside the signed
  observation. `OK` rows keep no bytes. Every 402 row also says whether `accepts[0]` carries a
  usable `maxTimeoutSeconds`; that is a separate column and changes no verdict.
- **An HTTP 429 is recorded `RATE_LIMITED`, never "not payment-gated."** A rate-limit response
  is a fact about the conversation, not about whether the endpoint sells anything, and from
  2026-09-13 a 429 on the GET also stops the POST fallback rather than asking a complaining
  host twice. Before that date it was filed `NO_402`: 39 host-days on two hosts, and both
  served a readable 402 on the days their 429 lifted, so the label was contradicted by this
  census itself. Signed snapshots are never rewritten, so those rows still read `NO_402` and
  carry the status in the note; `rate_limited_history.py` lists every one of them and derived
  scripts read the status rather than the label.
- **Nothing is signed, and no payment is ever sent.** Every check runs against the free
  402 an endpoint already returns.
- **A timeout is recorded `UNREACHABLE`, never "broken."** One retry is attempted first. That
  retry exists because the error is one-directional: a failed fetch can only push a verdict toward
  `UNREACHABLE`, so without it the series overstates churn in exactly one direction. `flap_census.py`
  measures what is left, and the count it reports is a lower bound.
- **`demand_sweep.py` splits any block range the RPC refuses rather than skipping it.** A
  silently dropped range would understate payments and overstate "never paid" — the exact
  direction this must not err in.

Limitations worth stating plainly:

- **One payTo per seller is assumed.** Anyone rotating wallets is undercounted.
- **These wallets can receive non-x402 USDC too.** A wallet whose average payment is
  retail-sized is almost certainly carrying ordinary business alongside agent traffic, so
  treat dollar totals as softer than payment counts. `demand_sweep.py` prints the largest
  wallet's average payment size so you can judge this yourself.
- **The Bazaar is one registry, not the whole network.** Sellers who publish only their
  own `/.well-known/x402` manifest are not in it. In practice the two populations overlap
  far less than you'd expect, so a measurement of one says little about the other. Point
  `preflight.py` and `rpc.py` at any endpoint or wallet directly to cover the rest.

No result here should be read as "the state of x402." It is the state of a named,
reproducible sample, which is a different and more defensible claim.

---

## Findings

The latest run is written up in [FINDINGS.md](FINDINGS.md) — aggregate only, and stamped with
the date it was taken.

Treat every figure as a **timestamped snapshot rather than a constant**. The registry is live,
and two correct sweeps taken a day apart return slightly different slices of it — that's a
property of paging a moving collection, not an error. `harvest_bazaar.py` writes
`harvest_meta.json` recording when a run was taken, what the registry reported as its total,
how much was actually collected, and whether the sweep was complete. Quote that alongside any
number you publish. The [Method and its limits](FINDINGS.md#method-and-its-limits) section
documents both sampling hazards in detail.

Per-wallet revenue is deliberately **not** published. Every figure is derivable from public
chain data in a few minutes with these scripts, which is the point of open-sourcing them;
shipping a ready-made map of which seller earns what is a different act, and not one worth
doing to people who are building in the open.

---

## License

MIT. Built while doing interop work in the
[x402 Foundation](https://github.com/x402-foundation/x402) Domain Discovery and Identity
working groups.

Bug reports and results that contradict mine are both welcome — the second kind more so.
