#!/usr/bin/env bash
# 端末3 (voice_dialogue.py) を、マイク/スピーカーだけ AI 部長用の仮想デバイスにして起動する。
# 端末3 のコード・設定は一切変えない (環境変数 VOICE_PIPEWIRE_MIC_TARGET / VOICE_PIPEWIRE_SPEAKER_TARGET を渡すだけ)。
#
#   bash run_terminal3.sh [voice_dialogue.py のオプション…]
#   T3_DIR=~/dslc8/別のフォルダ bash run_terminal3.sh      端末3 のフォルダを変える時
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
T3_DIR="${T3_DIR:-$HOME/dslc8/robot}"
export XDG_RUNTIME_DIR="${XDG_RUNTIME_DIR:-/run/user/$(id -u)}"
if ! pactl list short sources | awk '{print $2}' | grep -qx ai_boss_mic; then
  echo "[t3] 仮想デバイスがありません。先に: bash $HERE/setup_audio.sh up"; exit 2
fi
mkdir -p "$HERE/logs"
LOG="$HERE/logs/terminal3_$(date +%Y%m%d_%H%M%S).log"
echo "[t3] 端末3: $T3_DIR  (マイク=ai_boss_mic / スピーカー=robot_to_ai_boss)  画面の記録: $LOG"
cd "$T3_DIR"
VOICE_AUDIO_BACKEND=pipewire VOICE_PIPEWIRE_MIC_TARGET=ai_boss_mic VOICE_PIPEWIRE_SPEAKER_TARGET=robot_to_ai_boss \
  .venv/bin/python -u src/mjlab_ctrl/voice_dialogue.py "$@" 2>&1 | tee "$LOG"
