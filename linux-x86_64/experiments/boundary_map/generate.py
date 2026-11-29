"""Derive the experiment from the fingerprinted coordinator without editing the qualification tree."""
import hashlib
from pathlib import Path

HERE = Path(__file__).resolve().parent
source = (HERE.parents[1] / "src/hx1p_gate1.c").read_bytes()
if hashlib.sha256(source).hexdigest() != "eb6686e8ef919c6ead7f167493eb36cf412834fe5c505b8166813de677e5cf91":
    raise ValueError("Coordinator fingerprint changed")
original = source.decode()
generated = original
for before, after in [
    ('#include "hx1p_cpu.h"', '#include "map.h"\n#include "hx1p_cpu.h"'),
    ('    bool htp_closed;', '    bm_result mapped;\n    size_t map_device_bytes;\n    uint64_t phase_ready_ns;\n    bool htp_closed;'),
    ('static void *htp_worker', (HERE / "worker.inc").read_text() + '\nstatic void *htp_worker'),
    ('    hx1p_htp_vote_t vote =', '    if (use_boundary(run->qnn)) return boundary_worker(run);\n    hx1p_htp_vote_t vote ='),
    ('    bool passed = ok', "    if (run.arm == 'D' && use_boundary(run.qnn)) htp_ok = run.htp_closed && run.mapped.ok;\n    bool passed = ok"),
    ('run->arena.reserved_bytes + run->gpu.gpu_buffer_bytes,', 'run->arena.reserved_bytes + run->gpu.gpu_buffer_bytes + run->map_device_bytes,'),
    ('run.arena.reserved_bytes + run.gpu.gpu_buffer_bytes <=', 'run.arena.reserved_bytes + run.gpu.gpu_buffer_bytes + run.map_device_bytes <='),
    ('    puts("]}");', '    printf("],\\"phase_ready_ns\\":%" PRIu64 ",\\"boundary\\":", run->phase_ready_ns);\n    bm_json(&run->mapped);\n    puts("}");'),
]:
    if generated.count(before) != 1:
        raise ValueError(f"Ambiguous integration point {before}")
    generated = generated.replace(before, after)
(HERE / "build/coordinator.c").write_text(generated)

# Extract the actual Arm D assembly for a single-solve numerical reference.
start = original.index("    const uint32_t vars = run->formula.variables;")
end = original.index("    for (unsigned iter = 0; iter < 8", start)
assembly = original[start:end].replace("run->formula.", "formula->")
legacy = '''#include "map.h"
#include "hx1p_gate1_htp.h"
#define SCHUR_SUBSPACE_MAX 16u
bool bm_legacy(const hx1p_wcnf_t *formula, hx1p_arena_t *arena, double *x, bm_result *result)
{
    uint64_t start = hx1p_now_ticks();
    hx1p_htp_stats_t stats = {0};
    hx1p_htp_t *lane = hx1p_htp_open(arena, "f16c_fp32", HX1P_HTP_SUSTAINED, &stats);
    if (!lane) return false;
''' + assembly + '''
    hx1p_ir_result_t ir = {0};
    bool solved = hx1p_htp_schur_refine(lane, n, k, a, b, s, h, rhs, sol, res, &ir);
    bool closed = hx1p_htp_close(lane);
    if (solved) for (unsigned i=0; i<n; ++i) x[i] = sol[i].re;
    *result = (bm_result){.ok=solved && closed, .n=n, .blocks=1, .memberships=n,
                          .sweeps=ir.sweeps, .residual=ir.relative_residual,
                          .elapsed_ns=hx1p_now_ticks()-start};
    return result->ok;
}
'''
(HERE / "build/legacy.c").write_text(legacy)
