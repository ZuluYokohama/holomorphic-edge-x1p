from pathlib import Path
import tempfile
import unittest
from mission_lab_bridge.runtime import ProcessFailure
from tools.qualify_gpu import plan,verify_device_witness


class DeviceWitnessTests(unittest.TestCase):
    def test_cached_epoch_cannot_escape_history_directory(self):
        from tools.qualify import safe_epoch
        self.assertEqual(safe_epoch('a'*64),'a'*64)
        for bad in ('../../other','/tmp/other','../'*32,None,123):
            with self.assertRaises(ValueError):safe_epoch(bad)

    def test_manifest_covers_nested_traces_and_refuses_escape(self):
        import hashlib
        from mission_lab_bridge.admission import verify_files
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);(root/'trials').mkdir();trace=root/'trials/a.npz';trace.write_bytes(b'original')
            files={'trials/a.npz':hashlib.sha256(trace.read_bytes()).hexdigest()};verify_files(root,files)
            trace.write_bytes(b'corrupt')
            with self.assertRaises(RuntimeError):verify_files(root,files)
            with self.assertRaises(RuntimeError):verify_files(root,{'../escape':'0'*64})

    def test_numeric_receipt_does_not_embed_assignment_and_detects_corruption(self):
        from tools.qualify import numeric_record,load_numeric_record
        from mission_lab_bridge.runtime import atomic_json
        with tempfile.TemporaryDirectory() as temp:
            receipt=Path(temp)/'case.json';trace=receipt.with_suffix('.npz')
            value=numeric_record({'model':'001','cost':'7','elapsed_ns':10,'pcg_ns':0},trace)
            self.assertNotIn('model',value);atomic_json(receipt,value)
            self.assertEqual(load_numeric_record(receipt),value)
            trace.write_bytes(b'corrupt')
            with self.assertRaises(ValueError):load_numeric_record(receipt)

    def test_external_device_certificate_cost_and_hard_clause(self):
        with tempfile.TemporaryDirectory(dir='/dev/shm') as temp:
            good={'n':3,'model':'001','cost':7}
            self.assertTrue(verify_device_witness(good,temp))
            with self.assertRaises(ProcessFailure):verify_device_witness({**good,'model':'000','cost':3},temp)
            with self.assertRaises(ProcessFailure):verify_device_witness({**good,'cost':8},temp)
            with self.assertRaises(ValueError):verify_device_witness({**good,'n':257},temp)

    def test_declared_width_failure_and_late_coverage(self):
        cases=plan();self.assertEqual(len(cases),271)
        self.assertEqual([row[0] for row in cases[1:257]],list(range(1,257)))
        self.assertEqual(sum(row[1]!=0 for row in cases),12)
        self.assertTrue(cases[-2][3]);self.assertTrue(cases[-1][4])
