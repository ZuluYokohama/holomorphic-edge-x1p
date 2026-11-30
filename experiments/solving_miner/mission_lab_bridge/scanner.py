"""Pinned, framed C11 scanner session with an independent scenario-table check."""
import asyncio
from decimal import Decimal
import hashlib
import json
import math
import os
import signal
import time

from mission_lab_bridge.build_identity import require_binary
from mission_lab_bridge.runtime import guarded_argv, canonical, process_identity

ENGINES=('cdcl','r4','enumerate')


def verify_result(value):
    if 'error' in value:raise ValueError(value['error'])
    count=value.get('scenario_count')
    values=value.get('scenario_pnl_cents')
    witness=value.get('scenario_witness')
    if count==0:
        if value.get('triggered') or values!=[] or witness!='' or value.get('exact_verified'):
            raise ValueError('invalid quiet result')
        return value
    if count!=16 or not isinstance(values,list) or len(values)!=16 or any(type(x) is not int for x in values):
        raise ValueError('invalid scenario vector')
    if not isinstance(witness,str) or len(witness)!=16 or set(witness)-{'0','1'} or witness.count('1')!=1:
        raise ValueError('one-hot witness failed')
    minimum=min(values)
    if values[witness.index('1')]!=minimum or not value.get('exact_verified'):
        raise ValueError('independent scenario minimum failed')
    if Decimal(str(value['worst_16state_pnl']))!=Decimal(minimum)/100:
        raise ValueError('reported minimum disagrees with exact cents')
    if value.get('triggered') and (minimum < -25000 or Decimal(str(value['expected_pnl']))<65):
        raise ValueError('modeled admission floor failed')
    return value


def semantic_result(value):
    """Compare decisions and all modeled payoffs; minimizer ties may use different witnesses."""
    return {k:value[k] for k in ('triggered','strategy','zcsh_prem_bps','zecx_disloc_bps','sh_zcsh','sh_zecx',
                                  'zec_spot','expected_pnl','worst_16state_pnl','scenario_count','scenario_pnl_cents')}


class ScannerSession:
    def __init__(self,engine='cdcl',repetitions=1,timeout=2):
        if engine not in ENGINES or type(repetitions) is not int or not 1<=repetitions<=1000:
            raise ValueError('invalid scanner policy')
        self.engine=engine;self.repetitions=repetitions;self.timeout=timeout;self.process=None
        self.lock=asyncio.Lock();self.startup_ns=0;self.binary_sha256=None

    async def __aenter__(self):
        binary,self.binary_sha256=require_binary('zec_l2g_scanner')
        require_binary('hx1p_exec_guard')
        started=time.perf_counter_ns()
        self.process=await asyncio.create_subprocess_exec(*guarded_argv([binary,'--stdin-stream',
            '--engine='+self.engine,'--repeat='+str(self.repetitions)],required=True),
            stdin=asyncio.subprocess.PIPE,stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.PIPE,
            start_new_session=True,limit=16384)
        self.startup_ns=time.perf_counter_ns()-started
        return self

    async def evaluate(self,values):
        if not isinstance(values,(list,tuple)) or len(values)!=12 or any(type(x) not in (int,float) or not math.isfinite(x) for x in values):
            raise ValueError('twelve finite numeric observations required')
        payload=(' '.join(format(x,'.17g') for x in values)+'\n').encode()
        if len(payload)>2000:raise ValueError('oversized scanner frame')
        async with self.lock:
            if self.process is None or self.process.returncode is not None:raise RuntimeError('scanner session closed')
            started=time.perf_counter_ns()
            identity=process_identity(self.process.pid)
            self.process.stdin.write(payload)
            await self.process.stdin.drain()
            try:line=await asyncio.wait_for(self.process.stdout.readline(),self.timeout)
            except BaseException:
                await self.close();raise
            if not line:raise RuntimeError('scanner exited without a complete response')
            result=json.loads(line,parse_constant=lambda value: (_ for _ in ()).throw(ValueError('nonfinite JSON')))
            verify_result(result)
            if result.get('engine')!=self.engine or result.get('repetitions')!=self.repetitions:raise ValueError('scanner protocol mismatch')
            result.update(process_wall_ns=time.perf_counter_ns()-started,session_startup_ns=self.startup_ns,
                          binary_sha256=self.binary_sha256,observation_sha256=hashlib.sha256(canonical(values)).hexdigest())
            result.update(identity)
            return result

    async def close(self):
        p=self.process
        if p is None:return
        try:
            if p.returncode is None:
                p.stdin.close()
                try:await asyncio.wait_for(p.wait(),.5)
                except asyncio.TimeoutError:
                    try:os.killpg(p.pid,signal.SIGTERM)
                    except ProcessLookupError:pass
                    try:await asyncio.wait_for(p.wait(),.5)
                    except asyncio.TimeoutError:
                        try:os.killpg(p.pid,signal.SIGKILL)
                        except ProcessLookupError:pass
                        await p.wait()
        finally:self.process=None

    async def __aexit__(self,*args):await self.close()
