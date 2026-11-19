"""★ 2026-10-10 offline harness: web_panel.Panel with stubbed processes / audio / sim (no terminal 3, no boss, no OpenAI).
Every Popen is a FakeProc (nothing real is started); os.killpg only marks FakeProcs dead.
試合の記録・ログ・端末3 の場所は、テストごとの一時の場所 (load の sc。runs/ には書かない)。"""
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import _offline  # noqa: E402  (REPO を sys.path に・ネットよけ)

REPO = _offline.REPO
SCR = Path(__file__).resolve().parent
REAL_POPEN = subprocess.Popen
REAL_KILLPG = os.killpg

fails = []


def check(name, got, want):
    ok = got == want
    print(("PASS " if ok else "FAIL ") + f"{name}: {got!r}" + ("" if ok else f" (want {want!r})"), flush=True)
    if not ok:
        fails.append(name)
    return ok


def done(extra=""):
    print("ALL PASS" if not fails else f"FAILED {fails}", extra)
    raise SystemExit(1 if fails else 0)


class FakeProc:
    _n = 5000000
    all = []

    def __init__(self, args, **kw):
        FakeProc._n += 1
        self.pid, self.args, self.env, self.kw = FakeProc._n, list(map(str, args)), kw.get("env"), kw
        self.dead, self.returncode, self.wait_sleep = False, None, 0.0
        FakeProc.all.append(self)

    def poll(self):
        return self.returncode if self.dead else None

    def wait(self, timeout=None):
        if self.wait_sleep:
            time.sleep(self.wait_sleep)
        if not self.dead:
            self.dead, self.returncode = True, -2
        return self.returncode

    def die(self, rc=1):
        self.dead, self.returncode = True, rc

    @classmethod
    def find(cls, needle):
        return [p for p in cls.all if any(needle in a for a in p.args)]


KILLS = []


def fake_killpg(pid, sig):
    KILLS.append((pid, sig))
    for p in FakeProc.all:
        if p.pid == pid and not p.dead:
            p.dead, p.returncode = True, -int(sig)


SH = {"t3_pids": "", "pw": ""}


def fake_sh(*cmd, timeout=5):
    if cmd[:2] == ("pgrep", "-f"):
        return SH["t3_pids"]
    if cmd[:2] == ("pgrep", "-P"):
        return SH["pw"]
    return ""


def load(tag):
    """web_panel を読み、記録の置き場をこのテスト専用の一時の場所に替える。"""
    sc = _offline.tmpdir(f"panel_{tag}")
    for sub in ("runs", "logs", "t3/logs", "t3/configs", "improvements"):
        (sc / sub).mkdir(parents=True)
    (sc / "t3/configs/config.yaml").write_text('realtime_model: "stub"\n')
    os.environ.pop("AI_BOSS_ENGINE", None)
    WP = _offline.load(f"web_panel_{tag}", REPO / "web_panel.py")
    WP.RUNS, WP.LOGS, WP.T3_DIR, WP.TESTER_PY, WP.IMPROVE = sc / "runs", sc / "logs", sc / "t3", None, sc / "improvements"
    WP.sh = fake_sh
    WP.subprocess.Popen = FakeProc            # harness-only: nothing real is started
    WP.os.killpg = fake_killpg
    return WP, sc


def make_panel(WP, analyze=None, cost=None):
    p = WP.Panel.__new__(WP.Panel)
    p.__dict__.update(sim_host="127.0.0.1", lock=threading.Lock(), proc=None, session=None, saved_defaults=None,
                      timer={"duration": 300.0, "start": None, "acc": 0.0, "auto": False, "done": False}, message="",
                      t3_proc=None, t3_log=None, t3_launch=None, pending_boss=None, timer_pending=False, starting=False,
                      run=None, analyzing=None, improving=None, sim=None)
    p.ANALYZED, p.COSTED, p.HEADSET = [], [], []
    if analyze is None:
        def analyze(d):
            p.ANALYZED.append(d.name)
            p._set_state(d.name, "done")
    if cost is None:
        def cost(d, why, boss_failed=False):
            p.COSTED.append((d.name, why, boss_failed))
            p._set_state(d.name, "skipped", why=why, boss_failed=boss_failed)
    p.analyze_async = analyze
    p.cost_async = cost
    p._to_ai_boss = lambda *a: None
    p._to_headset = lambda *a: p.HEADSET.append(time.time())
    p.reset_sim = lambda *a: None
    p.RESET_SETTLE_S = 0.05
    p.boss_preflight = lambda: (True, "")
    return p


def events(d):
    f = Path(d) / "panel_events.jsonl"
    return [json.loads(l) for l in f.read_text(encoding="utf-8").splitlines()] if f.exists() else []


def meta(d):
    return json.loads((Path(d) / "meta.json").read_text(encoding="utf-8"))


def start_match(p, ready_t3=False, style="standard", wait_launch=True):
    """timer_cmd の「試合スタート」: 端末3 が無ければこの画面が起動 (FakeProc)、準備ができたら部長 (FakeProc)。
    戻り値 (run の dir, 部長の FakeProc, 端末3 の FakeProc か None)。"""
    if ready_t3:
        SH["t3_pids"], SH["pw"] = "555", "556"
    else:
        SH["t3_pids"], SH["pw"] = "", ""
    n_t3 = len(FakeProc.find("voice_dialogue.py"))
    ok, msg = p.timer_cmd("start", 300, {"style": style, "video_views": []})
    assert ok, msg
    end = time.time() + 3
    while time.time() < end and not (p.pending_boss or (p.proc is not None)):
        time.sleep(0.02)
    t3 = None
    if not ready_t3:
        t3s = FakeProc.find("voice_dialogue.py")
        t3 = t3s[-1] if len(t3s) > n_t3 else None
        if not wait_launch:
            return p.run["dir"], None, t3
        SH["t3_pids"], SH["pw"] = "12345", "777"        # 端末3 の準備ができた (pw-record の子)
        cfg, p.pending_boss = p.pending_boss, None
        ok, msg = p.start(cfg)
        assert ok, msg
    boss = FakeProc.find("ai_boss.py")[-1]
    return p.run["dir"], boss, t3
