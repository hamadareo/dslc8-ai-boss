#!/usr/bin/env bash
# ターミナル4 (テスト専用・本番では使わない): AI 部長役の操作画面 (ウェブ) を GPUサーバー で起動する。
#   ターミナル1・2 (sim)・ターミナル3 (いつもの voice_dialogue.py) はいつもどおり起動しておく。
#   画面: http://localhost:8765/  (この Mac からは terminal4_mac.sh で開く)
#
# 部長の回の間だけ、端末3 の音声を AI 部長につなぐ。回が終われば / このターミナルを閉じれば、ヘッドセットに戻す。
set -u
HERE="$(cd "$(dirname "$0")" && pwd)"
export XDG_RUNTIME_DIR="${XDG_RUNTIME_DIR:-/run/user/$(id -u)}"
# pactl/pacat/parec が入っていない PC (管理者権限なしで ~/.local/pulse に展開した物) も使えるように
[ -x "$HOME/.local/pulse/usr/bin/pactl" ] && export PATH="$HOME/.local/pulse/usr/bin:$PATH"
# WSL: WSLg の PulseAudio は負荷で落ちるので、テスト専用の PulseAudio を使う (local/own_pulse.sh。AI_BOSS_OWN_PULSE=0 で WSLg のまま)
if [ -d /mnt/wslg ] && [ "${AI_BOSS_OWN_PULSE:-1}" != "0" ]; then
  PS_=$(bash "$HERE/local/own_pulse.sh") && export PULSE_SERVER="$PS_" && echo "[ターミナル4] 音声: テスト専用の PulseAudio ($PS_)"
fi
if ss -ltn 2>/dev/null | grep -q "127.0.0.1:${PANEL_PORT:-8765} "; then
  echo "[ターミナル4] すでに操作画面が動いています (http://localhost:${PANEL_PORT:-8765}/)"; exit 1
fi
# 頭・耳・声を LAN の別の PC (この操作画面を開く Mac。local/start_mac_brain.sh) で動かす時: AI_BOSS_BRAIN_HOST=<その PC の IP>
#   (terminal4_mac.sh が自動で渡す。モデルは、その PC の LM Studio で読み込み済みの物を自動で使う)
if [ -n "${AI_BOSS_BRAIN_HOST:-}" ]; then
  H="$AI_BOSS_BRAIN_HOST"
  export AI_BOSS_ENGINE=local AI_BOSS_LLM_URL="http://$H:1234/v1" AI_BOSS_STT_URL="http://$H:8771" AI_BOSS_TTS_URL="http://$H:50021"
  for u in "$AI_BOSS_LLM_URL/models" "$AI_BOSS_STT_URL/health" "$AI_BOSS_TTS_URL/version"; do
    curl -s -m 4 -o /dev/null "$u" || echo "[ターミナル4] ⚠ $u に届きません (頭・耳・声の PC で local/start_mac_brain.sh を動かしてください)"
  done
  echo "[ターミナル4] AI 部長の頭・耳・声は $H を使います"
fi
# AI 部長をローカル版 (LM Studio + faster-whisper + VOICEVOX、API 代なし) で動かす: AI_BOSS_ENGINE=local。
#   未指定でも、この PC にローカル版の部品 (~/ai_boss_local) があればローカル版にする (AI_BOSS_ENGINE=openai で Realtime)
#   ★ 2026-10-09 自作PC: WSL では頭が Windows の LM Studio (lms.exe) か llama-cpp-python (llm-venv) なのに、ここでは
#     WSL の中の lms と llama-server しか見ておらず、部長が OpenAI の Realtime で 14 試合動いていた (API 代がかかった)。
# ★ 2026-10-10 頭だけ別の PC (AI_BOSS_LLM_URL_FORCE) と言われたら、それはローカル版 (OpenAI に落ちない)
[ -z "${AI_BOSS_ENGINE:-}" ] && [ -n "${AI_BOSS_LLM_URL_FORCE:-}" ] && export AI_BOSS_ENGINE=local
if [ -z "${AI_BOSS_ENGINE:-}" ] && [ -x "$HOME/ai_boss_local/stt-venv/bin/python" ] \
   && { [ -x "$HOME/.lmstudio/bin/lms" ] || ls /mnt/c/Users/*/.lmstudio/bin/lms.exe >/dev/null 2>&1 \
        || [ -x "$HOME/ai_boss_local/llm-venv/bin/python" ] \
        || ls "$HOME"/ai_boss_local/llama/*/llama-server "$HOME"/ai_boss_local/llama/llama-server >/dev/null 2>&1; }; then
  export AI_BOSS_ENGINE=local
fi
echo "[ターミナル4] AI 部長: $( [ "${AI_BOSS_ENGINE:-openai}" = local ] && echo "ローカル版 (API 代なし)" || echo "OpenAI Realtime (API 代がかかります)")"
if [ "${AI_BOSS_ENGINE:-openai}" = "local" ] && [ -z "${AI_BOSS_BRAIN_HOST:-}" ]; then
  bash "$HERE/local/start_local.sh" || echo "[ターミナル4] ⚠ ローカル版の準備ができていません。AI_BOSS_ENGINE=openai で Realtime 版に戻せます"
  # 頭が別の場所 (WSL から Windows の LM Studio 等) の時は start_local.sh が URL を書いておく
  [ -s "$HOME/ai_boss_local/llm_url" ] && export AI_BOSS_LLM_URL="$(cat "$HOME/ai_boss_local/llm_url")" \
    && echo "[ターミナル4] AI 部長の頭: $AI_BOSS_LLM_URL"
  # ★ 2026-10-10 部長の頭のモデルを、この操作画面の全試合で同じにする (start_local.sh が選んで読み込んだ物。AI_BOSS_LLM_MODEL を
  #   指定した時はそのまま)。以前は試合ごとに「読み込み済みの物」を選び、道具を使えない google/gemma-2-9b になった試合があった
  [ -z "${AI_BOSS_LLM_MODEL:-}" ] && [ -s "$HOME/ai_boss_local/llm_model" ] \
    && export AI_BOSS_LLM_MODEL="$(cat "$HOME/ai_boss_local/llm_model")" \
    && echo "[ターミナル4] AI 部長の頭のモデル: $AI_BOSS_LLM_MODEL (全試合で同じ)"
  # 頭だけ別の PC (terminal4_mac.sh の AI_BOSS_BRAIN=mac_llm)
  [ -n "${AI_BOSS_LLM_URL_FORCE:-}" ] && export AI_BOSS_LLM_URL="$AI_BOSS_LLM_URL_FORCE" \
    && echo "[ターミナル4] AI 部長の頭 (別の PC): $AI_BOSS_LLM_URL"
fi
exec "${AI_BOSS_PY:-$HOME/dslc8/robot/.venv/bin/python}" -u "$HERE/web_panel.py" --port "${PANEL_PORT:-8765}" "$@"
