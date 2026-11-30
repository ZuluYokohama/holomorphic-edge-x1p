#include "hx1p_numeric.h"
#include <math.h>
#include <stdio.h>

int main(void)
{
    unsigned cases=0;
    for (int backend=0;backend<=1;++backend) {
        if (!hx1p_numeric_set_backend(backend)) { if (backend==1) continue; return 1; }
        for (size_t n=1;n<=9;++n) {
            hx1p_complex64_t h[81]={{0}},b[9]={{0}},x[9],r[9],known[9];
            for(size_t i=0;i<n;++i) known[i]=(hx1p_complex64_t){.1*(double)(i+1),-.03*(double)(i+1)};
            for(size_t i=0;i<n;++i) for(size_t j=0;j<n;++j) {
                h[i*n+j]=(hx1p_complex64_t){i==j?5.0:0.05,i==j?0:.01*((double)i-(double)j)};
                b[i].re+=h[i*n+j].re*known[j].re-h[i*n+j].im*known[j].im;
                b[i].im+=h[i*n+j].re*known[j].im+h[i*n+j].im*known[j].re;
            }
            hx1p_ir_result_t ir;
            if(hx1p_hermitian_pcg_solve(n,h,b,x,r,&ir)!=HX1P_IR_CONVERGED) return 2;
            for(size_t i=0;i<n;++i) if(hypot(x[i].re-known[i].re,x[i].im-known[i].im)>1e-9) return 3;
            ++cases;
        }
    }
    hx1p_numeric_set_backend(-1);
    printf("{\"passed\":true,\"odd_even_backend_cases\":%u}\n",cases);
    return 0;
}
