"""Independent reviewer, pure-Python specification and a public-interface exercise."""
from itertools import combinations,product
from collections import Counter
import random
from time import monotonic_ns

def objective(q, p):
    if len(p)!=len(q["domains"]) or any(type(x) is not int or x not in ds for x,ds in zip(p,q["domains"])):
        return None
    for u,v,rel,d in q["rules"]:
        gap=abs(p[u]-p[v])
        if (rel=="eq" and gap!=d) or (rel=="gt" and gap<=d) or (rel=="ne" and gap==d):
            return None
    total=0
    for u,v,co,adj in q["costs"]:
        gap=abs(p[u]-p[v])
        total+=co if gap==0 else adj if gap==1 else 0
    return total

def run():
    from experiments.frequency_repair import engine
    engine.prepare()
    m=(1<<63)-1
    rng=random.Random(630831)
    fixed=[
        ("mutually forced",dict(domains=[[-65,-64],[0,1]],rules=[[0,1,"eq",65],[0,1,"ne",64]],costs=[],budget=0)),
        ("hard contradiction",dict(domains=[[0,1],[0,1]],rules=[[0,1,"eq",0],[1,0,"ne",0]],costs=[],budget=0)),
        ("hard-infeasible seed",dict(domains=[[-1,0,1]]*3,rules=[[0,1,"eq",1],[1,2,"eq",1],[2,0,"eq",1]],costs=[],budget=0)),
        ("large-co",dict(domains=[[0,1],[0,2]],rules=[],costs=[[0,1,m,m] for _ in range(9)]+[[0,0,2,7]],budget=2)),
        ("self-too-big",dict(domains=[[0,1]],rules=[],costs=[[0,0,m,0],[0,0,m,0]],budget=m)),
        ("dup-boundary",dict(domains=[[0],[1]],rules=[[0,1,'eq',1]],costs=[[0,1,4,2],[1,0,9,2],[0,0,1,40]],budget=5)),
        ("near-int-low",dict(domains=[[-2147483648,-2147483647],[-2147483647]],rules=[[0,1,"gt",0]],costs=[[0,1,0,m]],budget=m)),
        ("near-int-high",dict(domains=[[2147483646,2147483647],[2147483646]],rules=[[1,0,"ne",0]],costs=[[1,0,0,m]],budget=m)),
        ("disconnected moves",dict(domains=[[-1,1],[-1,1],[-1]],rules=[[0,1,"eq",0]],costs=[[0,2,4,0]],budget=0)),
        ("empty domain",dict(domains=[[],[1]],rules=[],costs=[],budget=0)),
        ("self-offset",dict(domains=[[-65,-64],[-63]],rules=[[0,0,"ne",1],[1,1,"gt",-1]],costs=[[0,0,0,m]],budget=0)),
    ]
    corpus=list(fixed)
    for i in range(65):
        n=rng.randrange(2,6)
        palette=rng.choice([[-65,-64,-63,-62],[-2,-1,1,2],[63,64,65,66,127]])
        dom=[rng.sample(palette,rng.randrange(1,len(palette)+1)) for _ in range(n)]
        rules=[[rng.randrange(n),rng.randrange(n),rng.choice(["eq","ne","gt"]),rng.randrange(-1,3)] for _ in range(rng.randrange(0,n+1))]
        costs=[[rng.randrange(n),rng.randrange(n),rng.choice([0,0,1,2,10,m]),rng.choice([0,1,3,m])] for _ in range(2*n)]
        costs.extend(rng.choices(costs,k=2))
        q=dict(domains=dom,rules=rules,costs=costs,budget=0)
        scores=[x for p in product(*dom) if (x:=objective(q,p)) is not None]
        opt=min(scores,default=0)
        q["budget"]=min(m,max(0,opt+rng.choice([-1,0,1,5])))
        corpus.append((f"random-{i}",q))
    counters=Counter()
    for name,q in corpus:
        minimum=min((x for p in product(*q["domains"]) if (x:=objective(q,p)) is not None),default=None)
        yes=minimum is not None and minimum<=q["budget"]
        answers=[]
        deadline=monotonic_ns()+22_000_000
        result=engine.solve(q,deadline,lambda p:answers.append((list(p),monotonic_ns())))
        if result not in {"UNKNOWN","FEASIBLE","INFEASIBLE"}: raise ValueError((name,result))
        if result=="INFEASIBLE" and yes:raise ValueError(("false infeasible",name,q,minimum,result))
        if result=="FEASIBLE" and not answers:raise ValueError(("no plan",name))
        for p,t in answers:
            value=objective(q,p)
            if value is None or value>q["budget"]:raise ValueError(("invalid plan",name,p,q,value))
            if t>=deadline: raise ValueError(("late publish",name,t-deadline))
        metrics=engine.last_metrics()
        if metrics["arena_used_bytes"]+metrics["ffi_buffer_bytes"]>metrics["workspace_limit_bytes"]: raise ValueError(("workspace",name,metrics))
        counters[(result,yes)]+=1
    print("reviewed",len(corpus),sorted((k,v) for k,v in counters.items()))
    q=fixed[0][1]
    for limit in (0,32,64):
        got=engine.solve(q,monotonic_ns()+20000000,lambda p: (_ for _ in ()).throw(AssertionError()),arena_limit_bytes=limit)
        assert got=="RESOURCE_LIMIT",got
    late=engine.solve(q,monotonic_ns()-1,lambda p: (_ for _ in ()).throw(AssertionError()))
    assert late=="UNKNOWN",late
    print("expired request and three small memory caps passed")
if __name__=="__main__":
    run()
