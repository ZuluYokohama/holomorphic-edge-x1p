"""HiGHS MIP baseline: weighted MaxSAT as 0/1 ILP (one relaxation variable per non-unit soft clause).
Usage: highsrun.py <wcnf> <wall_seconds>. Budget counts parsing; prints best incumbent in MSE format."""
import sys, time
import numpy as np, highspy
t0 = time.monotonic()
path, wall = sys.argv[1], float(sys.argv[2])
nv, hard, soft, top = 0, [], [], None
with open(path, "rb") as f:
    for line in f:
        if not line or line[:1] in b"cp\n":
            if line.startswith(b"p "):
                p = line.split(); nv = int(p[2]); top = int(p[4]) if len(p) > 4 else None
            continue
        tok = line.split()
        lits = [int(x) for x in tok[1:-1]]
        if tok[0] == b"h" or (top is not None and int(tok[0]) >= top): hard.append(lits)
        else: soft.append((int(tok[0]), lits))
for c in hard:
    for l in c: nv = max(nv, abs(l))
for _, c in soft:
    for l in c: nv = max(nv, abs(l))
cost = np.zeros(nv); offset = 0.0
rows = []  # (lits, relax_index or -1)
nrel = 0
for w, c in soft:
    if len(c) == 1:  # unit soft: cost on the literal directly
        l = c[0]
        # soft (l) is violated when l is false
        if l > 0: cost[l - 1] -= w; offset += w      # w * (1 - x)
        else: cost[-l - 1] += w                       # w * x
    else:
        rows.append((c, nv + nrel)); nrel += 1
relw = [w for w, c in soft if len(c) != 1]
rows = [(c, -1) for c in hard] + rows
ncol = nv + nrel
h = highspy.Highs(); h.setOptionValue("output_flag", False)
h.setOptionValue("time_limit", max(1.0, wall - (time.monotonic() - t0) - 1.0)); h.setOptionValue("threads", 1)
lp = highspy.HighsLp(); lp.num_col_ = ncol; lp.num_row_ = len(rows)
lp.col_cost_ = np.concatenate([cost, np.array(relw, float)]); lp.offset_ = offset
lp.col_lower_ = np.zeros(ncol); lp.col_upper_ = np.ones(ncol)
starts, idx, val, lo = [0], [], [], []
for c, r in rows:   # sum_{pos} x + sum_{neg}(1-x) + r >= 1
    neg = 0
    for l in c:
        idx.append(abs(l) - 1); val.append(1.0 if l > 0 else -1.0); neg += l < 0
    if r >= 0: idx.append(r); val.append(1.0)
    lo.append(1.0 - neg); starts.append(len(idx))
lp.row_lower_ = np.array(lo); lp.row_upper_ = np.full(len(rows), highspy.kHighsInf)
lp.a_matrix_.format_ = highspy.MatrixFormat.kRowwise; lp.a_matrix_.start_ = np.array(starts, dtype=np.int32)
lp.a_matrix_.index_ = np.array(idx, dtype=np.int32); lp.a_matrix_.value_ = np.array(val)
lp.integrality_ = [highspy.HighsVarType.kInteger] * ncol
h.passModel(lp); h.run()
sol = h.getSolution()
if not sol.value_valid:
    print("s UNKNOWN"); sys.exit(0)
x = np.round(np.array(sol.col_value[:nv])).astype(int)
bits = "".join("1" if v else "0" for v in x)
def sat(c): return any((x[abs(l) - 1] == 1) == (l > 0) for l in c)
if not all(sat(c) for c in hard):
    print("s UNKNOWN"); sys.exit(0)
o = sum(w for w, c in soft if not sat(c))
status = "OPTIMUM FOUND" if h.getModelStatus() == highspy.HighsModelStatus.kOptimal else "SATISFIABLE"
print(f"o {o}\ns {status}\nv {bits}", flush=True)
