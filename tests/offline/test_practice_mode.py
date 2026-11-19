#!/usr/bin/env python3
"""操作画面の練習モード (AI_BOSS_PRACTICE=1): 記録は runs_practice/、採点しない、端末3 に VOICE_BRAIN=local (★ 2026-10-13 計画 1 Task 5)。
★ Review Focus 5: 練習の記録が本物の runs/ と api_costs.jsonl に混ざらない。"""
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _offline  # noqa: E402,F401

SC = _offline.tmpdir("practice_mode")
os.environ["AI_BOSS_PRACTICE"] = "1"
os.environ["T3_DIR"] = str(SC / "t3")
import web_panel as WP  # noqa: E402

ok = True


def check(name, got, want):
    global ok
    if got != want:
        print(f"FAIL {name}: {got!r} (want {want!r})"); ok = False


check("practice_mode()", WP.practice_mode(), True)
check("RUNS は runs_practice", WP.RUNS.name, "runs_practice")
check("FEATURES に practice", "practice" in WP.FEATURES, True)

# 記録フォルダをこの一時の場所へ (本物の runs/ に書かない)
WP.RUNS, WP.LOGS, WP.IMPROVE = SC / "runs_practice", SC / "logs", SC / "improvements"
for d in (WP.RUNS, WP.LOGS, WP.IMPROVE):
    d.mkdir(parents=True, exist_ok=True)

# Popen を偽物にして、端末3 の起動の env を見る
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
WP.sh = lambda *a: ""                        # pgrep / git は呼ばない
RUNS_CALLED = []


def _fake_run(args, **kw):                   # analyze_run.py --metrics-only の呼び出しを見る (★ 最終レビュー #3)
    RUNS_CALLED.append([str(a) for a in args])
    class R: returncode = 0
    return R()


WP.subprocess.run = _fake_run
panel = WP.Panel("127.0.0.1")
panel.run = None
(SC / "t3" / "logs").mkdir(parents=True, exist_ok=True)
(SC / "t3" / "configs").mkdir(parents=True, exist_ok=True)
(SC / "t3" / "configs" / "config.yaml").write_text("openai:\n  realtime_model: gpt-realtime-2.1\n", encoding="utf-8")   # 偽 (begin_run が読む)
for f in ("src/mjlab_ctrl/live_dialogue.py", "src/mjlab_ctrl/voice_dialogue.py", "configs/prompt_dslc8.txt"):
    (SC / "t3" / f).parent.mkdir(parents=True, exist_ok=True)
    (SC / "t3" / f).write_text("# fake\n", encoding="utf-8")
panel.launch_t3()
check("端末3 に VOICE_BRAIN=local", POPENS[-1].env.get("VOICE_BRAIN"), "local")

# 試合の記録と締め: 採点しない印、api_costs.jsonl は無い
panel.begin_run({"style": "standard"})
d = panel.run["dir"]
check("記録は runs_practice の下", d.parent, WP.RUNS)
check("meta.practice", panel.run["meta"].get("practice"), True)
check("meta.terminal3.brain", panel.run["meta"]["terminal3"].get("brain"), "local")
panel.end_run("テスト")
meta = json.loads((d / "meta.json").read_text(encoding="utf-8"))
check("analysis.skipped", meta.get("analysis", {}).get("skipped"), True)
check("analysis.why", meta.get("analysis", {}).get("why"), "練習 (採点しない)")
check("api_costs.jsonl が無い", (WP.RUNS / "api_costs.jsonl").exists(), False)
check("本物の runs/ に書いていない", (WP.HERE / "runs" / d.name).exists(), False)
import time as _t
for _ in range(50):                          # 実測 (metrics-only) は裏で回る
    if (panel.run_state(d.name) or {}).get("state") == "skipped":
        break
    _t.sleep(0.1)
check("状態は skipped", (panel.run_state(d.name) or {}).get("state"), "skipped")
check("練習でも実測 (analyze_run.py --metrics-only) を作る", any("analyze_run.py" in " ".join(a) and "--metrics-only" in a for a in RUNS_CALLED), True)
check("採点 (metrics-only なし) は呼ばない", any("analyze_run.py" in " ".join(a) and "--metrics-only" not in a for a in RUNS_CALLED), False)
print("PASS practice_mode" if ok else "FAIL practice_mode")
sys.exit(0 if ok else 1)
