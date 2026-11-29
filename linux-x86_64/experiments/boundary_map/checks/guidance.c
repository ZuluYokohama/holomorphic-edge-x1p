// Exercise the exact producer and consumer used by the experimental coordinator.
#define main coordinator_main
#include "../build/coordinator.c"
#undef main
#include <assert.h>

int main(int argc, char **argv)
{
    assert(argc == 2);
    enum { variables = 32, count = variables + 1 };
    int32_t literals[] = {30, 31, 32, -32, 1};
    // Variable 32 has the strongest positive bias but is deliberately below the confidence threshold.
    hx1p_clause_t rows[] = {{0,1,2}, {1,1,2}, {2,1,5}, {3,2,1}};
    int8_t fixed[count] = {0}, incumbent[count] = {0}, assumptions[count] = {0}, received[count] = {0};
    double confidence[count] = {0}, phases[count] = {0};
    for (int i=1; i<=variables; ++i) { incumbent[i]=1; confidence[i]=0.9; }
    confidence[32] = 0.6;
    hx1p_wcnf_t formula = {.variables=variables,.clauses=4,.literal_count=5,.rows=rows,.literals=literals};
    hx1p_u128_t cost;
    assert(hx1p_exact_witness(&formula,incumbent,&cost) && cost.lo == 0 && cost.hi == 0);
    pilot_t run = {.arm='D',.qnn=argv[1],.formula=formula,.origin_qpc=hx1p_now_ticks(),
                   .free_variables=variables,.has_incumbent=true,.has_confidence=true,
                   .best_model=incumbent,.best_confidence=confidence,.schur_phase_bias=phases,
                   .fixed=fixed,.guidance_assumptions=assumptions};
    assert(!pthread_rwlock_init(&run.mailbox,NULL));
    assert(hx1p_arena_init(&run.htp_arena, 2u<<20));
    worker_ctx_t ctx = {.run=&run};
    // Equal confidence and empty boundary scores initially select the first three variables.
    update_guidance(&run);
    assert(cpu_phase_guidance_cb(&ctx,received));
    assert(received[1] && received[2] && received[3] && !received[30] && !received[31]);

    boundary_worker(&run);
    assert(run.htp_closed && run.has_schur_phases && run.mapped.blocks == 4);
    assert(cpu_phase_guidance_cb(&ctx,received));
    assert(received[1] && received[30] && received[31] && !received[32]);
    assert(!received[2] && !received[3] && !cpu_phase_guidance_cb(&ctx,received));
    assert(!atomic_load(&run.failure) && hx1p_arena_ok(&run.htp_arena));
    printf("%s: CPU consumed new phases on global variables 30 and 31; excluded low-confidence variable 32\n",
           argv[1]);
    hx1p_arena_destroy(&run.htp_arena);
    pthread_rwlock_destroy(&run.mailbox);
    return 0;
}
