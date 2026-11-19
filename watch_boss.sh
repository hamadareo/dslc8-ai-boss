#!/usr/bin/env bash
# ターミナル4: AI 部長の今の様子を見る (見るだけ)。Ctrl-C で終了。
exec python3 "$(cd "$(dirname "$0")" && pwd)/watch_boss.py"
