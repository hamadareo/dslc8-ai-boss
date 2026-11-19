#!/usr/bin/env python3
"""本物の画面 (練習モードでない) は、親のシェルの VOICE_BRAIN を端末3 に渡さない (★ 2026-10-13 最終レビュー #4)。
GPUサーバー の tmux で VOICE_BRAIN=local を export したまま本物の画面を立てると、採点費用のかかる試合がローカルの頭で回ってしまう。"""
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _offline  # noqa: E402,F401

SC = _offline.tmpdir("real_panel_brain")
os.environ.pop("AI_BOSS_PRACTICE", None)
os.environ["VOICE_BRAIN"] = "local"          # 親のシェルに残っていた、という状況
os.environ["T3_DIR"] = str(SC / "t3")
import web_panel as WP  # noqa: E402

ok = True


def check(name, got, want):
    global ok
    if got != want:
        print(f"FAIL {name}: {got!r} (want {want!r})"); ok = False


check("本物の画面", WP.practice_mode(), False)
POPENS = []


class _P:
    def __init__(self, args, env=None, **kw):
        self.args, self.env = args, env or {}
        POPENS.append(self)

    def poll(self): return None
    def terminate(self): pass
    def wait(self, *a, **k): return 0
    def kill(self): pass


WP.subprocess.Popen = _P
WP.sh = lambda *a: ""
WP.RUNS, WP.LOGS = SC / "runs", SC / "logs"
for d in (WP.RUNS, WP.LOGS, SC / "t3" / "logs"):
    d.mkdir(parents=True, exist_ok=True)
panel = WP.Panel("127.0.0.1")
panel.run = None
panel.launch_t3()
check("端末3 の env に VOICE_BRAIN が無い (OpenAI の既定)", "VOICE_BRAIN" in POPENS[-1].env, False)
print("PASS real_panel_brain" if ok else "FAIL real_panel_brain")
sys.exit(0 if ok else 1)
