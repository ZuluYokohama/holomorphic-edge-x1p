#include "map.h"
#include <immintrin.h>
#include <math.h>
#include <stdio.h>
#include <string.h>

typedef struct {
    unsigned n, blocks;
    double *h, *rhs, *inverse_scale, *weight;
    int *ids;
    float *e, *local_rhs, *local_result;
} boundary_map;

static void assemble(const hx1p_wcnf_t *f, boundary_map *m)
{
    const unsigned n=m->n;
    double max_weight=1;
    for (unsigned r=0;r<f->clauses;++r) max_weight=fmax(max_weight,(double)f->rows[r].weight);
    for (unsigned i=0;i<n;++i) m->h[i*n+i]=6.0-0.25*0.25;
    for (unsigned r=0;r<f->clauses;++r) {
        const hx1p_clause_t *row=&f->rows[r];
        const double weight=row->weight ? 0.25+0.75*((double)row->weight/max_weight) : 1.0;
        const double scale=weight/(row->count ? row->count : 1);
        for (unsigned j=0;j<row->count;++j) {
            int l=f->literals[row->offset+j];
            unsigned i=hx1p_var(l)-1;
            if (i>=n) continue;
            m->rhs[i]+=l>0 ? scale : -scale;
            m->h[i*n+i]+=0.25*scale;
            for (unsigned k=j+1;k<row->count;++k) {
                int t=f->literals[row->offset+k];
                unsigned v=hx1p_var(t)-1;
                if (v>=n || i==v) continue;
                double coupling=((l>0)==(t>0) ? -0.02 : 0.02)*scale;
                m->h[i*n+v]+=coupling;
                m->h[v*n+i]+=coupling;
            }
        }
    }
}

static bool prepare(const hx1p_wcnf_t *f,unsigned n,hx1p_arena_t *arena,boundary_map *m,bm_result *res)
{
    // For the legacy-sized probe, fit one block exactly. Larger systems share halos.
    unsigned blocks=n<=BM_BLOCK ? 1 : (n+BM_CORE-1)/BM_CORE;
    m->n=n; m->blocks=blocks; res->n=n; res->blocks=blocks;
#define TAKE(field,count) do { size_t cells=(count); m->field=hx1p_arena_alloc(arena,cells,sizeof(*m->field),64); \
    if (!m->field) { return false; } memset(m->field,0,cells*sizeof(*m->field)); } while(0)
    TAKE(h,(size_t)n*n); TAKE(rhs,n); TAKE(inverse_scale,n); TAKE(weight,n);
    TAKE(ids,blocks*16); TAKE(e,blocks*256); TAKE(local_rhs,blocks*16); TAKE(local_result,blocks*16);
#undef TAKE
    assemble(f,m);
    for (unsigned i=0;i<n;++i) m->inverse_scale[i]=1.0/sqrt(m->h[i*n+i]);
    for (unsigned g=0;g<blocks;++g) {
        int *ids=m->ids+16*g;
        for (int j=0;j<16;++j) ids[j]=-1;
        unsigned begin=g*BM_CORE, end=blocks==1 ? n : (begin+BM_CORE<n ? begin+BM_CORE : n);
        unsigned count=end-begin;
        double scores[BM_LIMIT]={0};
        for (unsigned i=begin;i<end;++i) {
            ids[i-begin]=(int)i;
            for (unsigned j=0;j<n;++j) if (j<begin || j>=end) scores[j]+=fabs(m->h[i*n+j]);
        }
        while (count<16) {
            int best=-1;
            for (unsigned v=0;v<n;++v)
                if (scores[v]>0 && (best<0 || scores[v]>scores[best])) best=(int)v;
            if (best<0) break;
            ids[count++]=best;
            scores[best]=0;
        }
        res->memberships+=count;
        for (unsigned i=0;i<count;++i) {
            unsigned u=(unsigned)ids[i];
            m->weight[u]+=1;
            double radius=0;
            for (unsigned j=0;j<count;++j) if (i!=j) {
                unsigned v=(unsigned)ids[j];
                double x=m->h[u*n+v]*m->inverse_scale[u]*m->inverse_scale[v];
                float value=(float)x;
                m->e[g*256+i*16+j]=value;
                radius+=fmax(fabs(x),fabs((double)value));
            }
            res->band_radius=fmax(res->band_radius,radius);
        }
    }
    for (unsigned i=0;i<n;++i) {
        if (m->weight[i]<1) return false;
        double count=m->weight[i];
        m->weight[i]=1.0/sqrt(count);
        res->partition_error=fmax(res->partition_error,fabs(count*m->weight[i]*m->weight[i]-1.0));
    }
    // Gershgorin encloses each equilibrated local operator in [1-r, 1+r].
    if (!(res->band_radius<1.0)) return false;
    double contraction=0.75*res->band_radius;
    res->steps=contraction>0 ? (unsigned)fmax(1.0,ceil(log(1e-7)/log(contraction))) : 1;
    return res->steps<=64;
}

static inline float dot16(const float *r,const float *v)
{
    __m256 lo=_mm256_mul_ps(_mm256_loadu_ps(r),_mm256_loadu_ps(v));
    __m256 hi=_mm256_mul_ps(_mm256_loadu_ps(r+8),_mm256_loadu_ps(v+8));
    __m256 both=_mm256_add_ps(lo,hi);
    __m128 s=_mm_add_ps(_mm256_castps256_ps128(both),_mm256_extractf128_ps(both,1));
    s=_mm_hadd_ps(s,s);
    return _mm_cvtss_f32(_mm_hadd_ps(s,s));
}

static void cpu_apply(boundary_map *m,unsigned steps)
{
    for (unsigned g=0;g<m->blocks;++g) {
        const float *e=m->e+256*g;
        float *z=m->local_result+16*g;
        float target[16],next[16];
        memcpy(z,m->local_rhs+16*g,16*sizeof(float));
        for (int pass=0;pass<2;++pass) {
            for (int i=0;i<16;++i) target[i]=z[i]+0.25f*dot16(e+16*i,z);
            for (unsigned k=0;k<steps;++k) {
                for (int i=0;i<16;++i) next[i]=target[i]-0.75f*dot16(e+16*i,z);
                memcpy(z,next,sizeof(next));
            }
        }
    }
}

bool bm_gpu_open(hx1p_opencl_t *cl)
{
    FILE *f=fopen(BM_KERNEL,"rb");
    if (!f) return false;
    char src[8192];
    size_t len=fread(src,1,sizeof(src),f);
    bool complete=feof(f) && !ferror(f);
    fclose(f);
    return complete && hx1p_opencl_open(cl,src,len,"apply_boundary")==CL_SUCCESS;
}

static bool gpu_apply(hx1p_opencl_t *cl, boundary_map *m,bm_result *res,cl_mem *buffers)
{
    size_t work=16*m->blocks, local=16, bytes=work*sizeof(float);
    cl_int err=clEnqueueWriteBuffer(cl->queue,buffers[1],CL_TRUE,0,bytes,m->local_rhs,0,NULL,NULL);
    for (unsigned i=0;i<3 && !err;++i) err=clSetKernelArg(cl->kernel,i,sizeof(cl_mem),&buffers[i]);
    if (!err) err=clSetKernelArg(cl->kernel,3,sizeof(res->steps),&res->steps);
    cl_event event=NULL;
    if (!err) err=clEnqueueNDRangeKernel(cl->queue,cl->kernel,1,NULL,&work,&local,0,NULL,&event);
    if (!err) err=clEnqueueReadBuffer(cl->queue,buffers[2],CL_TRUE,0,bytes,m->local_result,0,NULL,NULL);
    cl_ulong start=0,end=0;
    if (!err) err=clGetEventProfilingInfo(event,CL_PROFILING_COMMAND_START,sizeof(start),&start,NULL);
    if (!err) err=clGetEventProfilingInfo(event,CL_PROFILING_COMMAND_END,sizeof(end),&end,NULL);
    if (event) clReleaseEvent(event);
    if (err || end<=start) return false;
    res->kernel_ns+=end-start;
    ++res->dispatches;
    return true;
}

bool bm_solve(const hx1p_wcnf_t *f,unsigned limit,hx1p_arena_t *arena,bool diagonal,
              hx1p_opencl_t *cl,double *solution,bm_result *res)
{
    *res=(bm_result){0};
    uint64_t begin=hx1p_now_ticks();
    unsigned n=(limit && limit<f->variables) ? limit : f->variables;
    if (!n || n>BM_LIMIT) return false;
    boundary_map m={0};
    if (!prepare(f,n,arena,&m,res)) return false;
    cl_mem buffers[3]={0};
    if (cl) {
        cl_int err=0;
        buffers[0]=clCreateBuffer(cl->context,CL_MEM_READ_ONLY|CL_MEM_COPY_HOST_PTR,
                                  m.blocks*256*sizeof(float),m.e,&err);
        if (!err) buffers[1]=clCreateBuffer(cl->context,CL_MEM_READ_ONLY,m.blocks*16*sizeof(float),NULL,&err);
        if (!err) buffers[2]=clCreateBuffer(cl->context,CL_MEM_WRITE_ONLY,m.blocks*16*sizeof(float),NULL,&err);
        if (err) goto done;
    }
    double bnorm=0, residual[BM_LIMIT];
    memset(solution,0,n*sizeof(*solution));
    for (unsigned i=0;i<n;++i) bnorm=fmax(bnorm,fabs(m.rhs[i]));
    for (unsigned iter=0;iter<=32;++iter) {
        double worst=0;
        for (unsigned i=0;i<n;++i) {
            double value=m.rhs[i];
            for (unsigned j=0;j<n;++j) value-=m.h[i*n+j]*solution[j];
            if (!isfinite(value)) goto done;
            residual[i]=value;
            worst=fmax(worst,fabs(value));
        }
        res->residual=worst/(bnorm>0 ? bnorm : 1);
        if (res->residual<1e-12) { res->ok=true; break; }
        if (iter==32) break;
        uint64_t op_start=hx1p_now_ticks();
        for (unsigned k=0;k<m.blocks*16;++k) {
            int v=m.ids[k];
            m.local_rhs[k]=v<0 ? 0 : (float)(residual[v]*m.weight[v]*m.inverse_scale[v]);
        }
        if (diagonal) memcpy(m.local_result,m.local_rhs,m.blocks*16*sizeof(float));
        else if (cl) { if (!gpu_apply(cl,&m,res,buffers)) goto done; }
        else cpu_apply(&m,res->steps);
        // Fixed block and row order; each membership carries the symmetric overlap weight twice.
        for (unsigned k=0;k<m.blocks*16;++k) {
            int v=m.ids[k];
            if (v>=0) solution[v]+=m.local_result[k]*m.weight[v]*m.inverse_scale[v];
        }
        res->local_ns+=hx1p_now_ticks()-op_start;
        ++res->sweeps;
    }
done:
    for (int i=0;i<3;++i) if (buffers[i]) clReleaseMemObject(buffers[i]);
    res->elapsed_ns=hx1p_now_ticks()-begin;
    return res->ok;
}

void bm_json(const bm_result *r)
{
    printf("{\"ok\":%s,\"variables\":%u,\"blocks\":%u,\"memberships\":%u,\"steps\":%u,"
           "\"sweeps\":%u,\"dispatches\":%u,\"band_radius\":%.17g,\"partition_error\":%.17g,"
           "\"relative_residual\":%.17g,\"elapsed_ns\":%llu,\"map_ns\":%llu,\"kernel_ns\":%llu}",
           r->ok?"true":"false",r->n,r->blocks,r->memberships,r->steps,r->sweeps,r->dispatches,
           r->band_radius,r->partition_error,r->residual,(unsigned long long)r->elapsed_ns,
           (unsigned long long)r->local_ns,(unsigned long long)r->kernel_ns);
}
