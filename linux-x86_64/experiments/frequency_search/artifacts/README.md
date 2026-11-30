# Historical cycle evidence

The deterministic [historical-v1-evidence.tar.gz](historical-v1-evidence.tar.gz) archive contains both complete historical runs, the original request grids, all timing and verification records, manifests and the matching measured source archives. Its SHA-256 is `53a59131cd78cef08122944e7136cd5127226f534eff2f9c3dbceb5ca33c6759`.

The frozen implementation was published at Git commit `6d37e225ab69e13ffbfa6c0568f52fafda10e690` before any confirmation solver ran. Both confirmation gates failed. These artifacts preserve that result through subsequent source revisions.

From the Linux source root, reconstruct a separate replay tree:

```sh
evidence_root=$(mktemp -d)
tar -xzf experiments/frequency_search/artifacts/historical-v1-evidence.tar.gz -C "$evidence_root"
tar -xzf "$evidence_root/experiments/frequency_search/runs/historical-confirmation-v1/sources.tar.gz" -C "$evidence_root"
cd "$evidence_root"
python3 -S -B -m experiments.frequency_repack_historical.benchmark fetch
python3 -S -B -m experiments.frequency_search.study replay \
  --out experiments/frequency_search/runs/historical-confirmation-v1 \
  --expected-sha256 7ca85888a1a47bdc64043794d2932051da52f07b144c9baeaed5b59fa29c3d0c
python3 -S -B -m experiments.frequency_search.study replay \
  --out experiments/frequency_search/runs/historical-development-v1 \
  --expected-sha256 c70dfa10c015a8d8d7f8e6ca088833e9a7e23d4fb204d17d14c5608e636e9a15
```

Fetch verifies or retrieves the four historical source files. Cached inputs and replay use Python's standard library. Recorded latencies remain observations from the original host. A fresh timed replication needs the pinned native solver runtime.
