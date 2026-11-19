"""★ 2026-10-10 offline: web_panel の (review #4) end_run と analyzing の切れ目・/api/run/<試合> の state、
(review #3) POST の CSRF よけ (Content-Type: application/json・Origin は localhost / 127.0.0.1 だけ) を確かめる。
OpenAI・端末3・部長は使わない (分析は偽の python が report.md を書くだけ)。
前のコードに切れ目があったことの確かめ (このテストが切れ目を見られるか) は baselines/web_panel_before_1010d.py を使う
(無ければその確かめだけ飛ばす)。"""
import http.client
import json
import os
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import panel_harness as H  # noqa: E402

check = H.check
_offline = H._offline


def write_fake_py(sc):
    """analyze_run.py などの代わりの偽の python (引数を記録し、analyze_run.py なら report.md を書くだけ)。一時の場所に作る。"""
    fake_py, fake_log = sc / "fake_py_http.sh", sc / "fake_py_http.log"
    fake_py.write_text('#!/bin/bash\necho "$@" >> ' + str(fake_log) + '\ncase "$1" in\n  */analyze_run.py) sleep 0.4; '
                       'printf "## 採点 (AI による目安): **61.0 点**\\n" > "$2/report.md";;\nesac\nexit 0\n')
    os.chmod(fake_py, 0o755)
    return fake_py


def race(WP, new_code):
    """end_run の間 (録画を閉じる 0.6 秒)、run も analyzing も無く、まだ採点が終わっていない時があるか。"""
    p = H.make_panel(WP, analyze=WP.Panel.analyze_async)
    p.analyze_async = WP.Panel.analyze_async.__get__(p)
    t = int(time.time())
    while int(time.time()) == t:
        time.sleep(0.02)
    d = p.begin_run({"style": "standard", "video_views": []})
    (d / "conversation.jsonl").write_text('{"t": 0.2, "kind": "boss", "text": "こんばんは。ここの清水店長だよね。"}\n', encoding="utf-8")
    v = H.FakeProc(["video_recorder.py"])
    v.wait_sleep = 0.6
    p.run["video"] = v
    WP.PY = str(FAKE_PY)
    gaps, stop = [], threading.Event()

    def poll():
        while not stop.is_set():
            st = p.run_state(d.name)["state"] if new_code else None
            fin = (st in ("done", "failed", "skipped")) if new_code else (d / "report.md").exists()
            if p.run is None and p.analyzing is None and not fin:
                gaps.append(round(time.time(), 3))
            time.sleep(0.005)
    th = threading.Thread(target=poll, daemon=True)
    th.start()
    WP.subprocess.Popen = H.REAL_POPEN               # 分析 (偽の python) だけ本物の Popen
    try:
        p.end_run("5分00秒経過")
        end = time.time() + 10
        while time.time() < end and not ((d / "report.md").exists() and p.analyzing is None):
            time.sleep(0.02)
        time.sleep(0.1)
    finally:
        stop.set()
        th.join()
        WP.subprocess.Popen = H.FakeProc
    return p, d, gaps


print("== #4 end_run → analyzing の切れ目 (新しいコード)")
WP, SC = H.load("http")
FAKE_PY = write_fake_py(SC)
p, d, gaps = race(WP, True)
check("no moment with run=None, analyzing=None before the final state", len(gaps), 0)
check("final state done (report.md written)", (p.run_state(d.name)["state"], (d / "report.md").exists()), ("done", True))
print("== #4 (確かめ) 前のコードには切れ目があった")
OLD_SRC = _offline.baseline("web_panel_before_1010d.py")
if OLD_SRC is None:
    print("SKIP old code had the gap: baselines/web_panel_before_1010d.py がありません")
else:
    OLD = _offline.load("web_panel_old", OLD_SRC)
    OLD.RUNS, OLD.LOGS, OLD.T3_DIR, OLD.TESTER_PY, OLD.HERE = WP.RUNS, WP.LOGS, WP.T3_DIR, None, H.REPO
    OLD.IMPROVE = SC / "improvements"
    OLD.sh = H.fake_sh
    OLD.subprocess.Popen = H.FakeProc
    OLD.os.killpg = H.fake_killpg
    OLD.Panel._set_state = lambda self, *a, **k: None          # 古いコードには無い (harness の偽の分析だけが呼ぶ)
    OLD.Panel.run_state = lambda self, name: {"state": "?"}
    p_old, d_old, gaps_old = race(OLD, False)
    check("old code had the gap (the test can see the race)", len(gaps_old) > 10, True)
    print(f"   old gap samples: {len(gaps_old)} (~{(gaps_old[-1] - gaps_old[0]) if gaps_old else 0:.2f} s)")

print("== #4 /api/run/<試合> の state と #3 CSRF よけ")
WP.subprocess.Popen = H.FakeProc
srv = WP.ThreadingHTTPServer(("127.0.0.1", 0), WP.make_handler(p))
port = srv.server_address[1]
threading.Thread(target=srv.serve_forever, daemon=True).start()


def req(method, path, body=None, headers=None):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    data = None if body is None else (body if isinstance(body, bytes) else json.dumps(body).encode())
    h = dict(headers or {})
    if data is not None:
        h.setdefault("Content-Length", str(len(data)))
    c.putrequest(method, path, skip_host="Host" in h)
    for k, v in h.items():
        c.putheader(k, v)
    c.endheaders(data)
    r = c.getresponse()
    out = r.status, json.loads(r.read() or b"{}")
    c.close()
    return out


code, j = req("GET", f"/api/run/{d.name}")
check("GET /api/run state", (code, j["state"]["state"]), (200, "done"))
code, j = req("GET", "/api/run/20990101_000000_none")
check("GET /api/run unknown → 404", code, 404)
st, j = req("GET", "/api/status")
check("status features include run_state", "run_state" in j.get("features", []), True)
JSON = {"Content-Type": "application/json"}
for name, hdr, body, want in (
        ("no content-type", {}, b"{}", 403),
        ("text/plain", {"Content-Type": "text/plain"}, b"{}", 403),
        ("form", {"Content-Type": "application/x-www-form-urlencoded"}, b"a=1", 403),
        ("json + evil origin", dict(JSON, Origin="http://evil.example"), {}, 403),
        ("json + null origin", dict(JSON, Origin="null"), {}, 403),
        ("json + localhost other port", dict(JSON, Origin="http://localhost:9999", Host=f"localhost:{port}"), {}, 403),
        ("json + evil host rebinding", dict(JSON, Origin=f"http://evil.example:{port}", Host=f"evil.example:{port}"), {}, 403),
        ("json + localhost (Mac tunnel page)", dict(JSON, Origin=f"http://localhost:{port}", Host=f"localhost:{port}"), {}, 200),
        ("json + 127.0.0.1 page", dict(JSON, Origin=f"http://127.0.0.1:{port}", Host=f"127.0.0.1:{port}"), {}, 200),
        ("json + charset, no origin (run_series / curl)", {"Content-Type": "application/json; charset=utf-8"}, {}, 200)):
    code, j = req("POST", "/api/stop", body, hdr)
    check(f"POST /api/stop {name}", code, want)
    if code == 403:
        print("     ", j.get("message", "")[:90])
code, j = req("POST", "/api/matchstop", b"[1,2]", JSON)
check("POST non-object JSON is treated as {}", code, 200)
html = (H.REPO / "panel.html").read_text(encoding="utf-8")
check("panel.html posts JSON with Content-Type (page keeps working)", 'headers: {"Content-Type": "application/json"}' in html, True)
srv.shutdown()
H.done()
