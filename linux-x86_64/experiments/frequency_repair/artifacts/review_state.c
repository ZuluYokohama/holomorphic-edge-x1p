#include "../solver.c"
#include <assert.h>
#include <stdio.h>
enum { N=7,D=7,STEP=1500 };
static const int32_t labels[N][D]={
    {-70,-69,-68,-7,-6,-5,58}, {-70,-69,-68,-7,-6,-5,58}, {-70,-69,-68,-7,-6,-5,58},
    {-70,-69,-68,-7,-6,-5,58}, {-70,-69,-68,-7,-6,-5,58}, {-70,-69,-68,-7,-6,-5,58},
    {-70,-69,-68,-7,-6,-5,58}};
static const struct rule rr[]={{0,1,1,0},{1,0,1,0},{1,2,2,1},{2,1,2,1},{2,3,1,-1},
    {4,5,0,1},{6,6,2,1},{0,0,0,0},{3,6,2,2}};
static const struct penalty pp[]={{0,1,4,7},{1,0,5,11},{2,2,13,999},
    {0,3,INT64_MAX,INT64_MAX-1},{3,0,INT64_MAX,INT64_MAX-1},{0,3,INT64_MAX,INT64_MAX-1},
    {3,0,INT64_MAX,INT64_MAX-1},{0,3,INT64_MAX,INT64_MAX-1},{3,1,7,8},{1,2,3,5},{4,2,11,17},
    {1,4,0,0},{5,6,9,8},{6,0,1,16},{5,2,3,7},{6,5,INT64_MAX-2,3}};
#define LEN(x) (sizeof(x)/sizeof(*(x)))
static uint64_t own_rng=214133;
static uint32_t choose(uint32_t n) {
    own_rng = own_rng*UINT64_C(6364136223846793005)+UINT64_C(1442695040888963407);
    return (uint32_t)(own_rng>>32)%n;
}
static int64_t gap(int32_t a,int32_t b) {int64_t d=(int64_t)a-(int64_t)b;return d<0?-d:d;}
static unsigned violated(const struct rule *p,int32_t a,int32_t b) {
    int64_t d=gap(a,b);
    switch(p->relation) {case 0:return d!=p->distance;case 1:return d<=p->distance;default:return d==p->distance;}
}
static uint64_t cost(const struct penalty *p,int32_t a,int32_t b) {
    int64_t d=gap(a,b); return d==0?p->co:d==1?p->adjacent:0;
}
static amount full(const int32_t *p) {
    amount c=0;
    for(size_t i=0;i<LEN(pp);++i)c+=cost(pp+i,p[pp[i].left],p[pp[i].right]);
    return c;
}
int main(void) {
    struct repair_metrics metrics={0};
    uint32_t offs[N+1],current[N],best[N];
    for(unsigned i=0;i<=N;++i)offs[i]=i*D;
    struct search s={.n=N,.offsets=offs,.labels=&labels[0][0],.limit=1<<18,.deadline=UINT64_MAX,.metrics=&metrics.hard};
    s.arena=malloc(s.limit);assert(s.arena);
    assert(initialize(&s,N*D,rr,LEN(rr))==FEASIBLE);
    assert(search(&s)==FEASIBLE);
    struct repair r={.s=&s,.m=&metrics,.terms=pp,.term_count=LEN(pp),.current=current,.best=best,.rng=85123};
    int32_t p[N];
    for(unsigned v=0;v<N;++v){current[v]=s.lowest[v];p[v]=(int32_t)((int64_t)s.base+current[v]);}
    undo(&s,0);
    r.total=r.best_cost=full(p);
    assert(initialize_tables(&r,N*D)==FEASIBLE);
    unsigned over64=0,under64=0,up=0,down=0,asks=0,tabu=0;
    for(unsigned step=0;step<STEP;++step) {
        assert(full(p)==r.total);
        for(size_t j=0;j<LEN(rr);++j)assert(!violated(rr+j,p[rr[j].left],p[rr[j].right]));
        if(r.total>UINT64_MAX) ++over64;else ++under64;
        struct move legal[N*D]; unsigned nlegal=0,nadmissible=0;
        for(unsigned v=0;v<N;++v)for(unsigned d=0;d<D;++d) {
            int32_t x=labels[v][d];
            unsigned bad=0;amount un=0;
            for(size_t j=0;j<LEN(pp);++j) {
                const struct penalty *e=pp+j;
                if(e->left!=e->right && (v==e->left||v==e->right))
                    un+=cost(e,x,p[v==e->left?e->right:e->left]);
            }
            for(size_t j=0;j<LEN(rr);++j) {
                const struct rule *e=rr+j;
                if(e->left!=e->right && (v==e->left||v==e->right))
                    bad+=violated(e,x,p[v==e->left?e->right:e->left]);
            }
            uint32_t pos=(uint32_t)((int64_t)x-s.base),idx=index_of(&r,v,pos);
            assert(idx!=NONE&&r.unary[idx]==un&&r.bad[idx]==bad);
            if(x==p[v]||bad)continue;
            int32_t old=p[v];p[v]=x;amount t=full(p);p[v]=old;
            legal[nlegal++]=(struct move){t,v,pos};
            if(r.tabu[idx]<=r.m->moves||t<r.best_cost)++nadmissible;else ++tabu;
        }
        assert(nlegal);
        struct move proposal={0};
        enum status st=choose_move(&r,step%90,&proposal);
        assert(st==(nadmissible?FEASIBLE:UNKNOWN));
        if(nadmissible) {
            ++asks;
            bool found=false;
            for(unsigned j=0;j<nlegal;++j) if(legal[j].v==proposal.v&&legal[j].x==proposal.x) {
                assert(legal[j].cost==proposal.cost);
                uint32_t idx=index_of(&r,proposal.v,proposal.x);
                assert(r.tabu[idx]<=r.m->moves||proposal.cost<r.best_cost);
                found=true;break;
            }
            assert(found);
        }
        struct move chosen=legal[choose(nlegal)];
        uint32_t oldidx=index_of(&r,chosen.v,r.current[chosen.v]);
        if(chosen.cost>r.total)++up;
        if(chosen.cost<r.total)++down;
        assert(move_to(&r,chosen.v,chosen.x)==FEASIBLE);
        r.tabu[oldidx]=r.m->moves+4;
        p[chosen.v]=(int32_t)((int64_t)s.base+chosen.x);
        if(r.total<r.best_cost)set_best(&r);
        assert(chosen.cost==r.total);
    }
    assert(asks&&tabu&&over64&&under64&&up&&down);
    assert(metrics.moves==STEP&&metrics.uphill_moves==up);
    printf("moves %u, uphill %u, downhill %u, proposals %u, tabu exclusions %u, above 2^64-1 %u, below/equal %u, checked slots %u\n",STEP,up,down,asks,tabu,over64,under64,STEP*N*D);
    free(s.arena);
}
