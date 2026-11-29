static bool use_boundary(const char *backend)
{
    return strcmp(backend, "bm-cpu") == 0 || strcmp(backend, "bm-gpu") == 0 ||
           strcmp(backend, "bm-diagonal") == 0;
}

static void *boundary_worker(pilot_t *run)
{
    hx1p_opencl_t cl = {0};
    bool gpu = strcmp(run->qnn, "bm-gpu") == 0;
    bool diagonal = strcmp(run->qnn, "bm-diagonal") == 0;
    double solution[BM_LIMIT];
    run->htp.dcvs_power_mode = run->qnn;
    bool ok = (!gpu || bm_gpu_open(&cl)) &&
              bm_solve(&run->formula, 0, &run->htp_arena, diagonal,
                       gpu ? &cl : NULL, solution, &run->mapped);
    if (ok) {
        double scale = 1e-12;
        for (unsigned i = 0; i < run->mapped.n; ++i) scale = fmax(scale, fabs(solution[i]));
        pthread_rwlock_wrlock(&run->mailbox);
        for (unsigned i = 0; i < run->mapped.n; ++i) run->schur_phase_bias[i+1] = solution[i] / scale;
        run->has_schur_phases = true;
        run->phase_ready_ns = hx1p_now_ticks() - run->origin_qpc;
        if (run->has_incumbent && run->has_confidence) update_guidance(run);
        pthread_rwlock_unlock(&run->mailbox);
    } else {
        atomic_store_explicit(&run->failure, 1, memory_order_release);
    }
    if (gpu) {
        run->map_device_bytes = run->mapped.blocks * (256 + 2 * 16) * sizeof(float);
        hx1p_opencl_close(&cl);
    }
    run->htp_closed = ok;
    atomic_store_explicit(&run->htp_finished, 1, memory_order_release);
    return NULL;
}
