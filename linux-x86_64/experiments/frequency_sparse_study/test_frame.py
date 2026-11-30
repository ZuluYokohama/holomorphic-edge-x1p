"""Exercise the service stream, bounded native buffer and cached DFS on synthetic cases."""
import ctypes as ct
from itertools import product
import multiprocessing as mp
import os
from pathlib import Path
from random import Random
import signal
import socket
import struct
from tempfile import TemporaryDirectory
from time import monotonic_ns as clock
from unittest.mock import patch
import unittest
from . import study as s
from .frame_transport import RequestReader,RequestWire,MAX_FRAME

def deadline(): return clock()+2_000_000_000


class FrameServiceTests(unittest.TestCase):
    def test_stall_then_restart_preserves_actual_return_and_next_warm_request(self):
        service=s.Service('intersection')
        c,oracle=s.synthetic()
        with TemporaryDirectory() as tmp:
            private=s.base.PrivateWitnesses(Path(tmp)/'witnesses')
            try:
                service.wire.socket.setsockopt(socket.SOL_SOCKET,socket.SO_SNDBUF,2048)
                old=service.process.pid
                os.kill(old,signal.SIGSTOP)
                big={**c,'forbidden':c['forbidden']*22000}
                start=clock()
                reply=service.trial(big,oracle,150_000_000,start)
                reply.row['returned_ns']=clock()-start
                self.assertEqual(reply.row['status'],'DELIVERY_TIMEOUT')
                self.assertIsNone(reply.row['request_sent_ns'])
                self.assertIsNotNone(reply.row['payload_sha256'])
                sntime=reply.row['returned_ns']
                service.settle(reply,private)
                self.assertTrue(reply.row['worker_restarted'])
                self.assertNotEqual(service.process.pid,old)
                self.assertEqual(sntime,reply.row['returned_ns'])
                start=clock()
                reply=service.trial(c,oracle,2_000_000_000,start)
                reply.row['returned_ns']=clock()-start
                service.settle(reply,private)
                self.assertTrue(s.base.timely(reply.row))
                self.assertEqual(reply.row['score'],1)
            finally:
                service.close()

    def test_sibling_cache_hits_restore_the_parent_scores(self):
        e=s.engine;e.prepare()
        q=dict(stations=list(range(4)),domains=[[0,1,2] for i in range(4)],prior=[-8]*4,max_retunes=4,
               forbidden=[[u,a,v,a] for u in range(4) for v in range(u) for a in range(3)])
        frame=s.codec.encode(q,deadline())
        before=[]
        for cached in (False,True):
            self.assertEqual(e.solve_frame(frame,deadline(),self.fail,cache_lcv=cached),'INFEASIBLE')
            before.append(e.last_metrics())
        self.assertGreater(before[1]['lcv_cache_reads'],0)
        self.assertLess(before[1]['lcv_neighbor_counts'],before[0]['lcv_neighbor_counts'])
        for key in ('decisions','arc_revisions','forced_keeps','floor_failures'):
            self.assertEqual(before[0][key],before[1][key])

    def test_reader_rejects_bad_size_control_and_incomplete_body(self):
        for raw, expected in ((struct.pack('!I',MAX_FRAME+9),ValueError),
                              (struct.pack('!I',4)+b'nope',ValueError),
                              (struct.pack('!IQ',1024,clock()+20_000_000)+b'partial',TimeoutError)):
            a,b=mp.Pipe()
            writer=socket.socket(fileno=os.dup(a.fileno()))
            reader=RequestReader(b)
            try:
                writer.sendall(raw)
                with self.assertRaises(expected): reader.receive()
            finally:
                reader.close();writer.close();a.close();b.close()

    def test_original_memory_is_ffi_backing_and_cache_preserves_search(self):
        e=s.engine
        e.prepare()
        rng=Random(169849)
        checked=0
        for _ in range(140):
            n=rng.randint(2,5);ds=[rng.sample([-9,-3,0,5,77],3) for i in range(n)]
            q=dict(stations=list(range(n)),domains=ds,prior=[rng.choice([-9,-3,0,5,77]) for _ in ds],
                   forbidden=[[u,rng.choice(ds[u]),v,rng.choice(ds[v])] for u,v in
                              [(rng.randrange(n),rng.randrange(n)) for _ in range(rng.randrange(30))]],
                   max_retunes=rng.randrange(-1,n+1))
            body=s.codec.encode(q,deadline())
            base_address=ct.addressof(ct.c_char.from_buffer(body))
            view=s.codec.decode(body,deadline())
            outcomes=[]
            for mode in e.MODES:
                probes=[]
                variants=[]
                for cached in (False,True):
                    for typed in (False,True):
                        plans=[]
                        flags=e.build_flags()
                        real=e._libraries[flags]
                        class Capture:
                            def sparse_frequency_solve(self,*args):
                                if typed:
                                    for i,offset in ((1,view.offsets_at),(2,view.labels_at),(4,view.prior_at),(5,view.forbidden_at)):
                                        assert ct.addressof(args[i])==base_address+offset
                                return real.sparse_frequency_solve(*args)
                        with patch.dict(e._libraries,{flags:Capture()}):
                            st=(e.solve_frame if typed else e.solve)(body if typed else q,deadline(),plans.append,mode=mode,cache_lcv=cached)
                        m=e.last_metrics()
                        variants.append((st,plans,m['decisions'],m['arc_revisions'],m['forced_keeps'],m['floor_failures']))
                        if typed: self.assertEqual(m['ffi_buffer_bytes'],len(body)+4*n)
                        self.assertLessEqual(m['arena_used_bytes']+m['ffi_buffer_bytes'],m['workspace_limit_bytes'])
                    probes.append(m['lcv_cache_reads'])
                self.assertEqual(probes[0],0)
                self.assertTrue(all(x==variants[0] for x in variants))
                outcomes.append(variants[0])
            self.assertEqual(*outcomes)
            checked+=1
        self.assertEqual(checked,140)
        c,_=s.synthetic();raw=s.codec.encode(e.solver_input(c),deadline())
        self.assertEqual(e.solve_frame(raw,deadline(),self.fail,arena_limit_bytes=len(raw)),'RESOURCE_LIMIT')
        raw[0]=0
        self.assertEqual(e.solve_frame(raw,deadline(),self.fail),'INVALID')


if __name__=='__main__': unittest.main()
