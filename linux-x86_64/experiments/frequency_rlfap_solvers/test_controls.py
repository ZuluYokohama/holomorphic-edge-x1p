"""Projection-equivalence checks for the distance-rule controls."""
import itertools
from time import monotonic_ns
import unittest
from unittest.mock import patch

from pysat.solvers import Glucose4

from experiments.frequency_rlfap.benchmark import XmlOracle, check, parse_case, solver_input
from . import controls


def request(domains, rules):
    return {'domains': domains, 'rules': rules, 'prior': [ds[0] if ds else 0 for ds in domains],
            'max_retunes': len(domains)}


def literal_truth(plan, rules):
    for left, right, operation, distance in rules:
        observed = abs(plan[left] - plan[right])
        if operation == 'eq' and observed != distance:
            return False
        if operation == 'gt' and observed <= distance:
            return False
    return True


def projected_models(case):
    clauses, rows, domains = controls.encode_order(case, monotonic_ns() + 10_000_000_000)
    with Glucose4(bootstrap_with=clauses) as solver:
        admitted = set()
        for plan in itertools.product(*domains):
            assumptions = [var if value <= cut else -var
                           for value, cuts, literals in zip(plan, domains, rows, strict=True)
                           for cut, var in zip(cuts[:-1], literals, strict=True)]
            if solver.solve(assumptions=assumptions):
                admitted.add(plan)
        return admitted, solver.solve()


class DistanceControlTests(unittest.TestCase):
    def assert_projection(self, case):
        admitted, global_sat = projected_models(case)
        expected = {p for p in itertools.product(*case['domains']) if literal_truth(p, case['rules'])}
        self.assertEqual(admitted, expected)
        self.assertEqual(global_sat, bool(expected))

    def test_projection_across_every_threshold_and_direction(self):
        domains = [[], [4], [1, 4], [7, 1, 4], [-3, 2, 6], [16, 254, 792]]
        for left, right in itertools.product(domains, repeat=2):
            distances = {abs(a - b) for a in left for b in right}
            bounds = {0, 1, 1_000} | {d + offset for d in distances for offset in (-1, 0, 1) if d + offset >= 0}
            for bound, op in itertools.product(sorted(bounds), ('eq', 'gt')):
                case = request([left, right], [[0, 1, op, bound]])
                with self.subTest(left=left, right=right, op=op, bound=bound):
                    self.assert_projection(case)

    def test_project_self_multi_rule_and_independent_orientations(self):
        domains = [[2, 5, 8], [2, 5, 8], [2, 5, 8]]
        for rules in ([], [[0, 0, 'eq', 0]], [[1, 1, 'eq', 3]], [[0, 0, 'gt', 0]],
                      [[0, 1, 'eq', 3], [1, 2, 'eq', 3], [2, 0, 'gt', 3]],
                      [[0, 1, 'eq', 3], [1, 0, 'gt', 3]], [[1, 0, 'gt', 0], [2, 1, 'gt', 0]]):
            with self.subTest(rules=rules):
                self.assert_projection(request(domains, rules))

    def test_both_controls_respect_aliased_domains_singletons_and_strict_cut(self):
        xml = b'''<instance format="XCSP3" type="CSP"><variables>
        <var id="p">16 254 492</var><var id="q" as="p"/><var id="r">16</var>
        </variables><constraints><group><intension>eq(dist(%0,%1),%2)</intension>
        <args>p q 238</args><args>q r 0</args></group><group><intension>gt(dist(%0,%1),%2)</intension>
        <args>p r 237</args></group></constraints></instance>'''
        for method in (controls.sat_order, controls.cp_sat):
            for document, status in ((xml, 'FEASIBLE'), (xml.replace(b'p r 237', b'p r 238'), 'INFEASIBLE')):
                case, oracle = parse_case(document), XmlOracle(document)
                answer = []
                self.assertEqual(method(solver_input(case), monotonic_ns() + 2_000_000_000, answer.append), status)
                if status == 'FEASIBLE':
                    self.assertEqual(answer, [[254, 16, 16]])
                    self.assertEqual(check(case, answer[0]), oracle.verify(answer[0]))
                else:
                    self.assertEqual(answer, [])
            for case, status in ((request([[]], []), 'INFEASIBLE'), (request([[7]], [[0, 0, 'eq', 0]]), 'FEASIBLE'),
                                 (request([[7]], [[0, 0, 'gt', 0]]), 'INFEASIBLE')):
                answer = []
                self.assertEqual(method(case, monotonic_ns() + 2_000_000_000, answer.append), status)
                self.assertEqual(answer, [[7]] if status == 'FEASIBLE' else [])

    def test_expired_deadline_never_publishes(self):
        for rules in ([], [[0, 1, 'eq', 0]]):
            case = request([[16, 254], [16, 254]], rules)
            for control in (controls.cp_sat, controls.sat_order):
                answer = []
                self.assertEqual(control(case, -1, answer.append), 'UNKNOWN')
                self.assertEqual(answer, [])
        self.assertIsNone(controls.encode_order(request([[7]], [[0, 0, 'eq', 0]]), -1))

    def test_deadline_expires_after_model_is_found(self):
        case = request([[7]], [])
        deadline = 1_000_000_000
        for method, readings in ((controls.cp_sat, [0, deadline]),
                                 (controls.sat_order, [0, 0, deadline])):
            published = []
            with patch.object(controls, 'monotonic_ns', side_effect=readings):
                self.assertEqual(method(case, deadline, published.append), 'UNKNOWN')
            self.assertEqual(published, [])


if __name__ == '__main__':
    unittest.main()
