#!/usr/bin/env bash
# AI 部長だけを起動する (端末3 は別に run_terminal3.sh で)。オプションは ai_boss.py と同じ。
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
PY="${AI_BOSS_PY:-$HOME/dslc8/robot/.venv/bin/python}"   # websockets/numpy/zmq/yaml があれば何でもよい
export XDG_RUNTIME_DIR="${XDG_RUNTIME_DIR:-/run/user/$(id -u)}"
exec "$PY" -u "$HERE/ai_boss.py" "$@"
