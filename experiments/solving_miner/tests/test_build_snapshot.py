import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT=Path(__file__).resolve().parents[1]


class BuildSnapshotTests(unittest.TestCase):
    def test_source_change_during_build_cannot_receive_admission(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp)
            for folder in ('tools','mission_lab_bridge','src','build/portable'):(root/folder).mkdir(parents=True,exist_ok=True)
            for name in ('runtime.py','build_identity.py','admission.py'):
                shutil.copy2(ROOT/'mission_lab_bridge'/name,root/'mission_lab_bridge'/name)
            (root/'mission_lab_bridge/__init__.py').write_text('')
            shutil.copy2(ROOT/'tools/budget_exec.py',root/'tools/budget_exec.py')
            (root/'Makefile').write_text('fixture');(root/'src/test.c').write_text('before')
            command="from pathlib import Path;Path('src/test.c').write_text('after');Path('build/portable/build_identity.json').write_text('{}')"
            r=subprocess.run([sys.executable,str(root/'tools/budget_exec.py'),'--seconds','5','--',sys.executable,'-c',command,'build-inner'],cwd=root,capture_output=True,text=True,timeout=8)
            self.assertNotEqual(r.returncode,0)
            self.assertIn('source changed during build/check',r.stderr)
            self.assertFalse((root/'build/portable/build_identity.json').exists())
            self.assertEqual((root/'src/test.c').read_text(),'after')
