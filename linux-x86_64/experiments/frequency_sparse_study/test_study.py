from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from types import SimpleNamespace

from . import study


class CallerTests(unittest.TestCase):
    def test_quarter_threshold_uses_fastest_control_and_every_matched_cost(self):
        from copy import deepcopy
        proto=dict(primary=1,verified=1,negative_statuses={'INFEASIBLE':1},errors=0,invalid=0,
                   false_infeasible=0,false_feasible=0,verified_retunes={'item':2},p95_ns=100)
        data={arm:deepcopy(proto) for arm in study.ARMS}
        data['intersection']['p95_ns']=75
        self.assertTrue(study.engineering_threshold(data,1)['engineering_target_met'])
        data['support']['p95_ns']=99
        self.assertFalse(study.engineering_threshold(data,1)['engineering_target_met'])
        data['support']['p95_ns']=100
        data['sat_pb']['verified_retunes']['item']=1
        self.assertFalse(study.engineering_threshold(data,1)['engineering_target_met'])

    def test_full_synthetic_service_all_four_arms(self):
        c,o=study.synthetic()
        pos=SimpleNamespace(positive=True,verify=o.verify)
        neg=SimpleNamespace(positive=False,verify=lambda p: (_ for _ in ()).throw(ValueError('Impossible cap')))
        cases={'toy-ok':({**c,'id':'toy-ok'},pos),'toy-no':({**c,'id':'toy-no','max_retunes':0},neg)}
        with TemporaryDirectory() as t:
            d=Path(t)
            private=study.base.PrivateWitnesses(d/'witnesses')
            out=d/'public'
            study.run(out,d/'data',private,cases=cases)
            for n in (1,2):
                run=study.read(out/f'run-{n}.json')
                for a in study.ARMS:
                    self.assertEqual(run['summary'][a]['verified_retunes'],{'toy-ok':1})
                    self.assertEqual(run['summary'][a]['negative_statuses'],{'INFEASIBLE':1})
                for r in run['rows']:
                    self.assertNotIn('id',study.engine.solver_input(cases[r['case_id']][0]))
                    self.assertNotIn('plan',r)
