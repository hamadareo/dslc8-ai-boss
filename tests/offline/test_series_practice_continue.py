#!/usr/bin/env python3
"""run_series.py: 練習モードの画面 (features に practice) では、採点しない試合 (skipped) でもシリーズを続ける (★ 2026-10-13 計画 1 Task 7)。
10/13 の練習で、1 試合目の後「採点しない試合なので、ここで止めます」で 10 試合が 1 試合で終わった。"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _offline  # noqa: E402,F401
import run_series as RS  # noqa: E402

ok = True


def check(name, got, want):
    global ok
    if got != want:
        print(f"FAIL {name}: {got!r} (want {want!r})"); ok = False


check("本物の画面: 採点しない試合で止める", RS.stop_after_skipped({"state": "skipped", "why": "部長の失敗"}, ["t3_env", "run_state"]), True)
check("練習の画面: 続ける", RS.stop_after_skipped({"state": "skipped", "why": "練習 (採点しない)"}, ["t3_env", "run_state", "practice"]), False)
check("練習の画面でも部長の失敗なら止める", RS.stop_after_skipped({"state": "skipped", "why": "x", "boss_failed": True}, ["practice"]), True)
check("採点した試合は関係ない", RS.stop_after_skipped({"state": "done"}, ["practice"]), False)
check("練習では cost.json を待たない", RS.wait_cost_json(["practice"]), False)
check("本物では待つ", RS.wait_cost_json(["t3_env"]), True)
check("練習では「採点できませんでした」でも止めない", RS.stop_when_unscored("?", "", "", {"state": "skipped"}, ["practice"]), False)
check("本物: 採点が無い (rep 空) なら止める", RS.stop_when_unscored("?", "", "", {"state": "done"}, ["t3_env"]), True)
check("本物: 採点があれば止めない", RS.stop_when_unscored("72.0", "# 試合レポート", "", {"state": "done"}, ["t3_env"]), False)
check("練習でも state=failed なら止める", RS.stop_when_unscored("?", "", "", {"state": "failed"}, ["practice"]), True)
print("PASS series_practice_continue" if ok else "FAIL series_practice_continue")
sys.exit(0 if ok else 1)
