"""Build isolated experiment translations from the exact qualified source files."""
import hashlib
from pathlib import Path


HERE = Path(__file__).resolve().parent
BUILD = HERE / "build"
SOURCES = HERE.parents[1] / "src"


def load(name, expected):
    source = (SOURCES / name).read_bytes()
    if hashlib.sha256(source).hexdigest() != expected:
        raise ValueError(f"Qualified source changed: {name}")
    return source.decode()


def change(source, before, after):
    if source.count(before) != 1:
        raise ValueError(f"Expected one integration point: {before}")
    return source.replace(before, after)


def coordinator():
    source = load("hx1p_gate1.c", "eb6686e8ef919c6ead7f167493eb36cf412834fe5c505b8166813de677e5cf91")
    for before, after in [
        ('#include "hx1p_cpu.h"', '#include "startup.h"'),
        ('    hx1p_arena_t htp_arena;', '''    hx1p_arena_t htp_arena;
    hx1p_arena_t startup_arena;
    early_startup startup;'''),
        ('    run->cpu_res = hx1p_cpu_solve_hooked(&run->formula, &run->cpu_arena, model, &hooks);',
         '''    run->startup.origin_ns = run->origin_qpc;
    run->startup.scratch = &run->startup_arena;
    run->cpu_res = early_cpu_solve(&run->formula, &run->cpu_arena, model, &hooks, &run->startup);
    if (run->startup.failed) atomic_store_explicit(&run->failure, 1, memory_order_release);'''),
        ('    puts("]}");', '''    fputs("],\\"startup\\":", stdout);
    early_json(&run->startup);
    puts("}");'''),
        ('argc != 9 || strlen(argv[2]) != 1 || strchr("ABCD", argv[2][0]) == NULL',
         'argc != 10 || strcmp(argv[2], "D") != 0 || !early_valid_mode(argv[9])'),
        ('<A|B|C|D>', 'D'),
        ('<new-incident-dir>\\n', '<new-incident-dir> <baseline|compute-only|diagonal|rational>\\n'),
        ('        .incident = argv[8]', '        .incident = argv[8],\n        .startup = {.mode = argv[9]}'),
        ('              hx1p_arena_slice(&run.arena, HTP_SLICE_BYTES, &run.htp_arena);',
         '''              hx1p_arena_slice(&run.arena, HTP_SLICE_BYTES, &run.htp_arena) &&
              hx1p_arena_slice(&run.arena, (size_t)2 * 1024 * 1024, &run.startup_arena);'''),
        ('gpu_ok && htp_ok && hx1p_arena_ok(&run.arena) &&',
         'gpu_ok && htp_ok && hx1p_arena_ok(&run.arena) && hx1p_arena_ok(&run.startup_arena) &&'),
    ]:
        source = change(source, before, after)
    return source


def solver():
    source = load("hx1p_oryon_cdcl_wmaxsat.c", "c46d867116e03a2af3220f21979c733b7935e3643388707e77c9eb4ff15f67a9")
    # This instance has a separate entry point. The qualified CPU object remains callable for parity tests.
    source = source[:source.index("hx1p_search_result_t hx1p_cpu_solve(")]
    for before, after in [
        ('#include "hx1p_cpu.h"', '#include "startup.h"'),
        ('    bool pin_phases;', '    bool pin_phases;\n    early_startup *trace;'),
        ('        s->phases[var] = s->values[var];', '''        if (s->trace) s->trace->live_seed_sign[var] = 0;
        s->phases[var] = s->values[var];'''),
        ('    memcpy(s->phases, s->hint,', '    s->trace = NULL;\n    memcpy(s->phases, s->hint,'),
        ('            s->phases[v] = g;', '''            if (s->trace) s->trace->live_seed_sign[v] = 0;
            s->phases[v] = g;'''),
        ('                    memcpy(s.phases, s.values,', '                    s.trace = NULL;\n                    memcpy(s.phases, s.values,'),
        ('hx1p_search_result_t hx1p_cpu_solve_hooked(', 'hx1p_search_result_t early_cpu_solve('),
        ('int8_t *assignment, const hx1p_search_hooks_t *hooks)\n{\n    solver_t s =',
         'int8_t *assignment, const hx1p_search_hooks_t *hooks, early_startup *startup)\n{\n    solver_t s ='),
        ('    if (!seed_hard(&s)) {\n        return s.result;\n    }',
         '''    if (!seed_hard(&s)) {
        return s.result;
    }
    if (startup) {
        if (!early_prepare(startup, formula, s.values, s.phases, s.heap_size)) {
            s.result.resource_limit = true;
            return s.result;
        }
        if (startup->changed_signs) s.trace = startup;
    }'''),
        ('        ++s.result.decisions;\n        assign(&s, s.phases[var]',
         '''        ++s.result.decisions;
        if (s.trace && s.trace->live_seed_sign[var]) {
            s.trace->first_variable = var;
            s.trace->first_decision = s.result.decisions;
            s.trace->first_seed_sign = s.trace->live_seed_sign[var];
            s.trace->first_sign = s.phases[var];
            s.trace->first_ticks = hx1p_now_ticks() - s.trace->origin_ns;
            s.trace = NULL;
        }
        assign(&s, s.phases[var]'''),
    ]:
        source = change(source, before, after)
    return source


if __name__ == "__main__":
    BUILD.mkdir(exist_ok=True)
    for name, output in (("coordinator.c", coordinator()), ("solver.c", solver())):
        (BUILD/name).write_text(output)
