"""★ 2026-10-10 offline: 共通の部品 _offline.py のネットよけ自体を確かめる (ほかのテストが「ネットに出ない」と言える根拠)。
  - このプロセスが開いた偽のサーバー (127.0.0.1 の空き番号) には繋がる
  - 外 (api.openai.com の名前解決・LAN の IP) と、127.0.0.1 でも偽のサーバーではない番号 (本物の LM Studio :1234 等) は止める
  - 止めた時の「[offline-guard]」の知らせが出る (ここでわざと止める分は、run_all.sh の表に数えないよう、取っておいて確かめる)
  - AI_BOSS_*・OPENAI_API_KEY は消える / tmpdir はリポジトリの外"""
import contextlib
import io
import json
import os
import socket
import subprocess
import sys
import threading
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _offline  # noqa: E402

fails = []


def check(name, got, want):
    ok = got == want
    print(("PASS " if ok else "FAIL ") + f"{name}: {got!r}" + ("" if ok else f" (want {want!r})"))
    if not ok:
        fails.append(name)


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        b = json.dumps({"ok": True}).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)


srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
threading.Thread(target=srv.serve_forever, daemon=True).start()
port = srv.server_address[1]
check("fake server on 127.0.0.1 is reachable", json.loads(urllib.request.urlopen(f"http://127.0.0.1:{port}/x", timeout=5).read()),
      {"ok": True})
check("... also as localhost", json.loads(urllib.request.urlopen(f"http://localhost:{port}/x", timeout=5).read()), {"ok": True})


def blocked(fn):
    try:
        fn()
        return "connected"
    except (OSError, urllib.error.URLError) as e:
        return "blocked" if "offline-guard" in str(e) else f"other error: {e}"


notices = io.StringIO()
with contextlib.redirect_stderr(notices):        # わざと止める分の知らせ (表の「ネットよけが止めた」に数えない)
    check("OpenAI (name lookup) blocked", blocked(lambda: urllib.request.urlopen("https://api.openai.com/v1/models", timeout=5)),
          "blocked")
    check("LAN IP blocked", blocked(lambda: socket.create_connection(("192.168.77.5", 1234), timeout=2)), "blocked")
    check("127.0.0.1:1234 (real LM Studio port, not ours) blocked",
          blocked(lambda: urllib.request.urlopen("http://127.0.0.1:1234/v1/models", timeout=2)), "blocked")
    check("127.0.0.1:50021 (real VOICEVOX port) blocked",
          blocked(lambda: socket.create_connection(("127.0.0.1", 50021), timeout=2)), "blocked")
    s = socket.socket()
    check("connect_ex to a port that is not ours → ECONNREFUSED", s.connect_ex(("127.0.0.1", 8765)) != 0, True)
    s.close()
got = [l.split("止めました: ", 1)[-1].split(" ", 1)[0] for l in notices.getvalue().splitlines() if l.startswith("[offline-guard]")]
check("a notice per blocked destination", got, ["api.openai.com", "192.168.77.5:1234", "127.0.0.1:1234", "127.0.0.1:50021",
                                               "127.0.0.1:8765"])
check("BLOCKED list kept for reports", len(_offline.BLOCKED), 5)
srv.shutdown()
r = subprocess.run([sys.executable, "-c", "import sys; sys.path.insert(0, sys.argv[1]); import _offline, os; "
                    "print(os.environ.get('AI_BOSS_ENGINE'), os.environ.get('OPENAI_API_KEY'))", str(_offline.TESTS)],
                   env=dict(os.environ, AI_BOSS_ENGINE="local", OPENAI_API_KEY="sk-test"), capture_output=True, text=True)
check("AI_BOSS_* / OPENAI_API_KEY removed on import", r.stdout.strip(), "None None")
d = _offline.tmpdir("guard")
check("tmpdir is outside the repo", _offline.REPO in d.resolve().parents, False)
print("ALL PASS" if not fails else f"FAILED {fails}")
sys.exit(1 if fails else 0)
