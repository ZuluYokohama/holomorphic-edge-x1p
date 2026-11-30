# hx1p guarded solving research

This is an isolated integration of the user-supplied Kaby Lake archive. It does not replace the production solver, Wi-Fi application or older campaigns. No live order, wallet or transaction transport exists. Monetary outputs in the imported demonstrations are assumptions, not realized profit. Large-instance optimum statuses are solver reports; only the small-instance enumeration suite independently establishes optimality.

## Environment

The dedicated Python 3.12 environment is `/home/jt0/.cache/holomorphic-edge/solving-miner-venv`. Its packages are pinned in `requirements.lock`. Run commands from this directory:

```sh
make check
make native-check
/home/jt0/.cache/holomorphic-edge/solving-miner-venv/bin/python tools/qualify.py
/home/jt0/.cache/holomorphic-edge/solving-miner-venv/bin/python tools/serve_studio.py
```

The viewer is at `http://127.0.0.1:8768`. It serves only explicitly allowed receipt files, with no external assets. It does not expose private state, keys or source files.

`portable` is the default build: baseline translation units use `-march=x86-64`; the AVX2/FMA residual kernel has a target attribute and CPU-feature dispatch. `native` uses `-march=skylake -mno-avx512f -mtune=skylake`. Both use `-O3 -std=c11 -Wall -Wextra -Werror -ffp-contract=off -fno-lto`. An instruction audit checks that portable VEX instructions stay inside the isolated kernel. Tests force scalar and AVX2/FMA paths at dimensions 1 through 9.

## Collector

The production output defaults to `/mnt/hdd/l2g_tick_lake`. `/mnt/hdd` must already be mounted and the destination must exist. The collector never mounts, formats or substitutes root-disk storage. The current host has no such mount.

```sh
python -m feeds.l2g_collector --seconds 60 --coinbase
python -m feeds.l2g_collector --seconds 60 --coinbase --alpaca --zebra \
  --zebra-cookie /path/to/zebra/.cookie --references /path/to/dated-reference.json
```

Use the dedicated environment's Python. Coinbase uses the public `level2_batch` stream. Alpaca uses SIP quotes and requires existing `APCA_API_KEY_ID` / `APCA_API_SECRET_KEY` credentials and SIP entitlement; IEX is not silently relabeled NBBO. Kalshi public order-book polling uses explicit `--kalshi-market` identifiers. Polymarket uses explicit `--polymarket-asset` outcome IDs and its public market WebSocket. These options do not discover a market, approve eligibility or submit any order.

The C11 SPSC ring uses caller-owned mmap storage, 32 one-MiB slots and lock-free atomics. Saturation causes a continuity failure and WebSocket reconnect. Events include source, connection generation, receive clocks and dropped count. Sequential `.jsonl.zst` segments use a four-MiB application buffer and hash chaining. Incomplete `.partial` files are never admitted as complete replays. Python objects and process memory are outside the solver's separate 64-MiB arena limit.

Joined scanner observations require fresh spot and SIP quotes, dated close/NAV/share references, a current confirmed pool observation and at least one hour of genuine pool history. The reference JSON requires `session_date`, `zec_prev_4pm`, `zcsh_prev_close`, `zcsh_nav_prev`, `zecx_prev_close` and `zec_per_zcsh`. Confirmed net Sapling pool changes are labeled explicitly; neither they nor mempool transaction IDs establish exchange sell flow. No fallback prices are invented.

## Verification and evolution

The solver adapter distinguishes archive statuses (10 optimum, 30 feasible) from workspace statuses (10 feasible, 30 optimum). Accepted assignments are checked by a separate witness process. The oracle suite forces `HX1P_AST_R4_FULL` on small instances, tests single-feature and leave-one-out configurations, and compares against independent enumeration, including 128-bit objective totals.

Fuel counters cover propagations and conflicts, including root probing. Wall limits remain independent. PCG construction and solution are charged inside measured trial time. A fuel-limited comparison is not an 8-ms latency claim. The imported scanner's unused PCG calculation was removed. Its 16-state result is checked against direct enumeration and remains a minimum over modeled scenarios, not a market loss guarantee.

`tools/qualify.py` records predeclared synthetic development/holdout ablations. A/A timing differences cannot promote an unchanged configuration. A candidate must preserve objective quality, verified witnesses and optimum counts, and improve time on both stages. Receipts persist per completed run; source/protocol identity changes archive previous campaigns. No candidate is promoted solely because a three-pair aggregate happens to be faster.

`tools/evolve.py` verifies each complete zstd frame and hash chain before admitting any observations. It compares the existing CDCL scenario operator against a specialized direct 16-state operator using persistent scanner processes, with independent integer-minimum and one-hot witness checks. Three chronological development groups precede three disjoint holdout groups; repeated pairs alternate order. Cold requests, startup, steady-state p95 and total charged runtime are recorded separately. Promotion requires all six groups to preserve every decision/payoff, remain within 8 ms per candidate request, reduce p95 IPC-inclusive time by at least 10%, and not regress C evaluation or total charged time. Completed arm receipts resume without rerunning; a changed campaign cannot reuse consumed holdout data. A failed development group leaves holdout unopened.

The default remains CDCL until a source/binary-bound private policy passes current `make check`, independent oracle qualification and genuine live-observation replay gates. `--fixture` is explicit diagnostic mode and can never promote. No venue execution, income or general-purpose solver gain follows from optimizing this fixed-size modeled scenario reduction. The 02:00 America/Chicago automation runs this bounded screening path and skips when the mounted tick lake is absent. It does not invent venue problems from raw ticks.

The shared budget is 7,200 seconds per America/Chicago calendar day. Atomic reservations, a singleton lock and `CLOCK_MONOTONIC_RAW` elapsed accounting prevent completed reservations from disappearing after a crash. Cleanup is included; actual overruns are recorded rather than hidden. `.private/` is never published.

## Shadow-paper audit

`ledger/shadow_paper_audit.py` queues simulated orders to their latency-adjusted arrival time and uses the book then available. Unobserved latency windows, reused quote liquidity, duplicate intents, stale/future prices, insufficient cash and missing borrow rates are rejected. Hypothetical cash, positions, declared cost bases, fees and modeled borrow accrual remain distinct from actual income. Default risk checks bind an independently reduced 16-state table to the execution quote ID; those scenarios do not establish an external market guarantee. Initial holdings with unknown basis cannot create reported realized profit. The regular-session calendar includes November 26 and December 25 closures, and November 27 / December 24 13:00 Eastern closes. Unknown calendar years fail closed. This intentionally does not claim an extended-hours/overnight execution model.

`LIVE_TRADING_ENABLED` is permanently false in this release. Setting its environment variable to true raises an error; it cannot enable an absent order transport.

## Unavailable components

The optional `cuda/hx1p_incumbent_host.cu` sketches an sm_61 offer path with 2,048 chains, a 128-MiB allocation ceiling, a 1.5-ms admission window, 256-variable limit, wide-cost rejection and exact CPU witness checks. It is **uncompiled and unvalidated**, is not linked into admitted binaries, and is disabled. `nvcc` is absent. No GPU speedup is claimed.

The offline APEX guest launcher requests four vCPUs, 6 GiB RAM, no NIC and virtio-serial over a private Unix socket. QEMU and a provisioned locked image are absent; no guest or official APEX evaluation has run. No driver, PRIME, network, kernel or disk configuration was changed. Node sync, full market execution, CoW/NEAR submission and TIG reward integration are outside this release's validated behavior.

## Evidence sources

- [Coinbase Exchange channels](https://docs.cdp.coinbase.com/exchange/websocket-feed/channels)
- [Alpaca real-time data](https://docs.alpaca.markets/us/docs/real-time-stock-pricing-data)
- [Kalshi WebSockets and authentication](https://docs.kalshi.com/getting_started/quick_start_websockets)
- [Polymarket real-time data](https://docs.polymarket.com/market-data/realtime-data)
- [Zebra RPC semantics](https://zebra.zfnd.org/next/user/rpc.html)
- [NYSE calendar](https://www.nyse.com/trade/hours-calendars)

The original archive has no independently established license. Keep its solver internals and derived patches local. The private GitHub delivery contains integration tooling, receipts and hashes, not those source files or raw market traces.

The GitHub snapshot is therefore not a standalone solver distribution: the locally modified archive core and headers identified by `results/source_manifest.json` are required for the build. The original ZIP alone does not contain the new fuel/dispatch interfaces. `REPORT.md` records the current finite qualification results and rejected candidates.
