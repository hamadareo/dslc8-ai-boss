#!/usr/bin/env bash
# WSL 用: WSLg の PulseAudio とは別に、テスト専用の PulseAudio を起動する (動いていればそのまま)。
#   ★ 2026-10-08 自作PC: 試合中の CPU 負荷 (10〜17 / 24 コア) で WSLg の PulseAudio が接続を断るようになり
#     (Connection refused)、端末3 のマイク (arecord -D pulse) が落ちた。直すには WSL ごと再起動するしかなかった。
#   端末3 と AI 部長の声は仮想の装置 (null-sink) どうしでつなぐだけで、本物のスピーカー・マイクは使わない
#   (Mac で聞く音は listen.sh が parec で取り出して ssh で送る)。なので WSLg の音声が無くてよい。
#   使う側は PULSE_SERVER=unix:/run/ai_boss_pulse/native を付ける (terminal4.sh / listen.sh が付ける)。
set -u
D=/run/ai_boss_pulse; SOCK=$D/native; LOG=$HOME/ai_boss_local/pulse.log
mkdir -p "$D" "$HOME/ai_boss_local"
if PULSE_SERVER=unix:$SOCK pactl info >/dev/null 2>&1; then
  echo "unix:$SOCK"; exit 0
fi
rm -f "$SOCK"
# -n: 既定の設定 (本物の装置を探す) を読まない。必要な物だけ読み込む。--exit-idle-time=-1: 使われていなくても止まらない
# ★ /run/user/0/pulse は WSLg が作るリンクで、PID ファイルが作れず起動に失敗する → 自分の置き場所を使う
mkdir -p "$D/xdg"; chmod 700 "$D/xdg"
XDG_RUNTIME_DIR="$D/xdg" PULSE_RUNTIME_PATH="$D/xdg" pulseaudio --daemonize=yes -n --use-pid-file=no --exit-idle-time=-1 --disallow-exit --disallow-module-loading=no \
  --log-target=file:"$LOG" --high-priority=yes \
  --load="module-native-protocol-unix socket=$SOCK auth-anonymous=1" \
  --load="module-null-sink sink_name=ai_boss_idle sink_properties=device.description=idle rate=24000 channels=1" \
  >/dev/null 2>&1
for i in $(seq 1 25); do
  PULSE_SERVER=unix:$SOCK pactl info >/dev/null 2>&1 && { echo "unix:$SOCK"; exit 0; }
  sleep 0.2
done
echo "[pulse] 自前の PulseAudio を起動できませんでした ($LOG)" >&2
exit 1
