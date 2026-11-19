"""★ 2026-10-10 offline: run_series.py (review #1/#4/#5/#8) を偽の操作画面で確かめる (試合・OpenAI は使わない)。
  S1 部長が最初の一言の前に終わり、操作画面が試合を締めた → 理由を出して終える (止める頼みは送らない)
  S2 試合が予定の時間を過ぎても終わらない → 「試合を止める」(analyze=false) を送り、止まったのを確かめる
  S3 止める頼みが 1 回失敗 → もう 1 回 / S4 ずっと失敗 → 大きく知らせる (止めたとは言わない)
  S5 Ctrl-C → 試合を止めてから終わる
  S6 試合の終わりから採点までの切れ目 (run_dir も analyzing も無いが state は closing/analyzing) → 採点まで待つ
     (前の run_series は「採点できませんでした」で止まる = この試験が切れ目を見ている)
  S7 部長の起動が遅く、頭のモデルの行も遅い → 待つ窓は部長の起動から
  S8 設定の名前の行だけ (「[local] 部長の頭のモデル:」が無い) → --expect-boss-model では通さない
  S9 試合の途中で部長の失敗 (操作画面が skipped) → 料金を出して、そこで終える
  S10 ふつうの 2 試合
  (S6 の前の run_series の確かめは baselines/run_series_before_1010d.py を使う。無ければその確かめだけ飛ばす)"""
import contextlib
import io
import json
import sys
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from panel_harness import check, done, _offline  # noqa: E402  (REPO を sys.path に・ネットよけ)
import run_series as RS  # noqa: E402

CANON = "[local] 部長の頭のモデル: qwen2.5-7b-instruct-1m\n"
REPORT = "## 採点 (AI による目安): **61.0 点** (x)\n| Q1 | 4 | ok |\n| Q2 | 3 | ok |\n"
COST = json.dumps({"total_usd": 0.31, "parts": {"terminal3": 0.31, "scorer": 0.0, "boss": 0.0}, "alerts": []})


class Fake:
    def __init__(self):
        self.reset(None)

    def reset(self, scn, features=("t3_env", "matchstop_no_analysis", "run_state"), stop_mode="ok"):
        self.scn, self.features, self.stop_mode = scn, list(features), stop_mode
        self.t0, self.n, self.run, self.stopped, self.stop_why = None, 0, None, False, None
        self.timer, self.stops = [], []

    def view(self):
        if self.run is None:
            return {"cur": False, "running": False, "state": None}
        if self.stopped:
            return {"cur": False, "running": False, "state": "skipped", "why": self.stop_why, "boss_failed": False}
        return self.scn(time.time() - self.t0)


FK = Fake()


class H(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def send(self, obj, code=200, raw=None):
        b = raw if raw is not None else json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def do_GET(self):
        v = FK.view()
        path = urllib.parse.unquote(self.path)
        if path == "/api/status":
            return self.send({"boss_engine": "local", "features": FK.features, "t3": "未起動",
                              "run_dir": f"/x/runs/{FK.run}" if v["cur"] else None, "running": v["running"],
                              "analyzing": FK.run if v.get("analyzing") else None})
        if path == "/api/styles":
            return self.send({"video_views": []})
        if path == "/api/cost":
            return self.send({})
        final = v.get("state") in ("done", "failed", "skipped")
        if path.startswith("/api/run/"):
            out = {"report_md": REPORT if v.get("state") == "done" else None}
            if "run_state" in FK.features:
                out["state"] = {k: v[k] for k in ("state", "why", "boss_failed") if k in v}
            return self.send(out)
        if path.startswith("/runs/"):
            name = path.split("/")[-1]
            body = {"boss_stdout.log": v.get("log", ""),
                    "meta.json": json.dumps({"terminal3": {"launch": {"by_panel_for_this_run": True}}} if final else {"terminal3": {}}),
                    "cost.json": COST if final else None, "analysis.log": "ok"}.get(name)
            return self.send(None, 200, body.encode()) if body is not None else self.send({"error": "nf"}, 404)
        self.send({"error": "nf"}, 404)

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        b = json.loads(self.rfile.read(n) or b"{}")
        if self.path == "/api/timer":
            FK.timer.append(b)
            FK.n += 1
            FK.run, FK.t0, FK.stopped = f"20261011_0000{FK.n:02d}_{b['boss']['style']}", time.time(), False
            return self.send({"ok": True, "message": "位置をリセットしました"})
        if self.path in ("/api/matchstop", "/api/stop"):
            FK.stops.append((self.path, b.get("analyze"), b.get("reason")))
            if FK.stop_mode == "fail_always" or (FK.stop_mode == "fail_once" and len(FK.stops) == 1):
                return self.send({"ok": False, "message": "boom"}, 500)
            FK.stopped, FK.stop_why = True, f"試合を止めました ({b.get('reason')})"
            return self.send({"ok": True, "message": "止めました"})
        self.send({"ok": False}, 404)


srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
threading.Thread(target=srv.serve_forever, daemon=True).start()
URL = f"http://127.0.0.1:{srv.server_address[1]}"


def speed_up(mod):
    """待ちの間隔を短くする (時間の窓はそのまま)。"""
    w = mod.wait
    mod.wait = lambda cond, timeout, every=5: w(cond, timeout, min(every, 0.25))
    if hasattr(mod, "wait_state"):
        ws = mod.wait_state
        mod.wait_state = lambda run, timeout, every=3: ws(run, timeout, min(every, 0.25))
    mod.BASE = URL


speed_up(RS)


def run(mod, argv, scn, **kw):
    FK.reset(scn, **kw)
    sys.argv = ["run_series.py"] + argv
    out, code = io.StringIO(), 0
    with contextlib.redirect_stdout(out):
        try:
            mod.main()
        except SystemExit as e:
            code = e.code if isinstance(e.code, int) else 1
            if not isinstance(e.code, int) and e.code:
                print(e.code)
    return code, out.getvalue()


def match(t_end=1.5, log=CANON, running_at=0.0, done_at=None, gap=None):
    """ふつうの試合: running_at から部長、t_end で試合が締まり、done_at (既定 t_end + 0.5) で採点が終わる。
    gap = (a, b): 試合の後 a〜b 秒の間は run_dir も analyzing も無い (state は closing → analyzing)。"""
    done_at = t_end + 0.5 if done_at is None else done_at

    def scn(t):
        if t < t_end:
            return {"cur": True, "running": t >= running_at, "state": "running", "log": log if t >= running_at else ""}
        if t < done_at:
            st = "closing" if (gap is None or t < (gap[0] + gap[1]) / 2) else "analyzing"
            return {"cur": False, "running": False, "state": st, "analyzing": gap is None, "log": log}
        return {"cur": False, "running": False, "state": "done", "log": log}
    return scn


print("== S1 部長が最初の一言の前に終わった (操作画面が締めた)")
WHY = "部長 (ai_boss.py) が最初の一言の前に終わりました (終了コード 1): RuntimeError: 部長の頭 (LLM のサーバー …) に届きません"


def s1(t):
    if t < 0.8:
        return {"cur": True, "running": t >= 0.3, "state": "running", "log": "[ai-boss] 部長の動かし方: ローカル版 (API 代なし)\n"}
    return {"cur": False, "running": False, "state": "closing" if t < 1.2 else "skipped", "why": WHY, "boss_failed": True}


for argv in (["standard", "stubborn", "--expect-boss-model", "qwen2.5-7b-instruct"], ["standard", "stubborn"]):
    code, out = run(RS, argv, s1)
    check(f"S1 {' '.join(argv[2:]) or 'no expect'}: exit non-zero, 1 match, no stop POST", (code != 0, len(FK.timer), FK.stops),
          (True, 1, []))
    check("S1 reason shown", "最初の一言の前に終わりました" in out and "採点しません" in out, True)
print("   ", [l for l in out.splitlines() if "最初の一言" in l][0][:150])

print("== S2 試合が終わらない → 止める (確かめる)")
RS.END_MARGIN_S = 1.0
forever = lambda t: {"cur": True, "running": True, "state": "running", "log": CANON}  # noqa: E731
code, out = run(RS, ["standard", "stubborn", "--minutes", "0.01"], forever)
check("S2 stop POST analyze=false once, exit non-zero", (FK.stops[:1] and FK.stops[0][:2], len(FK.stops), code != 0),
      (("/api/matchstop", False), 1, True))
check("S2 says it stopped (no failure warning)", ("止めて、ここで終わります" in out, "止められませんでした" in out), (True, False))
print("== S3 止める頼みが 1 回失敗 → もう 1 回")
code, out = run(RS, ["standard", "--minutes", "0.01"], forever, stop_mode="fail_once")
check("S3 two stop POSTs, then stopped", (len(FK.stops), FK.stopped, "もう一度止めます" in out, "止められませんでした" in out),
      (2, True, True, False))
print("== S4 ずっと失敗 → 大きく知らせる")
t0 = time.time()
code, out = run(RS, ["standard", "--minutes", "0.01"], forever, stop_mode="fail_always")
check("S4 two attempts, loud warning, exit non-zero", (len(FK.stops), "⚠⚠⚠ 試合を止められませんでした" in out, code != 0),
      (2, True, True))
check("S4 stop_match returns False when the POST failed", RS.stop_match("x", {"matchstop_no_analysis"}, FK.run), False)
print(f"   ({time.time() - t0:.0f} s)")
FK.stop_mode = "ok"

print("== S5 Ctrl-C の途中 → 試合を止めてから終わる")
real_run_text = RS.run_text


def boom(run, run_dir, name, timeout=10):
    if name == "boss_stdout.log":
        raise KeyboardInterrupt
    return real_run_text(run, run_dir, name, timeout)


RS.run_text = boom
try:
    code, out = run(RS, ["standard"], forever)
    got = "no KeyboardInterrupt"
except KeyboardInterrupt:
    got = "KeyboardInterrupt"
finally:
    RS.run_text = real_run_text
check("S5 KeyboardInterrupt propagates after stopping the match", (got, [s[:2] for s in FK.stops]),
      ("KeyboardInterrupt", [("/api/matchstop", False)]))

print("== S6 採点の前の切れ目")
gap = match(t_end=1.0, done_at=3.0, gap=(1.0, 3.0))
code, out = run(RS, ["standard"], gap)
check("S6 new run_series waits for the final state → score", (code, "61.0 点" in out, "採点できませんでした" in out), (0, True, False))
OLD_SRC = _offline.baseline("run_series_before_1010d.py")
if OLD_SRC is None:
    print("SKIP S6 (sensitivity) old run_series: baselines/run_series_before_1010d.py がありません")
else:
    OLD = _offline.load("run_series_old", OLD_SRC)
    speed_up(OLD)
    code, out = run(OLD, ["standard"], gap, features=("t3_env", "matchstop_no_analysis"))
    check("S6 (sensitivity) old run_series stops with 採点できませんでした in the same gap", "採点できませんでした" in out, True)

print("== S7 部長の起動が遅い + 頭のモデルの行が遅い")
RS.MODEL_WAIT_S, RS.BOSS_START_WAIT_S = 1.8, 5.0
late_log = "[ai-boss] 部長の動かし方: ローカル版 (API 代なし)\n"


def s7(t):
    if t < 4.0:
        return {"cur": True, "running": t >= 1.5, "state": "running",
                "log": (late_log + (CANON if t >= 2.5 else "")) if t >= 1.5 else ""}
    return {"cur": False, "running": False, "state": "done" if t >= 4.3 else "analyzing", "analyzing": t < 4.3, "log": late_log + CANON}


code, out = run(RS, ["standard", "--expect-boss-model", "qwen2.5-7b-instruct"], s7)
check("S7 model found (window starts at boss start), scored", (code, "部長の頭のモデル qwen2.5-7b-instruct-1m" in out, "61.0 点" in out),
      (0, True, True))

print("== S8 設定の名前の行だけ")
cfg_log = ("[ai-boss] 店長=(0,0)  部長=(1.8,0)  タイプ=standard  モデル=qwen2.5-7b-instruct-1m (ローカル)  声=VOICEVOX 13\n"
           "[local] LM Studio のモデルを自動で選びました: qwen2.5-7b-instruct-1m (loaded)\n"
           "[ai-boss] ローカル版 (LM Studio + faster-whisper + VOICEVOX) で始めます\n")
RS.MODEL_WAIT_S = 1.0
s8 = lambda t: {"cur": True, "running": True, "state": "running", "log": cfg_log}  # noqa: E731
code, out = run(RS, ["standard", "--expect-boss-model", "qwen2.5-7b-instruct"], s8)
check("S8 expect: configured-name lines do not pass → stop (analyze=false)", (code != 0, [s[:2] for s in FK.stops]),
      (True, [("/api/matchstop", False)]))
check("S8 message", "記録に見つからない" in out, True)
code, out = run(RS, ["standard"], match(t_end=1.0, log=cfg_log))
check("S8 without expect: display only, the match runs", (code, "部長の頭のモデル qwen2.5-7b-instruct-1m" in out, FK.stops), (0, True, []))

print("== S9 試合の途中で部長の失敗 (操作画面が採点しない)")
BF = "部長の頭 (LLM) の失敗: 繋ぎの一言 (部長の頭の失敗) が 3 回続きました"


def s9(t):
    if t < 1.0:
        return {"cur": True, "running": True, "state": "running", "log": CANON}
    return {"cur": False, "running": False, "state": "costing" if t < 1.4 else "skipped", "why": BF, "boss_failed": True,
            "analyzing": t < 1.4, "log": CANON}


code, out = run(RS, ["standard", "stubborn"], s9)
check("S9 stops after the failed match, prints cost, exit non-zero", (len(FK.timer), "料金 $0.31" in out, "部長の失敗なので" in out, code != 0),
      (1, True, True, True))
check("S9 no stop POST (panel already ended it)", FK.stops, [])

print("== S10 ふつうの 2 試合")
code, out = run(RS, ["standard", "stubborn", "--ab", "VOICE_LULL_PLAYFUL=0", "--expect-boss-model", "qwen2.5-7b"], match(t_end=1.0))
check("S10 two matches scored, exit 0", (code, len(FK.timer), out.count("→ 61.0 点")), (0, 2, 2))
check("S10 A/B arms and env", [(t["boss"]["ab"]["arm"], t["boss"].get("t3_env")) for t in FK.timer],
      [("A", None), ("B", {"VOICE_LULL_PLAYFUL": "0"})])
srv.shutdown()
done()
