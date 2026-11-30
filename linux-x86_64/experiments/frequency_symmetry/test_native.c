/* Independent fixed-assignment oracle for every unary, hard counter and accepted move. */
#include "solver.c"
#include <assert.h>
#include <stdio.h>

#define VARIABLES 4
#define VALUES 5
static const int32_t channels[VALUES] = {-66,-65,-64,-2,0};
static const struct rule rules[] = {{0,1,1,0},{1,2,2,1},{0,1,1,0},{3,3,0,0},{3,1,LE,0}};
static const struct penalty costs[] = {
    {0,1,INT64_MAX,INT64_MAX},{0,1,INT64_MAX,INT64_MAX},{1,0,INT64_MAX,12},
    {0,2,3,INT64_MAX},{2,0,6,1},{0,3,8,5},{3,0,2,3},{3,3,INT64_MAX,1},{3,3,8,9}
};
#define COUNT(a) (sizeof(a)/sizeof(*(a)))

static bool rule_ok(const struct rule *rule, const int32_t x[]) {
    int64_t g = llabs((int64_t)x[rule->left]-x[rule->right]);
    if (rule->relation==LE) return x[rule->left]<=x[rule->right];
    switch (rule->relation) {
        case 0: return g == rule->distance;
        case 1: return g > rule->distance;
        default: return g != rule->distance;
    }
}

static amount reference(const int32_t x[], int var) {
    amount sum=0;
    for (size_t i=0;i<COUNT(costs);++i) {
        struct penalty p=costs[i];
        if (var>=0 && (p.left==p.right || ((int)p.left!=var && (int)p.right!=var))) continue;
        int64_t g=llabs((int64_t)x[p.left]-x[p.right]);
        if (g==0) sum+=p.co;
        if (g==1) sum+=p.adjacent;
    }
    return sum;
}

static void audit(struct repair *r, int32_t x[]) {
    assert(r->total==reference(x,-1));
    for (int v=0;v<VARIABLES;++v) {
        int32_t old=x[v];
        assert(r->current[v]==position(r->s,old));
        for (uint32_t i=0;i<VALUES;++i) {
            x[v]=channels[i];
            uint32_t idx=index_of(r,(uint32_t)v,position(r->s,x[v])), bad=0;
            for (size_t k=0;k<COUNT(rules);++k) {
                if (((int)rules[k].left==v || (int)rules[k].right==v) && !rule_ok(rules+k,x)) ++bad;
            }
            assert(r->bad[idx]==bad);
            assert(r->unary[idx]==reference(x,v));
        }
        x[v]=old;
    }
}

static void test_order_propagator(void) {
    const int32_t values[] = {-70,-68,-3,60,67};
    struct rule empty[1]={{0}};
    for (int kind=LE;kind<=GE;++kind) for (unsigned a=1;a<32;++a) for (unsigned b=1;b<32;++b) {
        uint32_t off[3]={0}; int32_t labs[10]; unsigned n=0;
        for (int v=0;v<2;++v) {
            for (int i=0;i<5;++i) if ((v?b:a) & (1u<<i)) labs[n++]=values[i];
            off[v+1]=n;
        }
        struct metrics metrics={0};
        struct search s={.n=2,.offsets=off,.labels=labs,.limit=4096,.deadline=UINT64_MAX,.metrics=&metrics};
        s.arena=malloc(s.limit);
        assert(s.arena && initialize(&s,n,empty,0)==FEASIBLE);
        struct arc arc={0,1,NONE,kind,0};
        unsigned retained=0;
        for (int i=0;i<5;++i) if (a & (1u<<i)) {
            unsigned exact=0;
            for (int j=0;j<5;++j) if (b & (1u<<j))
                exact+=kind==LE ? values[i]<=values[j] : values[i]>=values[j];
            assert(support_count(&s,&arc,position(&s,values[i]))==exact);
            if (exact) retained|=1u<<i;
        }
        assert(revise(&s,&arc)==(retained ? FEASIBLE : INFEASIBLE));
        if (retained) for (int i=0;i<5;++i) if (a & (1u<<i))
            assert(member(&s,0,position(&s,values[i]))==!!(retained & (1u<<i)));
        free(s.arena);
    }
}
static void test_full_reduction(void) {
    uint32_t off[]={0,2,4,6,7}, prev[4];
    int32_t labs[]={-65,0,0,-65,-65,0,10}, plan[4];
    struct rule hard[]={{0,1,0,0},{1,2,0,0},{0,2,0,0},{2,0,0,0}};
    struct penalty p[12]={0};
    for (uint32_t v=0;v<3;++v) {
        p[4*v]=(struct penalty){v,3,INT64_MAX,0};
        p[4*v+1]=(struct penalty){3,v,INT64_MAX,0};
        p[4*v+2]=(struct penalty){v,3,8,0};
        p[4*v+3]=(struct penalty){v,v,3,7};
    }
    struct repair_metrics m;
    assert(symmetry_frequency_solve(4,off,labs,7,hard,4,p,12,9,UINT64_MAX,32768,1,plan,prev,&m)==FEASIBLE);
    assert(prev[0]==NONE && prev[1]==0 && prev[2]==1 && prev[3]==NONE);
    assert(m.interchangeable_pairs==3 && m.order_arcs==2 && m.best_cost_lo==9);
    assert(plan[0]==plan[1] && plan[1]==plan[2]);
    ++p[2].co;
    assert(symmetry_frequency_solve(4,off,labs,7,hard,4,p,12,9,UINT64_MAX,32768,1,plan,prev,&m)==FEASIBLE);
    assert(m.interchangeable_pairs==1 && prev[1]==NONE && prev[2]==1);
}
int main(void) {
    test_full_reduction();
    test_order_propagator();
    uint32_t offsets[VARIABLES+1]={0}, tested=0, walked=0;
    int32_t labels[VARIABLES*VALUES];
    for (int i=0;i<VARIABLES;++i) {
        offsets[i+1]=offsets[i]+VALUES;
        for (int j=0;j<VALUES;++j) labels[VALUES*i+j]=channels[(j+i)%VALUES];
    }
    for (uint32_t packed=0;packed<VALUES*VALUES*VALUES*VALUES;++packed) {
        uint32_t code=packed, current[VARIABLES];
        int32_t x[VARIABLES];
        for (int i=0;i<VARIABLES;++i) { x[i]=channels[code%VALUES]; code/=VALUES; }
        bool valid=true;
        for (size_t k=0;k<COUNT(rules);++k) valid=valid && rule_ok(rules+k,x);
        if (!valid) continue;
        struct repair_metrics metrics={0};
        struct search s={.n=VARIABLES,.offsets=offsets,.labels=labels,.limit=32768,
                         .deadline=UINT64_MAX,.metrics=&metrics.hard};
        s.arena=malloc(s.limit);
        assert(s.arena && initialize(&s,VARIABLES*VALUES,rules,COUNT(rules)-1)==FEASIBLE);
        uint32_t a=s.arcs;
        s.arc[a]=(struct arc){3,1,s.heads[3],LE,0};
        s.arc[a+1]=(struct arc){1,3,s.heads[1],GE,0};
        s.heads[3]=a; s.heads[1]=a+1; s.arcs+=2;
        for (int v=0;v<VARIABLES;++v) current[v]=position(&s,x[v]);
        struct repair r={.s=&s,.current=current,.m=&metrics,.terms=costs,.term_count=COUNT(costs),
                         .total=reference(x,-1)};
        assert(initialize_tables(&r,VARIABLES*VALUES)==FEASIBLE);
        audit(&r,x);
        ++tested;
        for (int v=0;v<VARIABLES;++v) for (int k=0;k<VALUES;++k) {
            int32_t old=x[v];
            uint32_t next=position(&s,channels[k]);
            if (old==channels[k] || r.bad[index_of(&r,(uint32_t)v,next)]) continue;
            assert(move_to(&r,(uint32_t)v,next)==FEASIBLE);
            x[v]=channels[k];
            audit(&r,x);
            assert(move_to(&r,(uint32_t)v,position(&s,old))==FEASIBLE);
            x[v]=old;
            audit(&r,x);
            walked+=2;
        }
        free(s.arena);
    }
    assert(tested>=200 && walked>2400);
    printf("%u feasible fixed assignments; %u independently checked transitions\n",tested,walked);
    return 0;
}
