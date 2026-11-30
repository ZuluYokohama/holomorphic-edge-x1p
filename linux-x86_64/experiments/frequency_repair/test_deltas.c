/* Independent fixed-assignment oracle for every unary, hard counter and accepted move. */
#include "solver.c"
#include <assert.h>
#include <stdio.h>

#define VARIABLES 4
#define VALUES 5
static const int32_t channels[VALUES] = {-66,-65,-64,-2,0};
static const struct rule rules[] = {{0,1,1,0},{1,2,2,1},{0,1,1,0},{3,3,0,0}};
static const struct penalty costs[] = {
    {0,1,INT64_MAX,INT64_MAX},{0,1,INT64_MAX,INT64_MAX},{1,0,INT64_MAX,12},
    {0,2,3,INT64_MAX},{2,0,6,1},{0,3,8,5},{3,0,2,3},{3,3,INT64_MAX,1},{3,3,8,9}
};
#define COUNT(a) (sizeof(a)/sizeof(*(a)))

static bool rule_ok(const struct rule *rule, const int32_t x[]) {
    int64_t g = llabs((int64_t)x[rule->left]-x[rule->right]);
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

int main(void) {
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
        assert(s.arena && initialize(&s,VARIABLES*VALUES,rules,COUNT(rules))==FEASIBLE);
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
    assert(tested>=350 && walked>5000);
    printf("%u feasible fixed assignments; %u independently checked transitions\n",tested,walked);
    return 0;
}
