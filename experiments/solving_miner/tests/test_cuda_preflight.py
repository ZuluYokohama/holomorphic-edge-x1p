import unittest
from pathlib import Path
import shutil
import tempfile
from unittest.mock import patch
from tools.cuda_preflight import validate,inspect


class CudaPreflightTests(unittest.TestCase):
    def test_cxx_headers_keep_c_linkage(self):
        from tools.cuda_preflight import ROOT
        from mission_lab_bridge.runtime import bounded_process
        compiler=shutil.which('g++-13')
        if not compiler:self.skipTest('existing C++ compiler unavailable')
        with tempfile.TemporaryDirectory(dir='/dev/shm') as temp:
            source=Path(temp)/'abi.cpp';obj=Path(temp)/'abi.o'
            source.write_text('''#include "hx1p_gpu_offer.h"
bool abi(hx1p_arena_t *a,const hx1p_wcnf_t *f,const int8_t *m,hx1p_u128_t *c,hx1p_offer_plan_t *p) {
    return hx1p_arena_ok(a) && hx1p_exact_witness(f,m,c) && hx1p_offer_plan(f,p);
}
''')
            bounded_process([compiler,'-std=c++17','-O0','-march=x86-64','-Wall','-Wextra','-Werror',
                             '-I'+str(ROOT/'include'),'-c',str(source),'-o',str(obj)],5)
            names=bounded_process(['nm','-u',str(obj)],2)[0].decode().split()
            self.assertIn('hx1p_arena_ok',names)
            self.assertIn('hx1p_exact_witness',names)
            self.assertIn('hx1p_offer_plan',names)
            self.assertFalse(any(name.startswith('_Z') for name in names))

    def test_supported_compiler_metadata_does_not_admit_runtime(self):
        value=validate('Cuda compilation tools, release 12.9, V12.9.86','sm_50\nsm_61\nsm_75','13.4.0')
        self.assertTrue(value['compiler_checks_passed'])
        self.assertFalse(value['gpu_runtime_admitted'])
        self.assertFalse(value['native_ubuntu_2604_vendor_qualified'])

    def test_pascal_removed_or_wrong_host_rejected(self):
        for release,codes,gcc in [('13.0','sm_75','13.4.0'),('12.8','sm_61','13.4.0'),
                                  ('12.9','sm_610','13.4.0'),('12.9','sm_61','15.2.0'),
                                  ('12.9','sm_61','5.5.0'),('12.9','sm_61','unknown')]:
            with self.subTest(release=release,gcc=gcc):
                with self.assertRaises(ValueError):validate('release '+release,codes,gcc)

    def test_missing_compiler_is_not_installed_or_invoked(self):
        with patch('tools.cuda_preflight.shutil.which',return_value=None),patch('tools.cuda_preflight.bounded_process') as run:
            with self.assertRaises(FileNotFoundError):inspect()
            run.assert_not_called()
