#include "map.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

bool bm_legacy(const hx1p_wcnf_t *, hx1p_arena_t *, double *, bm_result *);

// Input paths refer to the frozen manifest; case identifiers contain only safe filename characters.
int main(int argc, char **argv)
{
    if (argc < 5) return 2;
    const char *backend = argv[1];
    bool gpu = !strcmp(backend,"gpu"), diagonal = !strcmp(backend,"diagonal");
    bool legacy = !strcmp(backend,"legacy");
    if (!gpu && !diagonal && !legacy && strcmp(backend,"cpu")) return 2;
    if (strcmp(argv[2],"0") && strcmp(argv[2],"16")) return 2;
    unsigned limit = (unsigned)atoi(argv[2]);
    if (legacy && limit != 16) return 2;
    char *end = NULL;
    long repeats = strtol(argv[3], &end, 10);
    if (*end || repeats < 1 || repeats > 100) return 2;
    hx1p_opencl_t device = {0};
    uint64_t start = hx1p_now_ticks();
    if (gpu && !bm_gpu_open(&device)) return 1;
    uint64_t open_ns = gpu ? hx1p_now_ticks()-start : 0;
    for (int i=4; i<argc; ++i) {
        const char *name = strrchr(argv[i],'/');
        name = name ? name+1 : argv[i];
        if (strspn(name,"abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_.") != strlen(name)) return 2;
        hx1p_arena_t storage = {0};
        hx1p_wcnf_t formula = {0};
        if (!hx1p_arena_init(&storage,8u<<20) ||
            hx1p_wcnf_load(argv[i], &storage, &formula) != HX1P_OK) return 1;
        for (long rep=0; rep<repeats; ++rep) {
            hx1p_arena_t work = {0};
            if (!hx1p_arena_init(&work,2u<<20)) return 1;
            bm_result stats = {0};
            double x[BM_LIMIT] = {0};
            bool ok = legacy ? bm_legacy(&formula,&work,x,&stats)
                             : bm_solve(&formula,limit,&work,diagonal,gpu ? &device : NULL,x,&stats);
            if (!ok || !hx1p_arena_ok(&work)) { fprintf(stderr,"Failed %s %s\n",name,backend); return 1; }
            printf("{\"file\":\"%s\",\"variant\":\"%s\",\"limit\":%u,\"repeat\":%ld,"
                   "\"context_open_ns\":%llu,\"operator\":",name,backend,limit,rep,(unsigned long long)open_ns);
            bm_json(&stats);
            fputs(",\"solution\":[",stdout);
            for (unsigned j=0; j<stats.n; ++j) printf("%s%.17g",j ? "," : "",x[j]);
            puts("]}");
            hx1p_arena_destroy(&work);
        }
        hx1p_arena_destroy(&storage);
    }
    if (gpu) hx1p_opencl_close(&device);
    return 0;
}
