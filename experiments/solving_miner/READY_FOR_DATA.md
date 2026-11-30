# Inputs for real-data validation

The local research loop is implemented and fixture-tested. Production-data qualification has not run. Live trading, wallet actions, paid submissions and automatic GPU admission remain disabled.

The next stage needs an existing mounted tick lake at `/mnt/hdd/l2g_tick_lake`, or the correct operator-provided mounted location. The assistant will not mount, format or substitute root-disk storage. Completed `.jsonl.zst` segments must pass complete-frame and hash-chain verification; synthetic and unclassified records cannot promote an operator.

For live joined observations, configure these inputs locally:

- Existing SIP market-data entitlement and `APCA_API_KEY_ID` / `APCA_API_SECRET_KEY` environment variables. Keep credential values out of chat and receipts.
- Dated references containing `session_date`, `zec_prev_4pm`, `zcsh_prev_close`, `zcsh_nav_prev`, `zecx_prev_close`, and `zec_per_zcsh`. Missing values are rejected.
- An already-running read-only local Zebra RPC at `127.0.0.1:8232`, or verified replay observations with at least an hour of confirmed Sapling-pool history. Node synchronization is outside this iteration.
- Explicit Kalshi market identifiers and Polymarket outcome asset IDs for those raw book feeds. No outcome, exchange eligibility or execution capability is inferred from an identifier.

The scanner joins fresh spot/SIP quotes and confirmed pool observations. Mempool IDs and net pool changes do not establish exchange sell flow. Instrument availability, source semantics and current venue rules must be verified before any venue-specific commercial claim.

Once real observations are available, the bounded loop can predeclare development and fresh holdout splits, verify every accepted witness and preserve failed gates. The current cold GPU path stays off after its measured budget failures. QEMU and a locked APEX guest image remain separate unavailable prerequisites for official sandbox evaluation.
