#!/usr/bin/env python3
"""ターミナル4: AI 部長の今の様子を見る (見るだけ。部長にも端末3 にも何も送らない)。

  python3 watch_boss.py        (Ctrl-C で終了。次の回が始まれば自動でそちらを表示)
"""
import json
import os
import shutil
import sys
import time
from pathlib import Path

LOGS = Path(__file__).resolve().parent / "logs"
MOVE = {"idle": "立ち止まって店長を見ている", "walk": "歩いている", "follow": "店長について行っている", "near": "店長のそばへ戻っている"}


def latest_log():
    logs = sorted(LOGS.glob("ai_boss_*_*.txt"), key=lambda p: p.stat().st_mtime)
    return logs[-1] if logs else None


def main():
    try:
        while True:
            cols, rows = shutil.get_terminal_size((100, 30))
            try:
                st = json.loads((LOGS / "ai_boss_status.json").read_text(encoding="utf-8"))
            except Exception:  # noqa: BLE001
                st = None
            out = ["=== AI 部長 (ターミナル4: 見るだけ) ==="]
            if not st:
                out.append("部長はまだ起動していません (bash run_test.sh で始まります)")
            else:
                fresh = time.time() - st.get("updated", 0) < 3 and st.get("running")
                e = st.get("elapsed", 0)
                out.append(f"状態: {'動作中' if fresh else '停止 (前回の結果)'}   タイプ: {st.get('style')}   "
                           f"経過 {int(e // 60)}:{int(e % 60):02d} / {int(st.get('duration', 300) // 60)}:00")
                talk = ("部長が話している" if st.get("speaking") else "部長が返事を考えている" if st.get("thinking")
                        else "店長が話している" if st.get("robot_talking") else "-")
                out.append(f"声: {talk}")
                tgt = st.get("target")
                out.append(f"動き: {MOVE.get(st.get('move'), st.get('move'))}"
                           + (f" → ({tgt[0]:.1f},{tgt[1]:.1f})" if tgt else ""))
                out.append(f"位置: 部長 {st.get('boss')}  店長 {st.get('robot')}  距離 {st.get('dist')} m")
                if st.get("opening_step", 2) < 2:
                    out.append(f"冒頭: {'最初の台詞の返事待ち' if st['opening_step'] == 0 else '2 つ目の台詞の返事待ち'}")
            out.append("-" * min(cols, 100))
            lg = Path(st["log"]) if st and st.get("log") else latest_log()
            lines = lg.read_text(encoding="utf-8").splitlines() if lg and lg.exists() else []
            room = max(5, rows - len(out) - 2)
            out += [l[:cols - 1] for l in lines[-room:]]
            sys.stdout.write("\033[H\033[2J" + "\n".join(out) + "\n")
            sys.stdout.flush()
            time.sleep(1.0)
    except KeyboardInterrupt:
        print()


if __name__ == "__main__":
    main()
