# Choco distance-constraint control

This endpoint runs Choco's native `distance(x, y, "="|">", t)` constraints on enumerated integer variables. Choco's own XCSP3 reader translates these predicates the same way. Each request constructs a fresh model and uses the default single-solver search. Candidate and control plans use the original frequency labels. The API accepts the frozen feasibility workload's neutral retune cap. [Choco XCSP3 implementation](https://github.com/chocoteam/choco-solver/blob/v6.0.2/parsers/src/main/java/org/chocosolver/parser/xcsp/XCSPParser.java#L617-L635)

## Release pins

| Component | Version and source | SHA-256 |
| --- | --- | --- |
| Choco standalone JAR | [6.0.2 light JAR](https://github.com/chocoteam/choco-solver/releases/tag/v6.0.2) | `ed53cc1ca430ee4fe47560dc84783fb60b3cf4d05d9c075db8ad87cc21f8f6d8` |
| Eclipse Temurin Linux x64 HotSpot JDK archive | [17.0.21.1+2](https://github.com/adoptium/temurin17-binaries/releases/tag/jdk-17.0.21.1%2B2) | `0b0ac5eab6db6abaec68c9913bcddb31321e5da411c45073d520d9c125e6f7b4` |

`prepare()` downloads the two archives to `$XDG_CACHE_HOME/nw-engine-pro/frequency-choco` (default `~/.cache/nw-engine-pro/frequency-choco`), verifies both digests, extracts the JDK, and builds the Java endpoint with its own `javac`. Atomic placement and a file lock protect concurrent setup. Nothing installs into system Java or the repository. Choco's project licence is BSD-3-Clause. The downloaded JDK and bundled third-party components retain their distributed legal notices. The upstream binaries are fetched from the releases linked above. [Choco licence](https://github.com/chocoteam/choco-solver/blob/v6.0.2/LICENSE) · [OpenJDK licence](https://openjdk.org/legal/gplv2+ce.html)

`prepare()` returns the source, class, JDK and JAR hashes, Java runtime/compiler versions, compiler flags, runtime flags, and the util-linux `setpriv` version used for process cleanup. The Linux x86-64 host needs Python 3.12+ and `setpriv --pdeathsig`.

## Measured boundary

The Python recorder starts one persistent JVM per control worker. Startup includes the binary handshake. `warmup()` runs the same fixed two-variable, one-rule request as the other arms and verifies its assignment. `start()` and `warmup()` return their durations for separate recording. The Java process uses one active processor, the serial garbage collector and a 32–384 MiB Java heap range. The heap bound excludes native VM overhead. JVM compilation state survives across requests; solver variables, constraints, assignments and decision state belong to each new model.

For a measured request, `solve(case, deadline_ns, publish)` encodes the compact domains and ordered distance rules in a big-endian binary frame. The timed interval includes encoding, both pipe transfers, Java model construction, search, and decoding. The caller continues timing through its independent XML evaluation. Java receives no instance names, source paths, corpus labels, published plans or reusable case-specific indexes. The compatibility prior and cap are redundant for a neutral-cap decision case; the Python wrapper validates the neutral cap and sends only the mathematical CSP.

Both sides use monotonic deadlines. Python enforces the caller's absolute deadline with nonblocking writes and reads. Java receives the remaining relative duration and installs a Choco stop criterion. When an incomplete response reaches the deadline, Python kills and reaps the JVM. A fresh process with its own startup and identical warmup must be recorded before the next request. Linux sends `SIGKILL` to the JVM if the enclosing recorder worker dies, even when the JVM itself is stopped. `close()` reaps normal endpoint shutdown.

```python
from experiments.frequency_choco import engine

build = engine.prepare()
startup = engine.start()
try:
    warmup = engine.warmup()
    # The recorder supplies the request, absolute deadline and verified-plan receiver.
    status = engine.solve(case, deadline_ns, publish)
finally:
    engine.close()
```

```bash
python3 -B -m unittest experiments.frequency_choco.test_engine
```

The tests exercise the actual JVM on discrete assignments around strict and equality boundaries, self constraints and empty domains. A stopped JVM is killed on request expiry. A separate stopped JVM is killed when its Python parent is terminated. On the untouched CELAR development fixture `Rlfap-scen-01`, the endpoint returned a 916-variable assignment inside the two-second worker deadline and both independent checkers accepted it. This smoke check gives no comparative timing or evidence about other cases.
