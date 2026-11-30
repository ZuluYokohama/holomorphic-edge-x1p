import json
from pathlib import Path
import tempfile
import unittest
from mission_lab_bridge.runtime import bounded_process
from tools.check_isa import audit


class BuildAuditTests(unittest.TestCase):
    def test_partial_build_does_not_certify_unselected_binary(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);folder=root/'build/experimental-cuda';folder.mkdir(parents=True)
            (root/'Makefile').write_text('fixture')
            source=root/'tiny.c';source.write_text('int main(void){return 0;}\n')
            for name in ('fresh','old'):
                bounded_process(['gcc','-march=x86-64',str(source),'-o',str(folder/name)],5)
            with self.assertRaises(ValueError):audit('experimental-cuda',root=root)
            audit('experimental-cuda',['fresh'],root)
            receipt=json.loads((folder/'build_identity.json').read_text())
            self.assertEqual(set(receipt['binaries']),{'fresh'})
            with self.assertRaises(ValueError):audit('experimental-cuda',['../old'],root)
