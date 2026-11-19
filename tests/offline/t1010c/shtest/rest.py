"""偽の LM Studio の /api/v0/models (読み込み済みのモデルは $FAKE_STATE のファイル。偽の lms.exe が書き換える)。
127.0.0.1 の空いている番号で待ち、その番号を引数のファイルに書く:  python rest.py <番号を書くファイル>"""
import json, os, sys
from http.server import BaseHTTPRequestHandler, HTTPServer
S = os.environ["FAKE_STATE"]
ROWS = [("google/gemma-2-9b", []), ("qwen2.5-7b-instruct-1m", ["tool_use"]), ("text-embedding-nomic-embed-text-v1.5", None)]
class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def do_GET(self):
        loaded = set(open(S).read().split())
        data = [{"id": i, "type": "embeddings" if c is None else "llm", "state": "loaded" if i in loaded else "not-loaded",
                 **({"capabilities": c} if c else {})} for i, c in ROWS]
        b = json.dumps({"data": data}).encode()
        self.send_response(200); self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)
srv = HTTPServer(("127.0.0.1", 0), H)
tmp = sys.argv[1] + ".tmp"
with open(tmp, "w") as f:
    f.write(str(srv.server_address[1]))
os.replace(tmp, sys.argv[1])
srv.serve_forever()
