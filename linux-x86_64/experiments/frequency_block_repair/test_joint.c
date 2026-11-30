/* Independent original-label oracle. Enumerate every pair and replacement on every legal starting state. */
#include "solver.c"
#include <assert.h>
#include <stdio.h>
#define N 4
#define D 5
#define LENGTH(x) (sizeof(x)/sizeof(*(x)))
static const int32_t labels[D]={-130,-129,-67,-66,-65};
static const struct rule general[]={{0,1,1,0},{1,0,1,0},{1,2,2,1},{2,1,2,1},{3,3,0,0},{3,2,1,-1}};
static const struct rule coupled[]={{0,1,0,0},{1,0,0,0},{1,2,2,1},{2,3,1,0},{3,3,2,2}};
static const struct penalty soft[]={
    {0,1,INT64_MAX,INT64_MAX},{1,0,INT64_MAX,INT64_MAX-1},{0,1,INT64_MAX,1},
    {0,2,14,8},{2,0,0,6},{1,2,31,0},{3,2,0,0},{0,3,9,3},{3,3,INT64_MAX,901},{3,3,1,6}
};
struct evidence {uint32_t seeds,proposals,legal,locked,above64,uphill;};

static bool meets(const struct rule *e,const int32_t *a) {
    int64_t d=llabs((int64_t)a[e->left]-a[e->right]);
    if (e->relation==0) return d==e->distance;
    if (e->relation==1) return d>e->distance;
    return d!=e->distance;
}
static bool valid(const int32_t *a,const struct rule *rules,size_t m) {
    for (size_t j=0;j<m;++j) if (!meets(rules+j,a)) return false;
    return true;
}
static amount objective(const int32_t *a,int v) {
    amount total=0;
    for (size_t k=0;k<LENGTH(soft);++k) {
        const struct penalty *e=soft+k;
        if (v>=0 && (e->left==e->right || ((int)e->left!=v && (int)e->right!=v))) continue;
        int64_t d=llabs((int64_t)a[e->left]-a[e->right]);
        if (d==0) total+=e->co;
        else if (d==1) total+=e->adjacent;
    }
    return total;
}
static void audit(const struct repair *r,int32_t *a,const struct rule *rules,size_t m) {
    assert(valid(a,rules,m) && r->total==objective(a,-1));
    for (int v=0;v<N;++v) {
        int32_t old=a[v];
        assert(r->current[v]==position(r->s,old));
        for (int x=0;x<D;++x) {
            a[v]=labels[x];
            uint32_t idx=index_of(r,(uint32_t)v,position(r->s,a[v])),bad=0;
            for (size_t k=0;k<m;++k) if (!meets(rules+k,a)) ++bad;
            assert(idx!=NONE && r->bad[idx]==bad && r->unary[idx]==objective(a,v));
        }
        a[v]=old;
    }
}
static void fixture(const struct rule *rules,uint32_t m,struct evidence *t) {
    uint32_t offsets[N+1]; int32_t inputs[N*D];
    for (int i=0;i<=N;++i) offsets[i]=i*D;
    for (int i=0;i<N;++i) for (int d=0;d<D;++d) inputs[i*D+d]=labels[(i+d)%D];
    for (int seed=0;seed<D*D*D*D;++seed) {
        int32_t a[N]; int digits=seed;
        for (int v=0;v<N;++v) {a[v]=labels[digits%D];digits/=D;}
        if (!valid(a,rules,m)) continue;
        ++t->seeds;
        struct block_metrics metrics={0};
        struct search s={.n=N,.offsets=offsets,.labels=inputs,.deadline=UINT64_MAX,.limit=65536,
                         .metrics=&metrics.single.hard};
        s.arena=malloc(s.limit);
        assert(s.arena && initialize(&s,N*D,rules,m)==FEASIBLE);
        uint32_t current[N];
        for (int v=0;v<N;++v) current[v]=position(&s,a[v]);
        struct repair r={.s=&s,.m=&metrics.single,.terms=soft,.term_count=LENGTH(soft),.current=current,.rng=728311,
                         .total=objective(a,-1)};
        struct block_search b={.r=&r,.m=&metrics};
        assert(initialize_tables(&r,N*D)==FEASIBLE && initialize_blocks(&b)==FEASIBLE);
        for (int v=0;v<N;++v) {
            assert(set_anchor(&b,v)==FEASIBLE);
            for (int u=v+1;u<N;++u) for (int i=0;i<D;++i) for (int j=0;j<D;++j) {
                int32_t oldv=a[v],oldu=a[u];
                if (labels[i]==oldv || labels[j]==oldu) continue;
                uint32_t x=position(&s,labels[i]),y=position(&s,labels[j]);
                uint32_t ix=index_of(&r,v,x),iy=index_of(&r,u,y);
                uint32_t oldix=index_of(&r,v,r.current[v]),oldiy=index_of(&r,u,r.current[u]);
                bool singly_locked=r.bad[ix] || r.bad[iy];
                amount prior=r.total,scored=0;
                a[v]=labels[i];a[u]=labels[j];
                bool legal=valid(a,rules,m);
                amount raw=objective(a,-1);
                enum status result=joint_score(&b,v,u,x,y,&scored);
                assert(result==(legal?FEASIBLE:INFEASIBLE));
                ++t->proposals;
                if (legal) {
                    ++t->legal; t->locked+=singly_locked; t->above64+=raw>UINT64_MAX; t->uphill+=raw>prior;
                    assert(scored==raw);
                    struct two_move proposal={.v=NONE};
                    /* Either destination alone being tabu must block a non-aspirational pair. */
                    for (int side=0;side<2;++side) {
                        uint32_t barred=side?iy:ix, free_slot=side?ix:iy;
                        r.tabu[barred]=r.m->moves+10;r.tabu[free_slot]=0;r.best_cost=raw;
                        assert(consider(&b,&proposal,v,u,x,y)==FEASIBLE && proposal.v==NONE);
                    }
                    r.best_cost=raw+1;
                    assert(consider(&b,&proposal,v,u,x,y)==FEASIBLE && proposal.v==(uint32_t)v && proposal.score==raw);
                    uint64_t moves=r.m->moves,uphill=r.m->uphill_moves;
                    assert(commit_block(&b,&proposal)==FEASIBLE);
                    assert(r.m->moves==moves+1 && r.m->uphill_moves==uphill+(raw>prior));
                    assert(r.tabu[oldix]==r.tabu[oldiy] && r.tabu[oldix]>r.m->moves);
                    audit(&r,a,rules,m);
                    struct two_move undo_pair={v,u,position(&s,oldv),position(&s,oldu),prior};
                    assert(commit_block(&b,&undo_pair)==FEASIBLE);
                }
                a[v]=oldv;a[u]=oldu;
                if (legal) audit(&r,a,rules,m);
            }
        }
        free(s.arena);
    }
}
int main(void) {
    struct evidence t={0};
    fixture(general,LENGTH(general),&t);
    fixture(coupled,LENGTH(coupled),&t);
    assert(t.seeds>250 && t.proposals>20000 && t.legal>5000 && t.locked>100 &&
           t.uphill>100 && t.above64>100);
    printf("%u seeds, %u joint proposals, %u legal joint changes, %u individually blocked, %u above UINT64_MAX, %u uphill\n",
           t.seeds,t.proposals,t.legal,t.locked,t.above64,t.uphill);
}
