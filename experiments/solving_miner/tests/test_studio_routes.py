from http.server import HTTPServer
import json
from pathlib import Path
import tempfile
import threading
import unittest
import urllib.request
import urllib.error
from unittest.mock import patch
from tools import serve_studio


class StudioRouteTests(unittest.TestCase):
    def test_gpu_receipts_are_allowlisted_and_private_paths_refused(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);(root/'results').mkdir()
            (root/'results/gpu_hardware.json').write_text('{"production_gpu_admitted":false}')
            with patch.object(serve_studio,'ROOT',root):
                server=HTTPServer(('127.0.0.1',0),serve_studio.Handler)
                thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
                base='http://127.0.0.1:'+str(server.server_address[1])
                try:
                    req=urllib.request.Request(base+'/results/gpu_hardware.json',headers={'Host':'127.0.0.1:8768'})
                    with urllib.request.urlopen(req,timeout=2) as response:
                        self.assertFalse(json.load(response)['production_gpu_admitted'])
                    for path,host,code in [('/.private/evidence.key','127.0.0.1:8768',404),('/results/gpu_hardware.json','untrusted.example',403)]:
                        with self.assertRaises(urllib.error.HTTPError) as failure:
                            urllib.request.urlopen(urllib.request.Request(base+path,headers={'Host':host}),timeout=2)
                        self.assertEqual(failure.exception.code,code)
                finally:server.shutdown();server.server_close();thread.join(timeout=2)
