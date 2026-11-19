#!/usr/bin/env bash
# この Mac のスピーカーで、Linux の PC (AI_BOSS_REMOTE) の部長と店長の声を聞く (操作画面だけを別に起動した時用。terminal4_mac.sh は自分で鳴らす)。
#   bash ~/dslc8/ai_boss_tester/listen_mac.sh      (AI_BOSS_REMOTE=user@host で接続先を指定)。切れたら 3 秒後につなぎ直す。Ctrl-C で終了
REMOTE="${AI_BOSS_REMOTE:-}"
[ -n "$REMOTE" ] || { echo "AI_BOSS_REMOTE=user@host (操作画面を動かす Linux の PC) を指定してください" >&2; exit 2; }
HERE="$(cd "$(dirname "$0")" && pwd)"
PY="${MAC_PY:-$HOME/dslc8/robot/.venv/bin/python}"
while true; do
  ssh -o ServerAliveInterval=5 "$REMOTE" 'export XDG_RUNTIME_DIR=/run/user/$(id -u) PATH="$HOME/.local/pulse/usr/bin:$PATH";
    for i in $(seq 1 30); do pactl list short sinks | grep -q ai_boss_listen && break; sleep 1; done;
    exec parec -d ai_boss_listen.monitor --rate=24000 --channels=1 --format=s16le --raw --latency-msec=50' \
    | "$PY" "$HERE/mac_play.py"
  echo "[listen] 音が切れました。3 秒後につなぎ直します"; sleep 3
done
