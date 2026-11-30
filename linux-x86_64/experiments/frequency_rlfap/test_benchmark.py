import itertools
import unittest
from xml.etree import ElementTree

from .benchmark import XmlOracle, check, parse_case, solver_input
from .certificates import _source_plan


FIXTURE = b'''<instance format="XCSP3" type="CSP"><variables>
<var id="r">100 200 450</var><var id="s" as="r"/><var id="t">350</var>
</variables><constraints><group><intension> eq(dist(%0,%1),%2) </intension>
<args>r s 100</args></group><group><intension> gt(dist(%0,%1),%2) </intension>
<args>s t 150</args></group></constraints></instance>'''


class RlfapTests(unittest.TestCase):
    def test_discrete_as_fixed_distance_and_strict_bound(self):
        case, oracle = parse_case(FIXTURE), XmlOracle(FIXTURE)
        self.assertEqual(case['prior'], [100, 100, 350])
        self.assertEqual(case['max_retunes'], 3)
        good = []
        for channels in itertools.product([100, 200, 350, 450], repeat=3):
            if channels == (200, 100, 350):
                self.assertEqual(check(case, channels), 0)
                self.assertEqual(oracle.verify(channels), 0)
                good.append(channels)
            else:
                for f in (lambda v: check(case, v), oracle.verify):
                    with self.assertRaises(ValueError):
                        f(channels)
        self.assertEqual(len(good), 1)
        for invalid in ([200, 100], [200, 100.0, 350], None):
            for f in (lambda v: check(case, v), oracle.verify):
                with self.assertRaises(ValueError):
                    f(invalid)
        self.assertEqual(set(solver_input({'id': 'example', **case})), {'prior', 'max_retunes', 'domains', 'rules'})

    def test_reject_unsupported_input(self):
        with self.assertRaises(ValueError):
            parse_case(FIXTURE.replace(b'<constraints>', b'<objectives/><constraints>'))
        with self.assertRaises(ValueError):
            parse_case(FIXTURE.replace(b'as="r"', b'as="missing"'))
        with self.assertRaises((KeyError, ValueError)):
            parse_case(FIXTURE.replace(b'gt(dist', b'ge(dist'))

    def test_published_values_are_bound_by_original_identifier(self):
        page = b'''1.2/0.9\tv &lt;instantiation&gt;
1.2/0.9\tv &lt;list&gt;x[2] x[0] x[1]&lt;/list&gt;
1.2/0.9\tv &lt;values&gt;350 200 100&lt;/values&gt;
1.2/0.9\tv &lt;/instantiation&gt;'''
        roots = [v.attrib['id'] for v in ElementTree.fromstring(FIXTURE).findall('variables/var')]
        self.assertEqual(_source_plan(page, 0, roots, list(reversed(roots))), [350, 100, 200])


if __name__ == '__main__':
    unittest.main()
