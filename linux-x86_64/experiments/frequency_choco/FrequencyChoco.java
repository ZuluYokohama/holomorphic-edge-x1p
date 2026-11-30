import java.io.BufferedInputStream;
import java.io.BufferedOutputStream;
import java.io.ByteArrayInputStream;
import java.io.DataInputStream;
import java.io.DataOutputStream;
import java.io.EOFException;
import java.io.IOException;
import org.chocosolver.solver.Model;
import org.chocosolver.solver.Solver;
import org.chocosolver.solver.variables.IntVar;

public final class FrequencyChoco {
    private static final int READY = 0x43484f36;
    private static final int FEASIBLE = 1, INFEASIBLE = 2, UNKNOWN = 3, INVALID = 4;
    private static final int MAX_FRAME = 16 * 1024 * 1024;

    private static boolean expired(long start, long budget) {
        return System.nanoTime() - start >= budget;
    }

    private static void solve(DataInputStream input, DataOutputStream output) throws IOException {
        long budget = input.readLong();
        long start = System.nanoTime();
        int n = input.readInt();
        int m = input.readInt();
        Model model = new Model();
        IntVar[] vars = new IntVar[n];
        for (int i = 0; i < n; i++) {
            if (expired(start, budget)) { output.writeInt(UNKNOWN); return; }
            int[] values = new int[input.readInt()];
            if (values.length == 0) { output.writeInt(INFEASIBLE); return; }
            for (int j = 0; j < values.length; j++) values[j] = input.readInt();
            vars[i] = model.intVar("x" + i, values);
        }
        for (int i = 0; i < m; i++) {
            if ((i & 127) == 0 && expired(start, budget)) { output.writeInt(UNKNOWN); return; }
            int u = input.readInt(), v = input.readInt(), op = input.readInt(), gap = input.readInt();
            if (op != 0 && op != 1) { output.writeInt(INVALID); return; }
            if (u == v) {
                if (op == 1 || gap != 0) { output.writeInt(INFEASIBLE); return; }
            } else {
                model.distance(vars[u], vars[v], op == 0 ? "=" : ">", gap).post();
            }
        }
        if (input.available() != 0) throw new IOException("Unread request bytes");
        Solver solver = model.getSolver();
        solver.addStopCriterion(() -> expired(start, budget));
        if (!solver.solve()) {
            output.writeInt(solver.isStopCriterionMet() || expired(start, budget) ? UNKNOWN : INFEASIBLE);
            return;
        }
        int[] answer = new int[n];
        for (int i = 0; i < n; i++) answer[i] = vars[i].getValue();
        if (expired(start, budget)) { output.writeInt(UNKNOWN); return; }
        output.writeInt(FEASIBLE);
        output.writeInt(answer.length);
        for (int value : answer) output.writeInt(value);
    }

    public static void main(String[] args) throws IOException {
        long expectedParent = Long.parseLong(args[0]);
        ProcessHandle parent = ProcessHandle.current().parent().orElseThrow();
        if (parent.pid() != expectedParent) return;
        parent.onExit().thenRun(() -> Runtime.getRuntime().halt(0));
        try (DataInputStream input = new DataInputStream(new BufferedInputStream(System.in));
             DataOutputStream output = new DataOutputStream(new BufferedOutputStream(System.out))) {
            output.writeInt(READY);
            output.flush();
            while (true) {
                int length;
                try { length = input.readInt(); } catch (EOFException finished) { return; }
                if (length < 16 || length > MAX_FRAME) throw new IOException("Invalid frame size");
                byte[] frame = new byte[length];
                input.readFully(frame);
                try (DataInputStream request = new DataInputStream(new ByteArrayInputStream(frame))) {
                    solve(request, output);
                }
                output.flush();
            }
        }
    }
}
