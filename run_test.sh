#!/usr/bin/env bash
# 1 回分のテストをまとめて行う: 仮想音声デバイス → 端末3 (別プロセス) → AI 部長 (5 分) → 端末3 を止める。
#
#   bash run_test.sh [ai_boss.py のオプション…]
#   例) bash run_test.sh --style agree_early
#       bash run_test.sh --style stubborn --monitor      (ヘッドセットで両方の声を聞きながら)
#       T3_ARGS="--barge-in off" bash run_test.sh         (端末3 にオプションを渡す)
#       T3_ENV="VOICE_LULL_MIN_ELAPSED_S=90" bash run_test.sh   (端末3 に環境変数を渡す)
set -uo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
export XDG_RUNTIME_DIR="${XDG_RUNTIME_DIR:-/run/user/$(id -u)}"
MON=""; ARGS=()
for a in "$@"; do if [ "$a" = "--monitor" ]; then MON="--monitor"; else ARGS+=("$a"); fi; done
bash "$HERE/setup_audio.sh" up $MON >/dev/null || exit 1
TS=$(date +%Y%m%d_%H%M%S)
T3LOG="$HERE/logs/terminal3_$TS.log"
mkdir -p "$HERE/logs"
# shellcheck disable=SC2086
env ${T3_ENV:-} bash "$HERE/run_terminal3.sh" ${T3_ARGS:-} > "$T3LOG" 2>&1 &
T3=$!
echo "[test] 端末3 を起動中… (画面の記録: $T3LOG)"
for _ in $(seq 1 90); do
  grep -q "音声対話を開始しました" "$T3LOG" 2>/dev/null && break
  kill -0 $T3 2>/dev/null || { echo "[test] 端末3 が止まりました:"; tail -20 "$T3LOG"; exit 1; }
  sleep 1
done
grep -q "音声対話を開始しました" "$T3LOG" || { echo "[test] 端末3 が開始しません"; tail -20 "$T3LOG"; kill $T3; exit 1; }
if ! grep -q "mic=ai_boss_mic" "$T3LOG"; then      # 端末3 が仮想マイクを使っていなければ止める (ヘッドセットのままだと部長の声が届かない)
  echo "[test] 端末3 のマイクが ai_boss_mic になっていません:"; grep "mic=" "$T3LOG"
  pkill -INT -P $T3; kill -INT $T3; exit 1
fi
sleep 3
bash "$HERE/run_ai_boss.sh" "${ARGS[@]}"
echo "[test] 端末3 を止めます"
pkill -INT -P $T3 2>/dev/null; kill -INT $T3 2>/dev/null; sleep 3
pkill -P $T3 2>/dev/null; kill $T3 2>/dev/null
bash "$HERE/setup_audio.sh" down >/dev/null 2>&1    # テストが終われば仮想デバイスを外す (ふだんはヘッドセットだけ)
echo "[test] 部長側の記録: $(ls -t "$HERE"/logs/ai_boss_*.txt | head -1)"
echo "[test] 端末3 の記録: $T3LOG"
