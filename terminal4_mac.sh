#!/usr/bin/env bash
# この Mac から開くターミナル4 (テスト専用): Linux の PC (AI_BOSS_REMOTE) で AI 部長の操作画面を動かし、この Mac のブラウザで開く。
# 部長と店長の声は、このターミナルを開いている間、この Mac のスピーカーで鳴る。試合の記録 (動画を含む) はこの Mac に保存する。
#   ターミナル1〜3 は Linux の PC でいつもどおり起動しておく (ヘッドセットのまま。部長の回の間だけ AI 部長につながる)。
#
#   AI_BOSS_REMOTE=user@host bash ~/dslc8/ai_boss_tester/terminal4_mac.sh
#   途中の PC を経由する時 (例: 別の Mac の仮想マシンの Ubuntu):
#   AI_BOSS_REMOTE=user@vm-host SSH_JUMP=user@jump-host bash ~/dslc8/ai_boss_tester/terminal4_mac.sh
# Ctrl-C かウィンドウを閉じると、操作画面も音も止まり、Linux の PC の音声はヘッドセットに戻る。
set -u
REMOTE="${AI_BOSS_REMOTE:-}"
[ -n "$REMOTE" ] || { echo "AI_BOSS_REMOTE=user@host (操作画面を動かす Linux の PC) を指定してください" >&2; exit 2; }
# 途中の PC を経由する時: SSH_JUMP=user@jump-host
SSHJ=(ssh -o ServerAliveInterval=5); [ -n "${SSH_JUMP:-}" ] && SSHJ+=(-J "$SSH_JUMP")
RSH="ssh -o ServerAliveInterval=5${SSH_JUMP:+ -J $SSH_JUMP}"
# Windows の WSL の中で動かす時: WSL=Ubuntu-22.04 (ssh の相手は Windows。コマンドは wsl 経由で Ubuntu に渡す)
#   例) AI_BOSS_REMOTE=user@windows-host WSL=Ubuntu-22.04 bash ~/dslc8/ai_boss_tester/terminal4_mac.sh
#      (この時、AI 部長の頭・耳・声はこの Mac の LM Studio 等で動かす。AI_BOSS_BRAIN=openai で Realtime 版)
WRAP=""; RSYNC_PATH=(); RDIR="dslc8/ai_boss_tester"
# ★ 2026-10-10 -u root: 置き場所が /root/dslc8 なので、WSL の既定の利用者が root でなくても root で動かす
if [ -n "${WSL:-}" ]; then
  WRAP="wsl -d $WSL -u root -- "; RSYNC_PATH=(--rsync-path="wsl -d $WSL -u root -- rsync"); RDIR="/root/dslc8/ai_boss_tester"
fi
# AI 部長の頭・耳・声 (ローカル版) をどこで動かすか: AI_BOSS_BRAIN=mac / remote / openai
#   既定 (auto = remote): 相手の PC の部品を使う (LM Studio のある PC = LM Studio、無い PC = llama.cpp + VOICEVOX を GPU で。
#   相手に部品が無ければ OpenAI の Realtime)。mac: この Mac の LM Studio で読み込み済みのモデルを自動で使う
#   (local/start_mac_brain.sh。耳・声もこの Mac)。
BRAIN="${AI_BOSS_BRAIN:-auto}"
[ "$BRAIN" = "auto" ] && BRAIN=remote
BRAIN_ENV=""
# ★ 2026-10-10 頭がこの Mac の時は、部長の頭のモデル (AI_BOSS_LLM_MODEL) と優先の順 (AI_BOSS_LLM_PREFER) も相手の PC に渡す
#   (以前は渡さず、相手の PC の local_realtime.py が自分の決まりで選び直していた。指定のモデルなら、無い時に試合を始めない)
#   (値は相手のシェルに渡る。モデル名・優先の順に使う文字だけならそのまま、他の文字があれば %q で囲む。Mac の bash 3.2 の %q は
#    カンマまで \, にし、WSL (wsl -- env …) ではそれがそのまま残るので、カンマ区切りの AI_BOSS_LLM_PREFER は囲まない)
add_env() {
  [ -n "${2:-}" ] || return 0
  case "$2" in *[!A-Za-z0-9._/,:+=@-]*) BRAIN_ENV="$BRAIN_ENV $1=$(printf %q "$2")";; *) BRAIN_ENV="$BRAIN_ENV $1=$2";; esac
  return 0
}
MACL="$HOME/ai_boss_local"; PICK="$(cd "$(dirname "$0")" && pwd)/llm_pick.py"
if [ "$BRAIN" = "mac" ]; then
  HOST_ONLY="${REMOTE#*@}"
  IFACE=$(route -n get "$HOST_ONLY" 2>/dev/null | awk '/interface:/{print $2}')
  MYIP=$(ipconfig getifaddr "${IFACE:-en0}" 2>/dev/null)
  if bash "$(cd "$(dirname "$0")" && pwd)/local/start_mac_brain.sh" && [ -n "$MYIP" ]; then
    BRAIN_ENV="AI_BOSS_BRAIN_HOST=$MYIP"
    # start_mac_brain.sh が選んで読み込んだモデル (AI_BOSS_LLM_MODEL を指定していれば、それに合う一覧の名前)
    M=$(cat "$MACL/llm_model" 2>/dev/null); M="${M:-${AI_BOSS_LLM_MODEL:-}}"
    add_env AI_BOSS_LLM_MODEL "$M"; add_env AI_BOSS_LLM_PREFER "${AI_BOSS_LLM_PREFER:-}"
    echo "[ターミナル4] AI 部長の頭・耳・声はこの Mac ($MYIP) で動かします${M:+ (頭のモデル $M)}"
  else
    echo "[ターミナル4] ⚠ この Mac で部長の頭・耳・声を用意できませんでした。相手の PC の設定のまま始めます"
  fi
elif [ "$BRAIN" = "mac_llm" ]; then
  # 頭 (LLM) だけこの Mac の LM Studio、耳・声は相手の PC (GPU)。★ 2026-10-10 自作PC: 部長の頭 (gemma-2-9b) と耳・声・sim の
  #   画面が 12GB の GPU を取り合い、部長の返事が 5〜29 秒・時間切れ (120 秒) で黙った。Mac の qwen2.5-7b は 2〜6 秒
  HOST_ONLY="${REMOTE#*@}"
  IFACE=$(route -n get "$HOST_ONLY" 2>/dev/null | awk '/interface:/{print $2}')
  MYIP=$(ipconfig getifaddr "${IFACE:-en0}" 2>/dev/null)
  if [ -n "$MYIP" ] && curl -s -m 4 "http://$MYIP:1234/v1/models" | grep -q '"id"'; then
    # ★ 2026-10-10 AI_BOSS_ENGINE=local も渡す。terminal4.sh は頭の URL をローカル版の時だけ使うので、相手の PC で部品の
    #   自動の判定に漏れると、部長が OpenAI の Realtime で動いていた (API 代がかかる)
    BRAIN_ENV="AI_BOSS_ENGINE=local AI_BOSS_LLM_URL_FORCE=http://$MYIP:1234/v1"
    # ★ 2026-10-10 この Mac の LM Studio で部長が使うモデル (llm_pick.py の決まり。AI_BOSS_LLM_MODEL を指定していればそれ)。
    #   読み込まれていなければ、ここで読み込む (試合の中で読み込みを待たない)
    M=$(curl -s -m 5 http://127.0.0.1:1234/api/v0/models | python3 "$PICK" 2>/dev/null)
    if [ -n "$M" ] && [ -x "$HOME/.lmstudio/bin/lms" ] \
       && ! curl -s -m 5 http://127.0.0.1:1234/api/v0/models | python3 "$PICK" --loaded | grep -qxF "$M"; then
      echo "[ターミナル4] この Mac の LM Studio でモデル $M を読み込みます"
      "$HOME/.lmstudio/bin/lms" load "$M" -y >/dev/null 2>&1 || true
    fi
    add_env AI_BOSS_LLM_MODEL "$M"; add_env AI_BOSS_LLM_PREFER "${AI_BOSS_LLM_PREFER:-}"
    echo "[ターミナル4] AI 部長の頭はこの Mac の LM Studio ($MYIP:1234${M:+、モデル $M})、耳・声は相手の PC で動かします"
  else
    echo "[ターミナル4] ⚠ この Mac の LM Studio (0.0.0.0:1234) に届きません。相手の PC の頭のまま始めます"
  fi
elif [ "$BRAIN" = "openai" ]; then
  BRAIN_ENV="AI_BOSS_ENGINE=openai"
fi
PORT="${PANEL_PORT:-8765}"
HERE="$(cd "$(dirname "$0")" && pwd)"
PY="${MAC_PY:-$HOME/dslc8/robot/.venv/bin/python}"    # sounddevice が入っている Python
printf '\033]0;ターミナル4: AI部長\007'
(
  sleep 3     # 操作画面が仮想デバイスを作るのを待ってから、聞く用の音をこの Mac へ
  if [ -n "$WRAP" ]; then
    "${SSHJ[@]}" "$REMOTE" "${WRAP}bash $RDIR/listen.sh"
  else
  "${SSHJ[@]}" "$REMOTE" 'export XDG_RUNTIME_DIR=/run/user/$(id -u) PATH="$HOME/.local/pulse/usr/bin:$PATH";
    for i in $(seq 1 30); do pactl list short sinks | grep -q ai_boss_listen && break; sleep 1; done;
    exec parec -d ai_boss_listen.monitor --rate=24000 --channels=1 --format=s16le --raw --latency-msec=50'
  fi \
    | "$PY" "$HERE/mac_play.py"
) &
AUDIO=$!
( for i in $(seq 1 30); do curl -s -o /dev/null "http://localhost:$PORT/api/status" && { open "http://localhost:$PORT/"; break; }; sleep 1; done ) &
# 試合の記録 (動画・音声・ログ・分析・改善依頼) を、ターミナル4 を動かしているこの Mac に保存する (20 秒ごとに増えた分を取ってくる)。
# Linux の PC の元のデータは消さない。保存先: ~/dslc8/ai_boss_tester/runs/ と improvements/
SAVE_DIR="${AI_BOSS_SAVE_DIR:-$HERE}"
mkdir -p "$SAVE_DIR/runs" "$SAVE_DIR/videos" "$SAVE_DIR/improvements"
( while true; do
    rsync -a -e "$RSH" "${RSYNC_PATH[@]}" --update --exclude '*.raw' --exclude '*.mp4' "$REMOTE:$RDIR/runs/" "$SAVE_DIR/runs/" 2>/dev/null
    rsync -a -e "$RSH" "${RSYNC_PATH[@]}" --update "$REMOTE:$RDIR/videos/" "$SAVE_DIR/videos/" 2>/dev/null      # 動画は 1 か所 (videos/) に
    rsync -a -e "$RSH" "${RSYNC_PATH[@]}" --update "$REMOTE:$RDIR/improvements/" "$SAVE_DIR/improvements/" 2>/dev/null
    sleep 20
  done ) &
SYNC=$!
cleanup() { kill "$AUDIO" "$SYNC" 2>/dev/null; pkill -P "$AUDIO" 2>/dev/null; pkill -P "$SYNC" 2>/dev/null; pkill -P $$ 2>/dev/null
  rsync -a -e "$RSH" "${RSYNC_PATH[@]}" --update --exclude '*.raw' --exclude '*.mp4' "$REMOTE:$RDIR/runs/" "$SAVE_DIR/runs/" 2>/dev/null
  rsync -a -e "$RSH" "${RSYNC_PATH[@]}" --update "$REMOTE:$RDIR/videos/" "$SAVE_DIR/videos/" 2>/dev/null; }
trap cleanup EXIT INT TERM HUP
for i in $(seq 1 15); do lsof -nP -iTCP:"$PORT" -sTCP:LISTEN >/dev/null 2>&1 || break; sleep 1; done   # 前のターミナル4 の転送が残っていれば待つ
echo "[ターミナル4] $REMOTE で操作画面を起動します → この Mac のブラウザで http://localhost:$PORT/ が開きます"
echo "              音はこの Mac のスピーカーから。試合の記録はこの Mac の $SAVE_DIR/runs/、動画は $SAVE_DIR/videos/ に保存。Ctrl-C で終了"
# 操作画面への転送は、本体の ssh とは別の ssh で張り、切れたらつなぎ直す (★ 2026-10-09: 本体の ssh (-t、遠くでコマンドを
#   動かしている) に転送を相乗りさせると、しばらくして接続を受け付けなくなり、ブラウザの通信が「接続中」のまま固まった)
( while true; do
    "${SSHJ[@]}" -N -o ServerAliveCountMax=3 -o ExitOnForwardFailure=yes -L "$PORT:127.0.0.1:$PORT" "$REMOTE" 2>/dev/null
    sleep 3
  done ) &
TUNNEL=$!
# OpenAI の料金の見張り (★ 2026-10-09 利用者「予想外の残高減りだったら、こちらに知らせるように」): 管理画面の
#   /api/cost に新しい ⚠ が出たら、この Mac の通知 (と音) で知らせる。1 分ごと
( seen=""; while true; do
    sleep 60
    A=$(curl -s -m 8 "http://localhost:$PORT/api/cost" | python3 -c 'import json,sys
try: print("\n".join(json.load(sys.stdin).get("alerts") or []))
except Exception: pass' 2>/dev/null)
    [ -z "$A" ] && continue
    while IFS= read -r line; do
      case "$seen" in *"|$line|"*) continue;; esac
      seen="$seen|$line|"
      osascript -e "display notification \"$(printf %s "$line" | tr -d '"\\')\" with title \"AI部長テスト: OpenAI の料金\" sound name \"Basso\"" 2>/dev/null
      echo "[ターミナル4] ⚠ OpenAI の料金: $line"
    done <<< "$A"
  done ) &
COSTW=$!
trap 'kill $TUNNEL $COSTW 2>/dev/null; pkill -P $TUNNEL 2>/dev/null; pkill -P $COSTW 2>/dev/null; cleanup' EXIT INT TERM HUP
if [ -n "$WRAP" ]; then
  "${SSHJ[@]}" -t "$REMOTE" "${WRAP}env AI_BOSS_SAVE_NOTE=Mac:$SAVE_DIR $BRAIN_ENV bash $RDIR/terminal4.sh"
else
"${SSHJ[@]}" -t "$REMOTE" "AI_BOSS_SAVE_NOTE=$(printf %q "この Mac の $SAVE_DIR/ (記録 runs/・動画 videos/)") $BRAIN_ENV bash ~/dslc8/ai_boss_tester/terminal4.sh"
fi
