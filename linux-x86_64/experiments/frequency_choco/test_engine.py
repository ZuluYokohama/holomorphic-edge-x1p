"""Exercise the real pinned JVM and its process and protocol boundaries."""
import itertools
import os
from pathlib import Path
import signal
import subprocess
import sys
import time
import unittest

from . import engine


def case(domains, rules):
    return {'domains': domains, 'prior': [d[0] if d else 0 for d in domains], 'max_retunes': len(domains), 'rules': rules}


class ChocoTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.build = engine.prepare()

    def setUp(self):
        if not engine.is_running():
            self.startup = engine.start()
            engine.warmup()

    @classmethod
    def tearDownClass(cls):
        engine.close()

    def test_real_vm_projection_and_singletons(self):
        for left, right in itertools.product((16, 30, 254), (16, 30, 254)):
            for op, gap in itertools.product(('eq', 'gt'), (0, 13, 14, 15, 237, 238, 239)):
                p = case([[left], [right]], [[0, 1, op, gap]])
                expected = abs(left - right) == gap if op == 'eq' else abs(left - right) > gap
                plans = []
                self.assertEqual(engine.solve(p, time.monotonic_ns() + 2_000_000_000, plans.append),
                                 'FEASIBLE' if expected else 'INFEASIBLE')
                self.assertEqual(plans, [[left, right]] if expected else [])

    def test_discrete_domains_self_and_empty(self):
        for p, expected in ((case([[200, 100, 450], [350]], [[0, 1, 'eq', 250]]), {(100, 350)}),
                            (case([[7]], [[0, 0, 'eq', 0]]), {(7,)}),
                            (case([[7]], [[0, 0, 'gt', 0]]), set()),
                            (case([[7]], [[0, 0, 'eq', 1]]), set()),
                            (case([[]], []), set())):
            plans = []
            result = engine.solve(p, time.monotonic_ns() + 2_000_000_000, plans.append)
            self.assertEqual(result, 'FEASIBLE' if expected else 'INFEASIBLE')
            if expected:
                self.assertEqual(len(plans), 1)
                self.assertIn(tuple(plans[0]), expected)
            else:
                self.assertEqual(plans, [])

    def test_expired_and_stalled_runtime(self):
        plans = []
        self.assertEqual(engine.solve(engine.WARMUP, time.monotonic_ns() - 1, plans.append), 'UNKNOWN')
        self.assertTrue(engine.is_running())
        pid = engine._process.pid
        os.kill(pid, signal.SIGSTOP)
        self.assertEqual(engine.solve(engine.WARMUP, time.monotonic_ns() + 50_000_000, plans.append), 'UNKNOWN')
        self.assertFalse(engine.is_running())
        with self.assertRaises(ProcessLookupError):
            os.kill(pid, 0)
        self.assertEqual(plans, [])
        self.assertNotEqual(engine.start()['pid'], pid)
        self.assertEqual(engine.warmup()['warmup_status'], 'FEASIBLE')

    def test_abrupt_python_termination_kills_jvm(self):
        script = ('from experiments.frequency_choco import engine\n'
                  'from time import sleep\n'
                  'engine.prepare(); print(engine.start()["pid"], flush=True); sleep(30)')
        proc = subprocess.Popen([sys.executable, '-c', script], stdout=subprocess.PIPE, text=True)
        try:
            pid = int(proc.stdout.readline())
            os.kill(pid, signal.SIGSTOP)  # A stopped JVM cannot poll, read EOF or run Java cleanup.
            proc.kill()
            proc.wait(timeout=2)
            stop = time.monotonic() + 2
            while time.monotonic() < stop:
                try:
                    state = Path(f'/proc/{pid}/stat').read_text().split(') ')[1][0]
                except FileNotFoundError:
                    return
                if state in ('Z', 'X'):
                    return
                time.sleep(0.005)
            self.fail('Stopped JVM remained live after its Python parent was killed')
        finally:
            proc.kill()
            proc.wait()
            proc.stdout.close()
