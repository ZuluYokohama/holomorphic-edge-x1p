from dataclasses import replace
import unittest
from experiments.frequency_repack.sources import Source
from experiments.frequency_repack import benchmark
from .fcc import distance_structure, halo, solver_input


class FCCAdmissionTests(unittest.TestCase):
    def test_wire_excludes_source_and_case_identity(self):
        case=dict(id="private", stations=[750,901], domains=[[15,17],[19]], prior=[44,19],
                  forbidden=[[0,17,1,19]], max_retunes=1, group="private")
        out=solver_input(case)
        self.assertEqual(set(out),{"stations","domains","prior","forbidden","max_retunes"})
        self.assertEqual(out["stations"],[0,1])
        self.assertEqual(out["prior"],[44,19])
        self.assertEqual(out["forbidden"],[[0,17,1,19]])

    def test_gap_sensitive_relations_cannot_be_encoded_with_distance_alone(self):
        dom = [{15,16,17}]*3
        exclusions = [(0,15,1,15), (0,15,2,15),(0,16,2,16),(0,17,2,17)]
        self.assertEqual(distance_structure(dom,exclusions),
                         dict(binary_pairs=2,channel_specific_pairs=1,distance_only_pairs=1))

    def test_only_an_explicit_exit_removes_an_unknown_neighbor(self):
        source = Source({1:{15,16},2:{15},3:{16}},{1:15},
                        [(2,15,15,[1]),(3,16,16,[1])],{1:[0,1],2:[0],3:[1]},
                        {1:{2,3},2:{1},3:{1}})
        self.assertNotIn(1,benchmark._eligible(source))
        resolved = replace(source,domains={**source.domains,2:frozenset()})
        self.assertIn(1,benchmark._eligible(resolved))
        allowed,_,published=benchmark._compile_region(resolved,[1])
        self.assertEqual((allowed,published),([{15}],[15]))
        oracle=benchmark.Oracle(benchmark.RegionOracle.from_source(resolved,[1]),{},1)
        self.assertEqual(oracle.verify([15]),0)
        with self.assertRaises(ValueError):oracle.verify([16])
        self.assertEqual(halo(source,{1}),{1,2,3})

if __name__=='__main__':unittest.main()
