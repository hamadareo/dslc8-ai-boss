#!/usr/bin/env bash
# この Mac から Linux の PC (AI_BOSS_REMOTE) の操作画面 (http://127.0.0.1:8765/) を見るための転送。切れたら 3 秒後につなぎ直す (Ctrl-C で終了)。
#   bash ~/dslc8/ai_boss_tester/tunnel_mac.sh      (AI_BOSS_REMOTE=user@host で接続先を指定。PANEL_PORT で番号を変える)
REMOTE="${AI_BOSS_REMOTE:-}"
[ -n "$REMOTE" ] || { echo "AI_BOSS_REMOTE=user@host (操作画面を動かす Linux の PC) を指定してください" >&2; exit 2; }
PORT="${PANEL_PORT:-8765}"
while true; do
  ssh -N -o ServerAliveInterval=5 -o ServerAliveCountMax=3 -o ExitOnForwardFailure=yes -o ConnectTimeout=10 \
      -L "$PORT:127.0.0.1:$PORT" "$REMOTE"
  echo "[tunnel] $(date +%H:%M:%S) 転送が切れました。3 秒後につなぎ直します"
  sleep 3
done
