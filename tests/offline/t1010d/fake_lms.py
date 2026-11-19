"""★ 2026-10-10 偽の LM Studio (+ 耳 /health・声 /version)。127.0.0.1 の空いている番号で動く (本物の LM Studio・OpenAI は使わない)。
  rows      : /api/v0/models の行 (state を変えると読み込み済みになる)
  v0        : False なら /api/v0/models は 404 (llama-server の形)
  chat      : "ok" / "fail400" (読み込めない) / "fail500" / "hang" (hang_s 秒待ってから返す)、または plan (1 回ごとの順番)
  load_after: hang の時、頼まれたモデルをこの秒数の後に読み込み済みにする (None なら、しない)"""
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class FakeLMS:
    def __init__(self, rows, v0=True, chat="ok", hang_s=0.0, load_after=None, health=200, version=200):
        self.rows, self.v0, self.chat, self.hang_s, self.load_after = rows, v0, chat, hang_s, load_after
        self.health, self.version = health, version
        self.plan, self.calls, self.lock = [], [], threading.Lock()
        me = self

        class H(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *a):
                pass

            def send(self, code, obj=None, raw=None, ctype="application/json"):
                b = raw if raw is not None else json.dumps(obj, ensure_ascii=False).encode()
                try:
                    self.send_response(code)
                    self.send_header("Content-Type", ctype)
                    self.send_header("Content-Length", str(len(b)))
                    self.end_headers()
                    self.wfile.write(b)
                except (BrokenPipeError, ConnectionResetError):
                    pass

            def do_GET(self):
                me.calls.append(("GET", self.path))
                if self.path == "/api/v0/models":
                    return self.send(200, {"data": me.rows}) if me.v0 else self.send(404, {"error": "nf"})
                if self.path == "/v1/models":
                    return self.send(200, {"data": [{"id": r["id"], "object": "model", "owned_by": r.get("owned_by", "o")}
                                                    for r in me.rows]})
                if self.path == "/health":
                    return self.send(me.health, {"ok": me.health == 200})
                if self.path == "/version":
                    return self.send(me.version, raw=b'"0.14.0"')
                self.send(404, {"error": "nf"})

            def do_POST(self):
                n = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(n) or b"{}")
                me.calls.append(("POST", self.path, body.get("model"), bool(body.get("stream"))))
                if self.path != "/v1/chat/completions":
                    return self.send(404, {"error": "nf"})
                with me.lock:
                    mode = me.plan.pop(0) if me.plan else me.chat
                if mode == "fail400":
                    return self.send(400, {"error": "Failed to load model (insufficient system resources)"})
                if mode == "fail500":
                    return self.send(500, {"error": "boom"})
                if mode == "hang":
                    if me.load_after is not None:
                        threading.Timer(me.load_after, me.set_state, (body.get("model"), "loaded")).start()
                    time.sleep(me.hang_s)
                else:
                    me.set_state(body.get("model"), "loaded")
                if body.get("stream"):
                    lines = [json.dumps({"choices": [{"delta": {"content": t}}]}, ensure_ascii=False)
                             for t in ("うん、", "それでいこう。")]
                    raw = "".join(f"data: {x}\n\n" for x in lines) + "data: [DONE]\n\n"
                    return self.send(200, raw=raw.encode(), ctype="text/event-stream")
                self.send(200, {"choices": [{"message": {"content": "は"}}]})

        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.port = self.srv.server_address[1]
        self.url = f"http://127.0.0.1:{self.port}/v1"
        self.base = f"http://127.0.0.1:{self.port}"
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def set_state(self, mid, state):
        for r in self.rows:
            if r["id"] == mid:
                r["state"] = state

    def close(self):
        self.srv.shutdown()
        self.srv.server_close()


def free_port():
    """何も待っていない番号 (「LM Studio が落ちている」用)。"""
    import socket
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


Q = {"id": "qwen2.5-7b-instruct-1m", "type": "llm", "capabilities": ["tool_use"]}
G = {"id": "google/gemma-2-9b", "type": "llm"}
E = {"id": "text-embedding-nomic-embed-text-v1.5", "type": "embeddings"}
L8 = {"id": "meta-llama-3.1-8b-instruct", "type": "llm", "capabilities": ["tool_use"]}
Q14 = {"id": "qwen2.5-14b-instruct", "type": "llm", "capabilities": ["tool_use"]}


def rows(*pairs):
    return [dict(r, state=s) for r, s in pairs]
