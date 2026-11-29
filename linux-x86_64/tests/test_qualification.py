"""Regression checks for study identity, interrupted appends and witness credit."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from jovin import qualification as q
from jovin.evidence import LedgerChain, anchored_append, recover_append
from jovin.oversight import save
from tools import run_gate3 as study


class QualificationTests(unittest.TestCase):
    def test_schedule(self):
        cases = q.read(study.MANIFEST)["cases"]
        jobs = study.schedule(cases)
        self.assertEqual(len(jobs), 768)
        self.assertEqual([j["slot"] for j in jobs], list(range(1,769)))
        self.assertEqual(len({(j["case"],j["arm"],j["budget_ms"]) for j in jobs}),768)
        for case in cases:
            self.assertEqual({j["seed"] for j in jobs if j["case"]==case["id"]},{str(case["seed"])})

    def test_missing_and_altered_witness(self):
        fixture = q.ROOT/"fixtures/gate0-wide.wcnf"
        with tempfile.TemporaryDirectory() as temp:
            path=Path(temp)/"missing"
            with self.assertRaisesRegex(ValueError,"Missing claimed"):
                q.verify_witness(fixture,path,6)
            path.write_text("o 6\ns SATISFIABLE\nv 111\n")
            with self.assertRaisesRegex(ValueError,"Independent witness"):
                q.verify_witness(fixture,path,6)

    def test_journal_crash_recovery(self):
        with tempfile.TemporaryDirectory() as temp:
            d=Path(temp)
            path,anchor=d/"journal",d/"head.json"
            ledger=LedgerChain(path,b"x"*32)
            with patch("jovin.evidence.recover_append",side_effect=OSError("power loss")):
                with self.assertRaises(OSError):
                    anchored_append(ledger,"study",{"slot":1},anchor)
            line=bytes.fromhex(q.read(anchor.with_suffix(".pending"))["line"])
            path.write_bytes(line[:13])
            recover_append(path,anchor)
            self.assertEqual(path.read_bytes(),line)
            self.assertTrue(LedgerChain(path,b"x"*32).verify_all()[0])
            self.assertEqual(q.read(anchor)["sequence"],1)

    def test_reject_capture_edit_and_duplicate_commit(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp)/"research"
            state=Path(temp)/"state"
            state.mkdir()
            (state/"key").write_bytes(b"x"*32)
            with patch.object(study,"context",return_value=("test-study",state)):
                out=root/"gate3"
                out.mkdir(parents=True)
                jobs=study.schedule(q.read(study.MANIFEST)["cases"])
                save(out/"study.json",{"jobs":jobs,"calibration":{}})
                ledger,tag,state=study.trial_ledger(out)
                def record(kind,**fields):
                    study.record(out,ledger,tag,state,{"kind":kind,**fields})
                record("freeze",study=q.sha256_file(out/"study.json"))
                record("started",slot=1,attempt=1)
                d=out/"trials/001-01"
                cap=d/"capture.json"
                save(cap,{"job":jobs[0],"result":{"passed":True},"evidence":{}})
                digest=q.sha256_file(cap)
                record("committed",slot=1,attempt=1,capture=digest)
                self.assertEqual(len(study.reconcile(out)[5]),1)
                original=cap.read_bytes()
                cap.write_bytes(original+b" ")
                with self.assertRaisesRegex(ValueError,"Altered capture"):
                    study.reconcile(out)
                cap.write_bytes(original)
                record("committed",slot=1,attempt=1,capture=digest)
                with self.assertRaisesRegex(ValueError,"Duplicate"):
                    study.reconcile(out)


if __name__ == "__main__":
    unittest.main()
