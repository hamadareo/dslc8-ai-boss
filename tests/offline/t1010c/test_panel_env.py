"""★ 2026-10-10 offline: web_panel t3 env / A/B plumbing with stubbed processes (no audio, no terminal 3, no analysis, no OpenAI)."""
import json, os, signal, sys, threading, time, urllib.request
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import _offline  # noqa: E402  (REPO を sys.path に・ネットよけ)
SC = _offline.tmpdir("panel_env")                # 試合の記録・ログ・端末3 の場所は一時の場所 (runs/ には書かない)
(SC / "runs").mkdir(parents=True); (SC / "logs").mkdir(); (SC / "t3/logs").mkdir(parents=True); (SC / "t3/configs").mkdir(); (SC / "improvements").mkdir(); (SC / "t3/configs/config.yaml").write_text("realtime_model: \"stub\"\n")
WP = _offline.load("web_panel", _offline.REPO / "web_panel.py")
WP.RUNS, WP.LOGS, WP.T3_DIR, WP.TESTER_PY, WP.IMPROVE = SC / "runs", SC / "logs", SC / "t3", None, SC / "improvements"
SH = {"t3_pids": "", "pw": ""}
def fake_sh(*cmd, timeout=5):
    if cmd[:2] == ("pgrep", "-f"): return SH["t3_pids"]
    if cmd[:2] == ("pgrep", "-P"): return SH["pw"]
    return ""
WP.sh = fake_sh
POPENS = []
class FakeProc:
    _n = 4000000
    def __init__(self, args, **kw):
        FakeProc._n += 1; self.pid = FakeProc._n; self.args = args; self.env = kw.get("env"); self.dead = False; POPENS.append(self)
    def poll(self): return 0 if self.dead else None
    def wait(self, timeout=None): self.dead = True; return 0
WP.subprocess.Popen = FakeProc                  # harness-only: nothing real is started
KILLS = []
WP.os.killpg = lambda pid, sig: (KILLS.append((pid, sig)), [setattr(p, "dead", True) for p in POPENS if p.pid == pid])
ANALYZED = []
p = WP.Panel.__new__(WP.Panel)
p.__dict__.update(sim_host="127.0.0.1", lock=threading.Lock(), proc=None, session=None, saved_defaults=None,
                  timer={"duration": 300.0, "start": None, "acc": 0.0, "auto": False, "done": False}, message="", t3_proc=None,
                  t3_log=None, t3_launch=None, pending_boss=None, timer_pending=False, starting=False, run=None, analyzing=None,
                  improving=None, sim=None)
p.analyze_async = lambda d: ANALYZED.append(d.name)
p._to_ai_boss = p._to_headset = p.reset_sim = lambda *a: None
p.RESET_SETTLE_S = 0.05
fails = []
def check(name, got, want):
    ok = got == want; print(("PASS " if ok else "FAIL ") + f"{name}: {got!r}" + ("" if ok else f" (want {want!r})"))
    if not ok: fails.append(name)
AB = {"series": "ab_test1", "arm": "B", "override": {"VOICE_LULL_PLAYFUL": "0"}}
# 1) A/B arm B, terminal 3 not running -> run created, terminal 3 launched WITH the env, boss started after "ready"
ok, msg = p.timer_cmd("start", 300, {"style": "standard", "video_views": [], "t3_env": {"VOICE_LULL_PLAYFUL": "0"}, "ab": AB})
check("timer start accepted", ok, True); time.sleep(0.4)
t3 = [x for x in POPENS if "src/mjlab_ctrl/voice_dialogue.py" in x.args]
check("terminal 3 launched once", len(t3), 1)
check("terminal 3 env has override", t3[0].env.get("VOICE_LULL_PLAYFUL"), "0")
check("pending boss", bool(p.pending_boss), True)
SH["t3_pids"], SH["pw"] = "12345", "777"                 # terminal 3 ready (pw-record child)
ok, msg = p.start(p.pending_boss); p.pending_boss = None
check("boss started on our terminal 3", ok, True)
check("boss process", any("ai_boss.py" in " ".join(map(str, x.args)) for x in POPENS), True)
d = p.run["dir"]; meta = json.loads((d / "meta.json").read_text(encoding="utf-8"))
check("meta env_overrides", meta["terminal3"]["env_overrides"], {"VOICE_LULL_PLAYFUL": "0"})
check("meta ab", meta["ab"], AB)
check("meta env_default (panel env)", meta["terminal3"]["env_default"], {"VOICE_LULL_PLAYFUL": os.environ.get("VOICE_LULL_PLAYFUL")})
# ★ 2026-10-10 部長が一言も話していない試合は採点しない (web_panel の review #1/#2)。ここは話した試合
(d / "conversation.jsonl").write_text('{"t": 0.2, "kind": "boss", "text": "こんばんは。ここの清水店長だよね。"}\n', encoding="utf-8")
p.stop("5分00秒経過: 部長を止めました"); p.stop_t3(); SH["t3_pids"] = SH["pw"] = ""
p.end_run("5分00秒経過")
meta = json.loads((d / "meta.json").read_text(encoding="utf-8"))
check("meta launch applied", meta["terminal3"]["launch"], {"by_panel_for_this_run": True, "env_applied": {"VOICE_LULL_PLAYFUL": "0"}})
check("analysis queued (normal end)", ANALYZED[-1:], [d.name])
# 2) manual terminal 3 already running -> A/B start refused BEFORE a run is created
SH["t3_pids"], SH["pw"] = "555", "556"; n_runs = len(list(WP.RUNS.glob("*/")))
time.sleep(1.1)
ok, msg = p.timer_cmd("start", 300, {"style": "standard", "ab": dict(AB, arm="A")})
check("A/B refused when terminal 3 runs (not ours)", ok, False); print("   msg:", msg)
check("no run dir created", len(list(WP.RUNS.glob("*/"))), n_runs)
ok, msg = p.start({"style": "standard", "t3_env": {"VOICE_LULL_PLAYFUL": "0"}})
check("/api/start refused too", ok, False)
# 3) invalid env -> refused
for bad in ({"PATH": "/tmp"}, {"VOICE_X": "$(id)"}, {"VOICE_PIPEWIRE_MIC_TARGET": "x"}):
    ok, msg = p.timer_cmd("start", 300, {"style": "standard", "t3_env": bad}); check(f"invalid {bad} refused", ok, False)
print("   msg:", msg)
# 4) default flow unchanged: no env, manual terminal 3 running -> boss starts directly (no refusal, no terminal 3 launch)
n_t3 = len([x for x in POPENS if "src/mjlab_ctrl/voice_dialogue.py" in x.args])
ok, msg = p.timer_cmd("start", 300, {"style": "standard", "video_views": []}); time.sleep(0.4)
check("default flow accepted", ok, True)
check("default flow: no terminal 3 launch", len([x for x in POPENS if "src/mjlab_ctrl/voice_dialogue.py" in x.args]), n_t3)
check("default flow: boss running", bool(p.proc and p.proc.poll() is None), True)
d2 = p.run["dir"]
# 5) HTTP: /api/status features + /api/matchstop {"analyze": false} skips analysis and records the reason
srv = WP.ThreadingHTTPServer(("127.0.0.1", 0), WP.make_handler(p)); port = srv.server_address[1]
threading.Thread(target=srv.serve_forever, daemon=True).start()
st = json.loads(urllib.request.urlopen(f"http://127.0.0.1:{port}/api/status", timeout=5).read())
check("status features", st.get("features"), ["t3_env", "matchstop_no_analysis", "run_state"])
n_an = len(ANALYZED)
req = urllib.request.Request(f"http://127.0.0.1:{port}/api/matchstop", data=json.dumps({"analyze": False, "reason": "部長のモデルが google/gemma-2-9b (期待 qwen2.5)"}).encode(),
                             method="POST", headers={"Content-Type": "application/json"})
print("   matchstop:", json.loads(urllib.request.urlopen(req, timeout=10).read()))
meta2 = json.loads((d2 / "meta.json").read_text(encoding="utf-8"))
check("matchstop: not analyzed", len(ANALYZED), n_an)
check("matchstop: reason recorded", meta2["end_reason"], "試合を止めました (部長のモデルが google/gemma-2-9b (期待 qwen2.5))")
ev = [json.loads(l)["kind"] for l in (d2 / "panel_events.jsonl").read_text(encoding="utf-8").splitlines()]
check("analysis_skipped event", "analysis_skipped" in ev, True)
check("meta launch (manual t3)", meta2["terminal3"]["launch"]["by_panel_for_this_run"], False)
check("default run has empty env_overrides", meta2["terminal3"]["env_overrides"], {})
srv.shutdown()
print("killpg calls (fake pids only):", len(KILLS))
print("ALL PASS" if not fails else f"FAILED {fails}"); sys.exit(1 if fails else 0)
