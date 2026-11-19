#!/usr/bin/env bash
# この Mac で、AI 部長 (ローカル版) の頭・耳・声を、LAN の別の PC (自作PC の WSL など) から使えるように起動する。
#   頭 = LM Studio (1234。部長が使うモデルは llm_pick.py の決まり (道具を使えるモデルだけ・優先の順)。読み込まれていなければ読み込む)
#   耳 = stt_server.py (8771、faster-whisper。Mac は CPU なので small)
#   声 = mac_tts_server.py (50021、Mac の読み上げ say。VOICEVOX と同じ形)
# 動いている物はそのまま。全部そろえば 0 で終わり、最後の行に使うモデル名を出す。
#   bash ~/dslc8/ai_boss_tester/local/start_mac_brain.sh       (AI_BOSS_SAY_VOICE=Eddy 等で声を変える)
# ★ LAN の誰からでも使える状態になる (0.0.0.0 で待つ)。家や研究室の LAN だけで使う
set -u
HERE="$(cd "$(dirname "$0")" && pwd)"
L="$HOME/ai_boss_local"; LMS="$HOME/.lmstudio/bin/lms"
mkdir -p "$L"
# ★ 2026-10-10 部長の頭のモデル (準備ができた時に ~/ai_boss_local/llm_model に書く。terminal4_mac.sh が相手の PC に
#   AI_BOSS_LLM_MODEL として渡し、全試合で同じモデルにする)。前の回の物が残らないよう、先に消す
rm -f "$L/llm_model"
ok() { curl -s -m 2 "$1" >/dev/null; }
[ -x "$LMS" ] || { echo "[mac-brain] LM Studio (lms) がありません。LM Studio を入れて一度起動してください" >&2; exit 1; }
if ! ok http://127.0.0.1:1234/v1/models || ! lsof -nP -iTCP:1234 -sTCP:LISTEN 2>/dev/null | grep -q '\*:1234'; then
  echo "[mac-brain] LM Studio のサーバーを LAN 向けに起動します"
  "$LMS" server stop >/dev/null 2>&1
  "$LMS" server start --port 1234 --bind 0.0.0.0 >/dev/null 2>&1
fi
# ★ 2026-10-10 部長が使うモデル (llm_pick.py の決まり。local_realtime.py が試合ごとに選ぶ物と同じ: AI_BOSS_LLM_MODEL があれば
#   それ、無ければ道具を使えるモデルだけから優先の順 qwen3.5 → qwen2.5-7b-instruct…)。それが読み込まれていなければ読み込む
#   (以前は何も読み込まれていない時だけ、道具を使える 1 つ目)。ほかのモデルは外さない
PICK="$HERE/../llm_pick.py"
# ★ 2026-10-10 --strict: 指定のモデル (AI_BOSS_LLM_MODEL) が LM Studio に無ければ、その名前のまま読み込もうとせずに終わる
M=$(curl -s -m 5 http://127.0.0.1:1234/api/v0/models | python3 "$PICK" --strict)
[ -n "$M" ] || { echo "[mac-brain] LM Studio に部長が使えるモデルがありません (AI_BOSS_LLM_MODEL=${AI_BOSS_LLM_MODEL:-auto}。理由は上の [llm_pick] の行。LM Studio でモデルを入れてください)" >&2; exit 1; }
if ! curl -s -m 5 http://127.0.0.1:1234/api/v0/models | python3 "$PICK" --loaded | grep -qxF "$M"; then
  echo "[mac-brain] モデル $M を読み込みます"
  "$LMS" load "$M" -y >/dev/null 2>&1 || true
fi
if ! ok http://127.0.0.1:8771/health; then
  [ -x "$L/stt-venv/bin/python" ] || { echo "[mac-brain] 耳の準備: python3 -m venv $L/stt-venv && $L/stt-venv/bin/pip install faster-whisper numpy" >&2; exit 1; }
  echo "[mac-brain] 耳 (faster-whisper) を起動します (初回はモデルを取ってくるので数分)"
  (cd "$L" && nohup stt-venv/bin/python -u "$HERE/stt_server.py" --host 0.0.0.0 --port 8771 > "$L/stt.log" 2>&1 &)
fi
# 声: VOICEVOX エンジン (~/ai_boss_local/voicevox/run、部長は青山龍星 = speaker 13) があればそれ、無ければ Mac の読み上げ (say)
VV=$(ls "$L"/voicevox/*/run "$L"/voicevox/run 2>/dev/null | head -1)
if ok http://127.0.0.1:50021/version && [ -n "$VV" ] && curl -s -m 2 http://127.0.0.1:50021/version | grep -q '"say"'; then
  echo "[mac-brain] VOICEVOX があるので、Mac の読み上げを止めて VOICEVOX に替えます"
  P=$(lsof -nP -t -iTCP:50021 -sTCP:LISTEN 2>/dev/null); [ -n "$P" ] && kill $P; sleep 1
fi
if ! ok http://127.0.0.1:50021/version; then
  if [ -n "$VV" ]; then
    echo "[mac-brain] 声 (VOICEVOX、青山龍星) を起動します (初回は 20 秒ほど)"
    (cd "$(dirname "$VV")" && nohup "$VV" --host 0.0.0.0 --port 50021 > "$L/tts.log" 2>&1 &)
  else
    echo "[mac-brain] 声 (Mac の読み上げ ${AI_BOSS_SAY_VOICE:-Reed}) を起動します (VOICEVOX を $L/voicevox に置けば青山龍星になります)"
    (cd "$L" && nohup python3 -u "$HERE/mac_tts_server.py" --host 0.0.0.0 --port 50021 > "$L/tts.log" 2>&1 &)
  fi
fi
for i in $(seq 1 300); do   # VOICEVOX の初回起動・耳のモデルの取得を待つ
  # ★ 2026-10-10 頭は「何かが読み込み済み」ではなく、部長が使うモデル $M が読み込み済みになるまで待つ
  if ok http://127.0.0.1:8771/health && ok http://127.0.0.1:50021/version \
     && curl -s -m 5 http://127.0.0.1:1234/api/v0/models | python3 "$PICK" --loaded | grep -qxF "$M"; then
    echo "$M" > "$L/llm_model"
    # ★ 2026-10-10 ${M} と括弧で囲む: Mac の bash 3.2 は「$M。」の「。」の 1 バイト目まで変数名に読み、set -u で
    #   「M?: unbound variable」で終わっていた (= ここまで来ても 1 で終わり、terminal4_mac.sh は Mac の頭を使わなかった)
    echo "[mac-brain] 準備OK: 頭 = LM Studio (${M}。部長はこのモデルを使う) / 耳 / 声"
    exit 0
  fi
  sleep 2
done
echo "[mac-brain] ⚠ 準備できない部品があります (頭: $(curl -s -m 3 http://127.0.0.1:1234/api/v0/models | grep -c '"loaded"') / 耳: $(ok http://127.0.0.1:8771/health && echo OK || echo NG) / 声: $(ok http://127.0.0.1:50021/version && echo OK || echo NG))" >&2
exit 1
