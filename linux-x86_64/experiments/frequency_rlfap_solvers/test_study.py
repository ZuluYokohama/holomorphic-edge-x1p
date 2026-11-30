import json
import os
import select
import signal
import unittest
from unittest.mock import patch

from . import study


class StubPipe:
    def __init__(self, messages):
        self.messages = list(messages)
        self.sent = None

    def send_bytes(self, packet):
        self.sent = json.loads(packet)

    def poll(self, timeout):
        return bool(self.messages)

    def recv_bytes(self):
        return study.canonical(self.messages.pop(0))


class ScoreOracle:
    def verify(self, plan):
        if plan!=[1]:
            raise ValueError("Rejected")
        return 0


class RunnerTests(unittest.TestCase):
    def test_outer_watchdog_replaces_unresponsive_worker_and_jvm(self):
        service = study.Service("choco")
        previous_fd = os.dup(service.jvm_fd)
        try:
            old = service.starts[-1]["jvm"]["pid"]
            os.kill(service.process.pid,signal.SIGSTOP)
            case = {"id":"synthetic","domains":[[1]],"rules":[],"prior":[1],"max_retunes":1}
            row = service.trial(case,ScoreOracle(),70_000_000)
            self.assertIsNone(row["plan"])
            self.assertTrue(row["worker_restarted"])
            self.assertNotEqual(old,service.starts[-1]["jvm"]["pid"])
            poll = select.poll()
            poll.register(previous_fd,select.POLLIN)
            self.assertTrue(poll.poll(100))
            recovered = service.trial(case,ScoreOracle(),2_000_000_000)
            self.assertTrue(study.timely(recovered))
        finally:
            os.close(previous_fd)
            service.close()

    def test_arena_limit_excludes_adapter_buffers(self):
        limit = 64*1024*1024
        metrics = {"arena_used_bytes":4096,"arena_limit_bytes":limit-240900,
                   "workspace_limit_bytes":limit,"ffi_buffer_bytes":240900}
        self.assertTrue(study.valid_native_metrics(metrics))
        self.assertFalse(study.valid_native_metrics({**metrics,"ffi_buffer_bytes":240901}))

    def test_timed_wire_contains_only_schema_and_source_verified_plan(self):
        case = {"id":"Rlfap-scen-01","domains":[[1]],"prior":[1],"max_retunes":1,"rules":[],
                "witness":"concealed","status":"witnessed","source":"concealed"}
        service = object.__new__(study.Service)
        service.arm = "cp_sat"
        service.pipe = StubPipe([{"kind":"candidate","plan":[1]},{"kind":"done","status":"PROPOSED","metrics":None}])
        row = service.trial(case,ScoreOracle(),2_000_000_000)
        self.assertEqual(set(service.pipe.sent["case"]),study.FIELDS)
        self.assertEqual(row["score"],0)
        self.assertTrue(study.timely(row))
        self.assertLessEqual(row["first_candidate_ns"],row["normalized_end_ns"])
        self.assertLessEqual(row["normalized_end_ns"],row["verified_ns"])
        self.assertEqual(row["status"],"PROPOSED")
        self.assertFalse(row["worker_restarted"])

    def test_watchdog_rearms_and_a_source_rejection_is_retained(self):
        case = {"id":"Rlfap-scen-01","domains":[[1,2]],"prior":[1],"max_retunes":1,"rules":[]}
        service = object.__new__(study.Service)
        service.arm = "sat_order"
        service.pipe = StubPipe([{"kind":"candidate","plan":[2]}])
        with patch.object(service,"close") as close, patch.object(service,"start") as start:
            row = service.trial(case,ScoreOracle(),2_000_000_000)
        self.assertIsNone(row["plan"])
        self.assertEqual(row["invalid"]["plan"],[2])
        self.assertTrue(row["worker_restarted"])
        close.assert_called_once()
        start.assert_called_once()

    def test_all_admitted_and_baseline_union_remain_in_gate(self):
        def row(key,arm,t):
            return {"case_id":key,"arm":arm,"status":"PROPOSED" if t else "UNKNOWN",
                    "plan":[1] if t else None,"budget_ns":200,"returned_ns":t or 200,
                    "invalid":None,"error":None}
        rows = [row(k,arm,t) for k in ("Rlfap-scen-01","Rlfap-scen-02") for arm,t in
                (("native",30),("cp_sat",100),("sat_order",70),("choco",50))]
        self.assertTrue(study.summary(rows)["candidate_meets_run_gate"])
        rows[0] = row("Rlfap-scen-01","native",None)
        self.assertFalse(study.summary(rows)["candidate_meets_run_gate"])
        self.assertEqual(study.summary(rows)["arms"]["native"]["p95_ns"],200)
        self.assertEqual(study.summary(rows)["baseline_cases_missed_by_native"],["Rlfap-scen-01"])
        rows[0]=row("Rlfap-scen-01","native",30)
        rows[1]["status"]="INFEASIBLE"
        self.assertFalse(study.summary(rows)["candidate_meets_run_gate"])
        self.assertFalse(study.verdict("development",[True,True])["qualified_on_confirmation"])


if __name__=="__main__":
    unittest.main()
