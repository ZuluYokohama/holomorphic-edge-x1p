# Liquid Measurement v1.5.0 Oversight Staging (`JoVin` + `mission-lab`)

Non-invasive oversight harness staging `ZuluYokohama` AST, control-graph, and execution-graph verification tools alongside the unpacked `HaDukeNN_LLM-v1.5.0-liquid-measurement-scene` build without disturbing `$LIQUID_OVERSIGHT_WORKSPACE/HaDukeNN_LLM` or altering `src/sheaf_verify/` stdlib purity.

## Staged Repositories & Commits

| Component | Path | Git Commit / Source |
| :--- | :--- | :--- |
| Target Build (`v1.5.0`) | `$LIQUID_OVERSIGHT_WORKSPACE/HaDukeNN_LLM-v1.5.0-liquid-measurement-scene` | Unpacked from uploaded scene archive |
| `mission-lab` | `$LIQUID_OVERSIGHT_WORKSPACE/mission-lab` | `52a1325` (`origin/main`) |
| `jovin-harness` | `$LIQUID_OVERSIGHT_WORKSPACE/jovin-harness` | `83e30d1` (`origin/main`) |
| `JoVin` | `$LIQUID_OVERSIGHT_WORKSPACE/JoVin` | `1310b87` (`origin/main`) |
| `jovin-harness-demo` | `$LIQUID_OVERSIGHT_WORKSPACE/jovin-harness-demo` | `e27e5f0` (`origin/main`) |

## Three Oversight Pillars (`run_oversight.py`)

1. **AST Oversight (`--pillar ast`)**:
   - Pure-stdlib AST import verification and AST digesting across all `src/sheaf_verify/*.py` modules.
   - `sheaf_verify.liquid_scene_ops.audit_runtime_stdlib_freeze()` + `sheaf_verify.anticheat.audit_kernel_source()` on `api11_1.py`, `liquid_adapter.py`, `liquid_scene_ops.py`, `liquid_ui.py`.
   - `JoVin` `checker_purity.check_source()` calibrated AST non-mutation check via Python 3.14 (`/usr/bin/python3`).
2. **Control-Graph Oversight (`--pillar control`)**:
   - `sheaf_verify.control_graph.problems()` across all 22 `GATES`, plus canonical fixture verification against anchor `307711a4d841c2c8fa0bbd954d15b2a585012608528c9f53b9ea08ad717bd7c4`.
   - `mission-lab` `equation_graph` policy evaluation and invariant checks.
3. **Execution-Graph Oversight (`--pillar execution`)**:
   - `iterations/exec-hypergraph-v01` (`hadukenn_exec`) 71-test suite.
   - Sealed `research.mission_lab_v0_1` DAG `validate -> plan -> run -> replay` audit over 8 core v1.5.0 liquid measurement artifacts (including the studio HTML snapshot), writing evidence cleanly under gitignored `research/mission_lab_v0_1/evidence/`.
   - `jovin-harness doctor` readiness check and `jovin-harness-demo/evidence_tools/verify_evidence.py` receipt-chain check.

## Usage

```bash
~/.venv/bin/python run_oversight.py --pillar all
# Optional overrides:
#   LIQUID_OVERSIGHT_WORKSPACE=~/workspace
#   LIQUID_STUDIO_HTML_ARTIFACT=/path/to/liquid_measurement_integrity_studio.html
```

## Activating Live Container-Sandboxed `jovin-harness` Execution

Docker Engine is installed at `/usr/bin/docker`, but `/var/run/docker.sock` is owned by `root:docker` (`0660`) and the user is not currently in the `docker` group. Once Docker socket access is granted:

```bash
sudo usermod -aG docker "$USER"
# Open a new login shell, then build and verify the sandbox image:
~/jovin-harness/.venv/bin/jovin-harness image build
~/jovin-harness/.venv/bin/jovin-harness doctor
~/.venv/bin/python run_oversight.py --pillar execution --run-jovin-verify
```

For Antigravity / stdio MCP clients, see [mcp_config.jovin.json](mcp_config.jovin.json).
