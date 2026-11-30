import hashlib
import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

from feeds.l2g_collector import canonical, Collector
from feeds.replay import load_segment
from feeds.snapshot import SnapshotAssembler
from tools.evolve import evaluate, split_cases


def segment(path,events,truncate=0,tail=b''):
    import zstandard
    head='0'*64;lines=[]
    for event in events:
        record={'previous':head,'event':event}
        head=hashlib.sha256(canonical(record)).hexdigest()
        lines.append(canonical({**record,'sha256':head})+b'\n')
    raw=zstandard.ZstdCompressor().compress(b''.join(lines))
    path.write_bytes((raw[:-truncate] if truncate else raw)+tail)


async def fake_arm(engine,cases,seed,deadline):
    # Mock timings exercise orchestration only; never benchmark evidence.
    ns=200 if engine=='cdcl' else 100
    return {'engine':engine,'samples':[{'id':c['id'],'wall_ns':ns,'c_ns':ns,
            'minimum_cents':0,'certified':True} for c in cases],
            'cold_ns':ns,'charged_ns':ns,'startup_ns':1}


def data_fixture():
    return {'cases':[{'id':str(i),'values':[i+1.]*12,'expected':{},'receive_ns':i} for i in range(6)],
            'segments':[],'live_observations_only':False}


class ReplayTests(unittest.TestCase):
    def test_complete_frame_required(self):
        with tempfile.TemporaryDirectory() as temp:
            p=Path(temp)/'segment.zst';events=[{'source':'test','kind':'sample'}]
            segment(p,events)
            self.assertEqual(load_segment(p)['records'],1)
            segment(p,events,truncate=1)
            with self.assertRaises(ValueError):load_segment(p)
            segment(p,events,tail=b'junk')
            with self.assertRaises(ValueError):load_segment(p)

    def test_corrupt_chain_and_record_bounds(self):
        import zstandard
        with tempfile.TemporaryDirectory() as temp:
            p=Path(temp)/'segment.zst'
            p.write_bytes(zstandard.ZstdCompressor().compress(canonical({'previous':'0'*64,'event':{},'sha256':'f'*64})+b'\n'))
            with self.assertRaises(ValueError):load_segment(p)
            p.write_bytes(zstandard.ZstdCompressor().compress(b'x'*(2*1024*1024+1)))
            with self.assertRaises(ValueError):load_segment(p)
            with self.assertRaises(TimeoutError):load_segment(p,deadline=time.monotonic()-1)

    def test_split_is_disjoint_and_predeclared(self):
        groups=split_cases(data_fixture()['cases'])
        dev={c['id'] for g in groups if g['stage']=='development' for c in g['cases']}
        hold={c['id'] for g in groups if g['stage']=='holdout' for c in g['cases']}
        self.assertFalse(dev&hold);self.assertEqual(len(groups),6)
        with self.assertRaises(ValueError):split_cases(data_fixture()['cases'][:5])

    def test_overflow_invalidates_join_and_queue(self):
        class Full:
            def push(self,value):return False
        assembler=SnapshotAssembler({})
        assembler.fresh['coinbase']=(1,1)
        collector=Collector(ring=Full(),assembler=assembler)
        collector.snapshots.put_nowait({'stale':True})
        with self.assertRaises(BufferError):collector.emit('coinbase','wire',{})
        self.assertFalse(assembler.fresh);self.assertTrue(collector.snapshots.empty())
        self.assertEqual(collector.snapshots._unfinished_tasks,0)


class EvolutionTests(unittest.IsolatedAsyncioTestCase):
    async def test_fixture_never_promotes_and_resume_reuses_arms(self):
        with tempfile.TemporaryDirectory() as temp:
            with patch('tools.evolve.arm',side_effect=fake_arm) as arm:
                first=await evaluate(data_fixture(),time.monotonic()+10,rounds=2,fixture=True,out=Path(temp))
                self.assertEqual(arm.call_count,24)
            self.assertEqual(len(first['groups']),6);self.assertFalse(first['promoted'])
            with patch('tools.evolve.arm',side_effect=AssertionError('completed arm repeated')):
                again=await evaluate(data_fixture(),time.monotonic()+10,rounds=2,fixture=True,out=Path(temp))
            self.assertEqual(first,again)
            receipt=next((Path(temp)/first['campaign']).glob('*-cdcl.json'))
            value=json.loads(receipt.read_text());value['charged_ns']+=1;receipt.write_text(json.dumps(value))
            with self.assertRaises(ValueError):
                await evaluate(data_fixture(),time.monotonic()+10,rounds=2,fixture=True,out=Path(temp))

    async def test_dev_failure_never_opens_holdout(self):
        async def slow(engine,cases,seed,deadline):
            value=await fake_arm(engine,cases,seed,deadline)
            if engine=='enumerate':value['charged_ns']=1000
            return value
        with tempfile.TemporaryDirectory() as temp:
            with patch('tools.evolve.arm',side_effect=slow):
                value=await evaluate(data_fixture(),time.monotonic()+10,rounds=1,fixture=True,out=Path(temp))
            self.assertEqual(len(value['groups']),1)
            self.assertFalse((Path(temp)/'holdout-history.json').exists())

    async def test_changed_source_cannot_reuse_holdout(self):
        with tempfile.TemporaryDirectory() as temp:
            with patch('tools.evolve.arm',side_effect=fake_arm):
                await evaluate(data_fixture(),time.monotonic()+10,rounds=1,fixture=True,out=Path(temp))
                with patch('tools.evolve.pipeline_digest',return_value='different'):
                    with self.assertRaises(ValueError):
                        await evaluate(data_fixture(),time.monotonic()+10,rounds=1,fixture=True,out=Path(temp))


if __name__=='__main__':unittest.main()
