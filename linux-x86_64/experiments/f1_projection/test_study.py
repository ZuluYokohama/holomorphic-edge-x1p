import subprocess
import tempfile
import unittest
from pathlib import Path

import study


def triangle():
    rows = []
    for v in range(3):
        a, b, c = (3*v+i for i in (1, 2, 3))
        rows += [f"h {a} {b} {c} 0", f"h -{a} -{b} 0", f"h -{a} -{c} 0", f"h -{b} -{c} 0"]
    for left, right in [(0,1), (1,2), (0,2)]:
        for color in range(1,4):
            rows.append(f"h -{3*left+color} -{3*right+color} 0")
    return "\n".join(rows + ["18446744073709551615 -1 0", "1 -5 0"])


class ProjectionTests(unittest.TestCase):
    def test_coloring_and_wide_objective(self):
        self.assertEqual(study.dsatur(triangle()), {"bits": "100010001", "cost": str(2**64)})

    def test_separate_verifier_rejects_wrong_cost(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d)
            case = path/"tiny.wcnf"
            case.write_text(triangle())
            witness = study.dsatur(triangle())
            study.verify(case, path/"assignment.log", witness)
            with self.assertRaises(subprocess.CalledProcessError):
                study.verify(case, path/"assignment.log", dict(witness, cost=str(2**64-1)))

    def test_timing_and_seed_echo_credit(self):
        rows = []
        for arm in study.ARMS:
            events = [] if arm == "gpu" else [
                {"source":"dsatur","credited":True,"cost":"10"},
            ]
            if arm in ("seed_cpu","seed_gpu"):
                events.append({"source":arm[5:],"credited":arm=="seed_cpu","cost":"7" if arm=="seed_cpu" else "10"})
            rows.append({"case":"tiny","arm":arm,"events":events,"backend":None,"backend_timeout":False,
                         "returned_ns":study.BUDGET_NS+1 if arm=="dsatur" else study.BUDGET_NS})
        summary = study.summarize(rows)
        self.assertEqual(summary["seed_gpu"]["strict_seed_improvements"], 0)
        self.assertEqual(summary["seed_cpu"]["strict_seed_improvements"], 1)
        self.assertEqual(summary["dsatur"]["timely_feasible"], 0)
        self.assertEqual(summary["dsatur"]["deadline_misses"], 1)

    def test_rotating_paired_order(self):
        cases = [{"id":i} for i in range(4)]
        order = study.run_order(cases)
        self.assertEqual([order[i*4][1] for i in range(4)], list(study.ARMS))
        self.assertEqual(len({(c["id"],a) for c,a in order}), 16)


if __name__ == "__main__":
    unittest.main()
