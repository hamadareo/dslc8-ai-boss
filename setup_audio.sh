#!/usr/bin/env bash
# AI 部長と端末3 をつなぐ仮想の音声デバイスを作る / 消す (PipeWire / pactl)。端末3 のコードは変えない。
#
#   bash setup_audio.sh up        作る (何度実行してもよい)
#   bash setup_audio.sh up --monitor   作る + 両方の声を GPUサーバー のヘッドセットでも聞けるようにする
#   bash setup_audio.sh headset-off   ヘッドセットで聞くのをやめる
#   bash setup_audio.sh down      消す (ヘッドセットの既定は元のまま)
#   bash setup_audio.sh status    今の状態
#
#   AI 部長の声  → ai_boss_to_robot (sink) → ai_boss_mic (source)  … 端末3 のマイク (VOICE_PIPEWIRE_MIC_TARGET)
#   端末3 の声   → robot_to_ai_boss (sink) → その monitor           … AI 部長の耳
#   両方の声     → ai_boss_listen (sink)                            … ターミナル4 (Mac の terminal4_mac.sh) で聞く用
set -euo pipefail
export XDG_RUNTIME_DIR="${XDG_RUNTIME_DIR:-/run/user/$(id -u)}"
STATE="$(cd "$(dirname "$0")" && pwd)/.audio_modules"

loaded() { pactl list short sinks | awk '{print $2}' | grep -qx "$1"; }

up() {
  if ! loaded ai_boss_to_robot; then
    pactl load-module module-null-sink sink_name=ai_boss_to_robot rate=24000 channels=1 \
      sink_properties=device.description=AI部長の声_端末3のマイクへ >>"$STATE"
  fi
  if ! pactl list short sources | awk '{print $2}' | grep -qx ai_boss_mic; then
    pactl load-module module-remap-source master=ai_boss_to_robot.monitor source_name=ai_boss_mic \
      source_properties=device.description=AI部長マイク >>"$STATE"
  fi
  if ! loaded robot_to_ai_boss; then
    pactl load-module module-null-sink sink_name=robot_to_ai_boss rate=24000 channels=1 \
      sink_properties=device.description=店長の声_AI部長の耳へ >>"$STATE"
  fi
  if ! loaded ai_boss_listen; then         # 聞く用: 両方の声を 1 本にまとめる (どこにも鳴らさない。聞く側が取りに来る)
    pactl load-module module-null-sink sink_name=ai_boss_listen rate=24000 channels=1 \
      sink_properties=device.description=AI部長テスト_聞く用 >>"$STATE"
    pactl load-module module-loopback source=ai_boss_to_robot.monitor sink=ai_boss_listen latency_msec=40 >>"$STATE"
    pactl load-module module-loopback source=robot_to_ai_boss.monitor sink=ai_boss_listen latency_msec=40 >>"$STATE"
  fi
  if [ "${1:-}" = "--monitor" ]; then
    HS=$(pactl get-default-sink)
    case "$HS" in ai_boss_to_robot|robot_to_ai_boss) echo "[audio] 既定の出力が仮想デバイスです。ヘッドセットを既定に戻してください"; exit 1;; esac
    if ! pactl list short modules | grep -q "source=ai_boss_to_robot.monitor sink=$HS"; then
      pactl load-module module-loopback source=ai_boss_to_robot.monitor sink="$HS" latency_msec=60 >>"$STATE"
      pactl load-module module-loopback source=robot_to_ai_boss.monitor sink="$HS" latency_msec=60 >>"$STATE"
    fi
    echo "[audio] 両方の声を $HS でも聞けます"
  fi
  status
}

down() {
  # 自分が読み込んだモジュールだけを外す (名前でも確かめる)
  for id in $(pactl list short modules | grep -E "ai_boss_to_robot|robot_to_ai_boss|ai_boss_mic|ai_boss_listen" | awk '{print $1}' | sort -rn); do
    pactl unload-module "$id" || true
  done
  rm -f "$STATE"
  status
}

status() {
  echo "[audio] 仮想デバイス:"
  pactl list short sinks | grep -E "ai_boss_to_robot|robot_to_ai_boss|ai_boss_listen" || echo "  (sink なし)"
  pactl list short sources | grep -E "ai_boss_mic" || echo "  (ai_boss_mic なし)"
  echo "[audio] 既定: 出力=$(pactl get-default-sink)  入力=$(pactl get-default-source)"
}

case "${1:-status}" in
  up) shift; up "${1:-}";;
  down) down;;
  headset-off)
    for id in $(pactl list short modules | grep module-loopback | grep -E "sink=alsa_output" | grep -E "ai_boss_to_robot|robot_to_ai_boss" | awk '{print $1}'); do
      pactl unload-module "$id"; done; status;;
  status) status;;
  *) echo "使い方: bash setup_audio.sh up [--monitor] | headset-off | down | status"; exit 2;;
esac
