"""Bounded, complete-frame zstd and hash-chain verification before replay admission."""
import hashlib
import json
import random
import time
from pathlib import Path

from feeds.l2g_collector import canonical

MAX_LINE=2*1024*1024


def load_segment(path,deadline=None,max_snapshots=96):
    import zstandard
    if type(max_snapshots) is not int or not 1<=max_snapshots<=96:raise ValueError('bounded snapshot sample required')
    # The pinned C backend passes this value to ZSTD_DCtx_setMaxWindowSize in bytes.
    # Its prose documentation says KiB; the regression test checks actual behavior.
    reader=zstandard.ZstdDecompressor(max_window_size=64*1024*1024).decompressobj()
    head='0'*64;count=0;buffer=bytearray();digest=hashlib.sha256();snapshots=[];seen=0
    rng=random.Random(0x48583150)
    with Path(path).open('rb',buffering=4*1024*1024) as source:
        # Tiny compressed inputs bound expansion from RLE blocks; filesystem reads remain buffered.
        for block in iter(lambda:source.read(64),b''):
            if deadline is not None and time.monotonic()>=deadline:raise TimeoutError('replay verification budget')
            if reader.eof:raise ValueError('trailing or concatenated zstd frame')
            digest.update(block)
            try:buffer.extend(reader.decompress(block))
            except zstandard.ZstdError as exc:raise ValueError('invalid or excessive-window zstd frame') from exc
            if reader.unused_data:raise ValueError('trailing zstd bytes')
            while True:
                pos=buffer.find(b'\n')
                if pos<0:break
                if pos>MAX_LINE:raise ValueError('oversized replay record')
                raw=bytes(buffer[:pos]);del buffer[:pos+1]
                row=json.loads(raw)
                claimed=row.pop('sha256')
                if row.get('previous')!=head or hashlib.sha256(canonical(row)).hexdigest()!=claimed:
                    raise ValueError('replay chain mismatch')
                head=claimed;count+=1;event=row['event']
                if event.get('source')=='scanner' and event.get('kind')=='scenario_only':
                    seen+=1
                    sample={'event':event,'record_sha256':head,'record_index':count}
                    if len(snapshots)<max_snapshots:snapshots.append(sample)
                    else:
                        k=rng.randrange(seen)
                        if k<max_snapshots:snapshots[k]=sample
            if len(buffer)>MAX_LINE:raise ValueError('oversized replay line')
    if not reader.eof or buffer:raise ValueError('truncated frame or record')
    return {'sha256':digest.hexdigest(),'head':head,'records':count,'scanner_records':seen,
            'snapshots':snapshots,'complete_frame':True}
