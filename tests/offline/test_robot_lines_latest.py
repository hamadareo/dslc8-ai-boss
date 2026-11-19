#!/usr/bin/env python3
"""analyze_run.robot_lines: 試合の記録に端末3 の experiment が 2 つ写っている時 (前の試合の物が残る)、この試合の物 (後の時刻) を使う
(★ 2026-10-13 計画 2 Task 6: 練習の 10 試合で前の試合の turns.jsonl を使い、端末3 の身振り・反応の時刻合わせが全部外れていた)。"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _offline  # noqa: E402,F401
import analyze_run as AR  # noqa: E402

SC = _offline.tmpdir("robot_lines_latest")
run = SC / "20261013_075202_standard"
old = run / "terminal3_experiment" / "20261013_074655_voice"
new = run / "terminal3_experiment" / "20261013_075215_voice"
for d, ts in ((old, "2026-10-13T07:47:00"), (new, "2026-10-13T07:52:30")):
    d.mkdir(parents=True)
    (d / "turns.jsonl").write_text(json.dumps({"timestamp": ts, "role": "assistant", "text": "x"}) + "\n", encoding="utf-8")
rows, src = AR.robot_lines(run)
ok = src == "terminal3" and rows and rows[0][0] == "2026-10-13T07:52:30"
print(("PASS" if ok else "FAIL") + f" robot_lines_latest ({rows[:1]})")
sys.exit(0 if ok else 1)
