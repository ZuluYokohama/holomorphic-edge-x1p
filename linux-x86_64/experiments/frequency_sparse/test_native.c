#include "solver.c"
#include <assert.h>
#include <stdio.h>

static void exhaustive_revisions(void) {
    uint64_t revised_count=0;
    for (unsigned table=0;table<512;++table) {
        uint64_t rows[2][3]={{0}}; struct arc arcs[2]={{.from=0,.to=1,.forbidden=rows[0]},
                                                        {.from=1,.to=0,.forbidden=rows[1]}};
        for (unsigned x=0;x<3;++x) for (unsigned y=0;y<3;++y) if (table & (1u<<(x*3+y))) {
            rows[0][x]|=UINT64_C(1)<<y; rows[1][y]|=UINT64_C(1)<<x;
        }
        for (unsigned i=0;i<2;++i) for (unsigned j=0;j<3;++j) {
            unsigned bits=__builtin_popcountll(rows[i][j]);
            if (bits>arcs[i].max_forbidden) arcs[i].max_forbidden=bits;
        }
        for (unsigned l=1;l<8;++l) for (unsigned r=1;r<8;++r) for (unsigned rev=0;rev<2;++rev) {
            uint64_t domains[2]={l,r};
            struct metrics m={0};
            struct search s={.arc=arcs,.metrics=&m,.domains=domains};
            uint64_t ref=0;
            for (unsigned x=0;x<3;++x) for (unsigned y=0;y<3;++y) {
                if ((l&(1u<<x)) && (r&(1u<<y)) && !(table&(1u<<(x*3+y)))) ref|=1u<<(rev?y:x);
            }
            s.intersection=false; assert(revised(&s,rev)==ref);
            s.intersection=true; assert(revised(&s,rev)==ref);
            ++revised_count;
        }
    }
    printf("%llu complete 3x3 oriented table/domain revisions\n",(unsigned long long)revised_count);
}

static bool assignment_ok(const struct forbidden *rows,unsigned m,const int32_t *p,
                          const int32_t *prior,int cap) {
    int moves=(p[0]!=prior[0])+(p[1]!=prior[1])+(p[2]!=prior[2]);
    if (moves>cap) return false;
    for (unsigned j=0;j<m;++j)
        if (p[rows[j].u]==rows[j].x && p[rows[j].v]==rows[j].y) return false;
    return true;
}

int main(void) {
    exhaustive_revisions();
    uint32_t rng=26627;
    const int32_t labels[]={-11,0,3,-11,0,3,-11,0,3}, prior[]={-11,0,99};
    uint32_t offsets[]={0,3,6,9};
    int32_t plan[3];
    uint64_t queries=0;
    for (unsigned k=0;k<500;++k) {
        struct forbidden rows[12];
        for (unsigned j=0;j<12;++j) {
            rng=1664525*rng+1013904223;
            rows[j]=(struct forbidden){(rng>>5)%3,labels[(rng>>13)%3],(rng>>17)%3,labels[(rng>>25)%3]};
        }
        for (int cap=-1;cap<4;++cap) {
            bool sat=false;
            for (unsigned x=0;x<3;++x) for (unsigned y=0;y<3;++y) for (unsigned z=0;z<3;++z) {
                int32_t p[]={labels[x],labels[y],labels[z]};
                sat|=assignment_ok(rows,12,p,prior,cap);
            }
            for (unsigned mode=0;mode<2;++mode) {
                struct metrics m;
                int status=sparse_frequency_solve(3,offsets,labels,9,prior,rows,12,cap,UINT64_MAX,16384,mode,plan,&m);
                assert(status==(sat?FEASIBLE:INFEASIBLE));
                if (sat) assert(assignment_ok(rows,12,plan,prior,cap));
                ++queries;
            }
        }
    }
    printf("%llu full C calls checked against independent enumeration\n",(unsigned long long)queries);
    return 0;
}
