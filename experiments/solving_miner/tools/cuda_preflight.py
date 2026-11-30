"""Read-only CUDA 12.9/sm_61 build preflight; never admits or executes a GPU job."""
import argparse
import json
import re
import shutil
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from mission_lab_bridge.runtime import bounded_process, atomic_json


def validate(nvcc_version,gpu_codes,host_gcc):
    release=re.search(r'release\s+(\d+)\.(\d+)',nvcc_version)
    if not release or tuple(map(int,release.groups()))!=(12,9):
        raise ValueError('This experimental recipe requires CUDA 12.9; CUDA 13 removed Pascal compilation.')
    if 'sm_61' not in gpu_codes.split():raise ValueError('nvcc cannot emit sm_61')
    compiler=re.fullmatch(r'(\d+)(?:\.\d+)*',host_gcc.strip())
    if not compiler or not 6<=int(compiler[1])<=14:raise ValueError('CUDA 12.9 requires a supported GCC host compiler (6 through 14)')
    return {'cuda_release':'12.9','gpu_arch':'sm_61','host_gcc':host_gcc.strip(),
            'compiler_checks_passed':True,'gpu_runtime_admitted':False,
            'native_ubuntu_2604_vendor_qualified':False}


def inspect(nvcc='nvcc',host_cxx='g++-13'):
    compiler=shutil.which(nvcc);host=shutil.which(host_cxx)
    if not compiler or not host:raise FileNotFoundError('Existing CUDA 12.9 nvcc and supported host C++ compiler are required; nothing was installed.')
    def output(argv):return bounded_process(argv,5)[0].decode()
    return {**validate(output([compiler,'--version']),output([compiler,'--list-gpu-code']),
                       output([host,'-dumpfullversion','-dumpversion'])),
            'nvcc':compiler,'host_cxx':host,
            'qualification_required':['compile and inspect sm_61 device code','paired hardware benchmark with CPU oracle',
                                      'allocation failure and cleanup tests','deadline and reset tests']}


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--nvcc',default='nvcc');p.add_argument('--host-cxx',default='g++-13')
    a=p.parse_args()
    try:result={'status':'build_toolchain_checked',**inspect(a.nvcc,a.host_cxx)}
    except (ValueError,RuntimeError,OSError) as exc:
        result={'status':'unavailable_or_rejected','reason':str(exc),'gpu_runtime_admitted':False}
    atomic_json(ROOT/'results/cuda_preflight.json',result);print(json.dumps(result,sort_keys=True))
    return 0 if result.get('compiler_checks_passed') else 2


if __name__=='__main__':raise SystemExit(main())
