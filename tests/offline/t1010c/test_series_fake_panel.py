"""★ 2026-10-10 offline: run_series.main() against a fake panel (no real matches, no OpenAI)."""
import io, json, sys, threading, time, contextlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import _offline  # noqa: E402,F401  (REPO を sys.path に・ネットよけ。偽の操作画面は 127.0.0.1 の空き番号)
import run_series as RS
ST = {"features": ["t3_env", "matchstop_no_analysis"], "model": "qwen2.5-7b-instruct-1m", "cur": None, "t_end": 0,
      "timer": [], "stops": [], "n": 0}
class H(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    def log_message(self, *a): pass
    def send(self, obj, code=200, raw=None):
        b = raw if raw is not None else json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(code); self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)
    def do_GET(self):
        if ST["cur"] and time.time() > ST["t_end"]: ST["cur"] = None
        if self.path == "/api/status":
            s = {"boss_engine": "local", "run_dir": ST["cur"], "analyzing": None, "running": bool(ST["cur"]), "t3": "未起動"}
            if ST["features"] is not None: s["features"] = ST["features"]
            return self.send(s)
        if self.path == "/api/styles": return self.send({"video_views": []})
        if self.path == "/api/cost": return self.send({})
        if self.path.startswith("/api/run/"):
            return self.send({"report_md": "## 採点 (AI による目安): **61.0 点** (x)\n| Q1 | 4 | ok |\n| Q2 | 3 | ok |\n"})
        if self.path.startswith("/runs/"):
            name = self.path.split("/")[-1]
            body = {"boss_stdout.log": f"[ai-boss] 部長の動かし方: ローカル版 (API 代なし)\n[ai-boss] 店長=(0,0)  部長=(1.8,0)  タイプ=standard  モデル=auto (ローカル)  声=VOICEVOX 13\n"
                                       f"[local] LM Studio のモデルを自動で選びました: {ST['model']} (loaded)\n[local] 部長の頭のモデル: {ST['model']}\n"
                                       "[ai-boss] ローカル版 (LM Studio + faster-whisper + VOICEVOX) で始めます\n",
                    "meta.json": json.dumps({"terminal3": {"launch": {"by_panel_for_this_run": True}}}),
                    "cost.json": json.dumps({"total_usd": 0.12, "parts": {"terminal3": 0.12, "scorer": 0.0, "boss": 0.0}, "alerts": []}),
                    "analysis.log": "ok"}.get(name)
            return self.send(None, 200, body.encode()) if body is not None else self.send({"error": "nf"}, 404)
        self.send({"error": "nf"}, 404)
    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0); b = json.loads(self.rfile.read(n) or b"{}")
        if self.path == "/api/timer":
            ST["timer"].append(b); ST["n"] += 1
            ST["cur"] = f"/root/dslc8/ai_boss_tester/runs/20261011_0000{ST['n']:02d}_{b['boss']['style']}"; ST["t_end"] = time.time() + 3
            return self.send({"ok": True, "message": "位置をリセットしました"})
        if self.path in ("/api/matchstop", "/api/stop"):
            ST["stops"].append((self.path, b)); ST["cur"] = None; return self.send({"ok": True, "message": "止めました"})
        self.send({"ok": False}, 404)
srv = ThreadingHTTPServer(("127.0.0.1", 0), H); threading.Thread(target=srv.serve_forever, daemon=True).start()
RS.BASE = f"http://127.0.0.1:{srv.server_address[1]}"
def run(argv):
    ST.update(timer=[], stops=[], cur=None); sys.argv = ["run_series.py"] + argv
    out = io.StringIO(); code = 0
    with contextlib.redirect_stdout(out):
        try: RS.main()
        except SystemExit as e: code = e.code if isinstance(e.code, int) else 1; print(e.code if not isinstance(e.code, int) else "")
    return code, out.getvalue()
fails = []
def check(name, got, want):
    ok = got == want; print(("PASS " if ok else "FAIL ") + f"{name}: {got!r}" + ("" if ok else f" (want {want!r})"))
    if not ok: fails.append(name)
t0 = time.time()
code, out = run(["standard", "--repeat", "2", "--ab", "VOICE_LULL_PLAYFUL=0", "--t3-env", "VOICE_TTS_SPEED=1.1", "--expect-boss-model", "qwen2.5-7b-instruct"])
print(out)
check("A/B run exit 0", code, 0)
check("arms sent", [t["boss"].get("ab", {}).get("arm") for t in ST["timer"]], ["A", "B"])
check("env A = common only", ST["timer"][0]["boss"].get("t3_env"), {"VOICE_TTS_SPEED": "1.1"})
check("env B = common + override", ST["timer"][1]["boss"].get("t3_env"), {"VOICE_TTS_SPEED": "1.1", "VOICE_LULL_PLAYFUL": "0"})
check("same series id", len({t["boss"]["ab"]["series"] for t in ST["timer"]}), 1)
ST["model"] = "google/gemma-2-9b"
code, out = run(["standard", "stubborn", "--expect-boss-model", "qwen2.5-7b-instruct"])
print(out)
check("mismatch exits non-zero", code != 0, True)
check("mismatch stopped with matchstop analyze=false", [(p, b.get("analyze")) for p, b in ST["stops"]], [("/api/matchstop", False)])
check("mismatch: only 1 match started", len(ST["timer"]), 1)
ST["features"] = None
code, out = run(["standard", "--ab", "VOICE_LULL_PLAYFUL=0"])
check("old panel + --ab refused before start", (code != 0, len(ST["timer"])), (True, 0)); print("   ", out.strip().splitlines()[-1])
code, out = run(["standard", "--ab", "PATH=/tmp"])
check("bad env refused", (code != 0, len(ST["timer"])), (True, 0)); print("   ", out.strip().splitlines()[-1])
ST["features"] = ["t3_env", "matchstop_no_analysis"]; ST["model"] = "qwen2.5-7b-instruct-1m"
code, out = run(["standard"])
check("plain series (no new options) still works", (code, len(ST["timer"]), "t3_env" in ST["timer"][0]["boss"]), (0, 1, False))
print(f"({time.time() - t0:.0f} s)"); srv.shutdown()
print("ALL PASS" if not fails else f"FAILED {fails}"); sys.exit(1 if fails else 0)
