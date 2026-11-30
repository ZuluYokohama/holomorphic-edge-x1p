"""Read-only loopback receipt viewer. Never exposes private journals or source files."""
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import secrets
import sys
import time
import fcntl
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from mission_lab_bridge.runtime import atomic_json
TOKEN=secrets.token_hex(24)
class Handler(BaseHTTPRequestHandler):
    def local_request(self):
        if self.headers.get('Host') not in {'127.0.0.1:8768','localhost:8768'}:
            self.send_error(403);return False
        origin=self.headers.get('Origin')
        if origin and origin not in {'http://127.0.0.1:8768','http://localhost:8768'}:
            self.send_error(403);return False
        return True
    def do_GET(self):
        if not self.local_request():return
        if self.path=='/status':
            from mission_lab_bridge.runtime import control_state
            path=ROOT/'.private/budget.json'
            state=json.loads(path.read_text()) if path.exists() else {'spent_ns':0}
            active=False
            with (ROOT/'.private/budget.lock').open('a+') as lock:
                try:fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
                except BlockingIOError:active=True
            data=json.dumps({'remaining_seconds':max(0,(7_200_000_000_000-state['spent_ns']-state.get('reservation_ns',0))/1e9),
                             'active':active,'control':control_state()}).encode()
            self.send_response(200);self.send_header('Content-Type','application/json');self.send_header('Cache-Control','no-store')
            self.send_header('Content-Length',str(len(data)));self.end_headers();self.wfile.write(data);return
        allowed={'/':ROOT/'studio/index.html',
                 '/results/qualification/ablation_summary.json':ROOT/'results/qualification/ablation_summary.json',
                 '/results/control_execution_graph.json':ROOT/'results/control_execution_graph.json',
                 '/results/gpu_hardware.json':ROOT/'results/gpu_hardware.json',
                 '/results/gpu_performance.json':ROOT/'results/gpu_performance.json',
                 '/results/nightly/latest.json':ROOT/'results/nightly/latest.json'}
        path=allowed.get(self.path)
        if path is None or not path.is_file():self.send_error(404);return
        data=path.read_bytes()
        if path.suffix=='.html':data=data.replace(b'CONTROL_TOKEN',TOKEN.encode())
        self.send_response(200)
        self.send_header('Content-Type','text/html; charset=utf-8' if path.suffix=='.html' else 'application/json')
        self.send_header('Content-Length',str(len(data)));self.send_header('Cache-Control','no-store')
        self.send_header('X-Content-Type-Options','nosniff');self.end_headers();self.wfile.write(data)
    def do_POST(self):
        if not self.local_request():return
        state=self.path.removeprefix('/control/')
        if self.headers.get('X-Control-Token')!=TOKEN or state not in {'pause','resume','cancel'}:
            self.send_error(403);return
        atomic_json(ROOT/'.private/control.json',{'state':state,'time_ns':time.time_ns()})
        self.send_response(204);self.end_headers()
    def log_message(self,*args):pass

if __name__=='__main__':HTTPServer(('127.0.0.1',8768),Handler).serve_forever()
