"""The 2-bit in-place adder is one Toffoli, matching kickmix iadd."""
import unittest

from .encode import adder_worlds
from .search import synthesize


class SearchTests(unittest.TestCase):
    def test_add2_is_one_toffoli(self):
        worlds, roles, cases = adder_worlds(2)
        found = synthesize(worlds, 4, roles, cases, [], 30)
        self.assertTrue(found["checked"])
        self.assertEqual(found["optimum"], 1)
        self.assertEqual(found["counts"]["toffoli"], 1)
        self.assertEqual(found["counts"]["ancilla"], 0)


if __name__ == "__main__":
    unittest.main()
