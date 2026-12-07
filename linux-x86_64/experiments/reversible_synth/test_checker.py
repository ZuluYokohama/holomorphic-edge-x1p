"""Replay checks against the integer spec, with kickmix circuits as fixtures."""
from __future__ import annotations

import unittest

import kickmix as km

from .checker import parse_circuit, replay, resource_counts, satisfies
from .encode import adder_worlds, gf2_mul_worlds


def kickmix_text(build) -> str:
    circuit = build().finish_circuit()
    path = "/tmp/kickmix-fixture.km"
    circuit.to_file(path)
    with open(path, encoding="utf-8") as handle:
        return handle.read()


class CheckerTests(unittest.TestCase):
    def test_toffoli_and_phase_and_cswap(self):
        gates = parse_circuit("CCX q0 q1 q2\nZ q2\nCSWAP q2 q0 q1\n")
        final, phase = replay(gates, [1, 1, 0])[0]
        self.assertEqual(final, (1, 1, 1))
        self.assertEqual(phase, 1)
        swapped, phase0 = replay(gates, [1, 0, 0])[0]
        self.assertEqual((swapped, phase0), ((1, 0, 0), 0))
        self.assertEqual(resource_counts(gates, 0)["toffoli"], 1)

    def test_hmr_branches_and_conditional_cz_keep_bits(self):
        gates = parse_circuit("HMR q0 b0\nCZ q1 q2 if b0\n")
        branches = replay(gates, [1, 1, 1])
        self.assertEqual(len(branches), 2)
        self.assertTrue(all(bits[0] == 0 and bits[1] == 1 and bits[2] == 1 for bits, _ in branches))
        self.assertEqual(sorted(phase for _, phase in branches), [0, 1])

    def test_kickmix_adders_and_multipliers_match_the_spec(self):
        field_mod = {2: 7, 3: 11}
        for n in (2, 3):
            worlds, _roles, cases = adder_worlds(n)

            def build_add(n=n):
                builder = km.CircuitBuilder()
                a = builder.create_quantum_register(n, "a")
                b = builder.create_quantum_register(n, "b")
                builder.iadd(b, target=a)
                return builder

            gates = parse_circuit(kickmix_text(build_add))
            qubits = [q for g in gates for q in (g.args[:1] if g.op == "HMR" else g.args)]
            width = 1 + max(qubits)
            ancilla = list(range(2 * n, width))
            padded = [(init + [0] * len(ancilla), expect + [0] * len(ancilla)) for init, expect in cases]
            self.assertTrue(satisfies(gates, padded, ancilla), f"add{n}")
            self.assertEqual(len(worlds), 1 << (2 * n))

            def build_mul(n=n):
                builder = km.CircuitBuilder()
                t = builder.create_quantum_register(n, "t")
                lhs = builder.create_quantum_register(n, "l")
                rhs = builder.create_quantum_register(n, "r")
                builder.ixor_gf2_mul(lhs, rhs, target=t)
                return builder

            mul_gates = parse_circuit(kickmix_text(build_mul))
            _w, _r, mul_cases = gf2_mul_worlds(n, field_mod[n])
            # Kickmix's out-of-place multiplier uses only the 3n lines.
            self.assertTrue(satisfies(mul_gates, mul_cases, []))
            counts = resource_counts(mul_gates, 0)
            self.assertEqual(counts["toffoli"], {2: 3, 3: 7}[n])
            self.assertEqual(counts["t"], 0)


if __name__ == "__main__":
    unittest.main()
