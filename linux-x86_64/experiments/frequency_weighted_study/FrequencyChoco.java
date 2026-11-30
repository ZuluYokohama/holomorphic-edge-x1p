import java.io.*;
import java.math.BigInteger;
import java.util.ArrayList;
import org.chocosolver.solver.Model;
import org.chocosolver.solver.Solver;
import org.chocosolver.solver.variables.IntVar;

/** Persistent request worker. Weighted bounds remain exact beyond int32. */
public final class FrequencyChoco {
    private static boolean expired(long start, long budget) {
        return System.nanoTime() - start >= budget;
    }

    private static void weightedBound(Model model, ArrayList<IntVar> vars,
                                      ArrayList<Long> weights, long budget) {
        BigInteger sum = BigInteger.ZERO;
        for (long w : weights) sum = sum.add(BigInteger.valueOf(w));
        if (sum.compareTo(BigInteger.valueOf(budget)) <= 0) return;
        if (sum.bitLength() < 30) {
            int[] coeff = new int[weights.size()];
            for (int i = 0; i < coeff.length; i++) coeff[i] = weights.get(i).intValue();
            model.scalar(vars.toArray(new IntVar[0]), coeff, "<=", (int)budget).post();
            return;
        }
        // sum(w_i*b_i) + nonnegative slack = budget, base 1024. No floating
        // approximation or int64 aggregate is needed. Each column fits int32.
        if (vars.size() > 500000) throw new IllegalArgumentException("Too many budget terms");
        int digits = (sum.add(BigInteger.valueOf(budget)).bitLength() + 9) / 10 + 1;
        IntVar carry = model.intVar(0);
        for (int k = 0; k < digits; k++) {
            ArrayList<IntVar> column = new ArrayList<>();
            ArrayList<Integer> coeff = new ArrayList<>();
            for (int i = 0; i < vars.size(); i++) {
                int d = k >= 7 ? 0 : (int)((weights.get(i) >>> (10 * k)) & 1023);
                if (d != 0) { column.add(vars.get(i)); coeff.add(d); }
            }
            column.add(carry); coeff.add(1);
            column.add(model.intVar("slack" + k, 0, 1023, true)); coeff.add(1);
            IntVar next = k == digits - 1 ? model.intVar(0) : model.intVar("carry" + k, 0, vars.size() + 1, true);
            column.add(next); coeff.add(-1024);
            int[] a = coeff.stream().mapToInt(Integer::intValue).toArray();
            int rhs = k >= 7 ? 0 : (int)((budget >>> (10 * k)) & 1023);
            model.scalar(column.toArray(new IntVar[0]), a, "=", rhs).post();
            carry = next;
        }
    }

    private static void solve(DataInputStream input, DataOutputStream output) throws IOException {
        long budgetNs = input.readLong(), start = System.nanoTime();
        int n = input.readInt(), m = input.readInt(), p = input.readInt();
        long budget = input.readLong();
        if (budget < 0) throw new IOException("Negative objective budget");
        Model model = new Model();
        IntVar[] vars = new IntVar[n];
        for (int i = 0; i < n; i++) {
            if (expired(start, budgetNs)) { output.writeInt(3); return; }
            int[] values = new int[input.readInt()];
            if (values.length == 0) { output.writeInt(2); return; }
            for (int j = 0; j < values.length; j++) values[j] = input.readInt();
            vars[i] = model.intVar("x" + i, values);
        }
        for (int i = 0; i < m; i++) {
            if ((i & 63) == 0 && expired(start, budgetNs)) { output.writeInt(3); return; }
            int u = input.readInt(), v = input.readInt(), op = input.readInt(), gap = input.readInt();
            if (op < 0 || op > 2) throw new IOException("Unsupported distance predicate");
            model.distance(vars[u], vars[v], op == 0 ? "=" : op == 1 ? ">" : "!=", gap).post();
        }
        ArrayList<IntVar> terms = new ArrayList<>();
        ArrayList<Long> weights = new ArrayList<>();
        for (int i = 0; i < p; i++) {
            if ((i & 63) == 0 && expired(start, budgetNs)) { output.writeInt(3); return; }
            int u = input.readInt(), v = input.readInt();
            long w0 = input.readLong(), w1 = input.readLong();
            if (w0 < 0 || w1 < 0) throw new IOException("Negative weight");
            if (w0 != 0) { terms.add(model.distance(vars[u], vars[v], "=", 0).reify()); weights.add(w0); }
            if (w1 != 0) { terms.add(model.distance(vars[u], vars[v], "=", 1).reify()); weights.add(w1); }
        }
        if (input.available() != 0) throw new IOException("Unread bytes");
        weightedBound(model, terms, weights, budget);
        Solver solver = model.getSolver();
        solver.addStopCriterion(() -> expired(start, budgetNs));
        if (!solver.solve()) {
            output.writeInt(solver.isStopCriterionMet() || expired(start, budgetNs) ? 3 : 2);
            return;
        }
        if (expired(start, budgetNs)) { output.writeInt(3); return; }
        output.writeInt(1); output.writeInt(n);
        for (IntVar v : vars) output.writeInt(v.getValue());
    }

    public static void main(String[] args) throws IOException {
        ProcessHandle parent = ProcessHandle.current().parent().orElseThrow();
        if (parent.pid() != Long.parseLong(args[0])) return;
        parent.onExit().thenRun(() -> Runtime.getRuntime().halt(0));
        try (DataInputStream in = new DataInputStream(new BufferedInputStream(System.in));
             DataOutputStream out = new DataOutputStream(new BufferedOutputStream(System.out))) {
            out.writeInt(0x43484f36); out.flush();
            while (true) {
                int length;
                try { length = in.readInt(); } catch (EOFException end) { return; }
                if (length < 28 || length > 16 * 1024 * 1024) throw new IOException("Invalid frame");
                byte[] body = new byte[length]; in.readFully(body);
                solve(new DataInputStream(new ByteArrayInputStream(body)), out);
                out.flush();
            }
        }
    }
}
