import asyncio
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import time
import unittest

from mission_lab_bridge.scanner import ScannerSession, semantic_result, verify_result
from mission_lab_bridge.build_identity import require_binary, inputs_digest

SAMPLE=[792.,791.5,20.55,20.54,20.51,20.56,33.04,28.59,28.67,.02595,404200.,-180.]
QUIET=[754.9,758.,19.83,19.59,19.66,19.70,27.02,26.68,26.74,.02595,394100.,-250.]


class ScannerStreamTests(unittest.IsolatedAsyncioTestCase):
    async def test_equivalence_and_b5_reset(self):
        answers={}
        for engine in ('cdcl','r4','enumerate'):
            async with ScannerSession(engine,repetitions=3) as session:
                a=await session.evaluate(SAMPLE)
                quiet=await session.evaluate(QUIET)
                b=await session.evaluate(SAMPLE)
                self.assertEqual(semantic_result(a),semantic_result(b))
                self.assertEqual(quiet['scenario_count'],0)
                self.assertFalse(quiet['triggered'])
                self.assertGreater(a['process_wall_ns'],0)
                self.assertEqual(a['repetitions'],3)
                answers[engine]=semantic_result(a)
            self.assertIsNone(session.process)
        self.assertEqual(answers['cdcl'],answers['r4'])
        self.assertEqual(answers['cdcl'],answers['enumerate'])

    async def test_invalid_frame_does_not_shift_next_response(self):
        async with ScannerSession('enumerate') as session:
            with self.assertRaises(ValueError):await session.evaluate([0.]*12)
            self.assertTrue((await session.evaluate(SAMPLE))['exact_verified'])

    async def test_close_reaps_session_process(self):
        session=await ScannerSession().__aenter__();pid=session.process.pid
        await session.close()
        with self.assertRaises(ProcessLookupError):os.kill(pid,0)


class ScannerIdentityTests(unittest.TestCase):
    def test_cuda_source_changes_invalidate_build_identity(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);(root/'Makefile').write_text('fixture');(root/'cuda').mkdir()
            source=root/'cuda/fixture.cu';source.write_text('before')
            first=inputs_digest(root);source.write_text('after')
            self.assertNotEqual(first,inputs_digest(root))

    def test_corrupt_certificate_rejected(self):
        good={'scenario_count':16,'scenario_pnl_cents':[100]*16,'scenario_witness':'1'+'0'*15,
              'exact_verified':True,'worst_16state_pnl':1.,'triggered':False}
        self.assertIs(verify_result(good),good)
        with self.assertRaises(ValueError):verify_result({**good,'worst_16state_pnl':2.})
        with self.assertRaises(ValueError):verify_result({**good,'scenario_witness':'1'*16})

    def test_stale_headers_and_binary_rejected(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp)
            (root/'src').mkdir();(root/'include').mkdir();(root/'build/portable').mkdir(parents=True)
            (root/'Makefile').write_text('fixture')
            header=root/'include/fixture.h';header.write_text('first')
            binary=root/'build/portable/fixture';binary.write_bytes(b'fixture')
            import hashlib
            receipt={'inputs_sha256':inputs_digest(root),'binaries':{'fixture':hashlib.sha256(binary.read_bytes()).hexdigest()}}
            (binary.parent/'build_identity.json').write_text(json.dumps(receipt))
            require_binary('fixture',root=root)
            header.write_text('changed')
            with self.assertRaises(RuntimeError):require_binary('fixture',root=root)
            header.write_text('first');binary.write_bytes(b'corrupt')
            with self.assertRaises(RuntimeError):require_binary('fixture',root=root)

    def test_parent_death_guard_terminates_worker(self):
        guard,_=require_binary('hx1p_exec_guard')
        with tempfile.TemporaryDirectory() as temp:
            pidfile=Path(temp)/'child.pid'
            worker="import os,sys,time;open(sys.argv[1],'w').write(str(os.getpid()));time.sleep(30)"
            controller="import subprocess,sys,time,os;from pathlib import Path;p=subprocess.Popen(sys.argv[1:]);f=Path(sys.argv[-1]);deadline=time.monotonic()+2\nwhile not f.exists() and time.monotonic()<deadline:time.sleep(.005)\nos._exit(0)"
            subprocess.run([sys.executable,'-c',controller,str(guard),sys.executable,'-c',worker,str(pidfile)],check=True,timeout=3)
            pid=int(pidfile.read_text())
            deadline=time.monotonic()+1
            while time.monotonic()<deadline:
                path=Path(f'/proc/{pid}/stat')
                if not path.exists() or path.read_text().split()[2]=='Z':break
                time.sleep(.005)
            else:
                os.kill(pid,signal.SIGKILL)
                self.fail('worker survived its controller')


if __name__=='__main__':unittest.main()
