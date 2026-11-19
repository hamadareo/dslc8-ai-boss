#!/usr/bin/env bash
# AI 部長のローカル版の部品を、この PC で起動する。動いている物はそのまま。全部そろえば 0 で終わる。
#   頭  (1234): LM Studio があれば LM Studio (GPUサーバー)、無ければ llama.cpp の llama-server (自作PC の WSL、GPU)
#   耳  (8771): stt_server.py (faster-whisper。GPU があれば large-v3-turbo)
#   声 (50021): VOICEVOX (Docker があれば Docker、無ければ ~/ai_boss_local/voicevox の GPU 版をそのまま)
# モデル: AI_BOSS_LLM_MODEL (既定 auto = LM Studio は llm_pick.py の決まり (道具を使えるモデルだけ・優先の順
#   AI_BOSS_LLM_PREFER、既定 qwen3.5 → qwen2.5-7b-instruct の順。★ 2026-10-10 直した) で選んで読み込み、~/ai_boss_local/llm_model に書く。
#   llama-server は ~/ai_boss_local/models の .gguf)
set -u
HERE="$(cd "$(dirname "$0")" && pwd)"
L="$HOME/ai_boss_local"; LMS="$HOME/.lmstudio/bin/lms"
MODEL="${AI_BOSS_LLM_MODEL:-auto}"
ok() { curl -s -m 2 "$1" >/dev/null; }
GPU=0; command -v nvidia-smi >/dev/null && nvidia-smi -L >/dev/null 2>&1 && GPU=1

if ! ok http://127.0.0.1:8771/health; then
  echo "[local] 文字起こしを起動します (faster-whisper、初回は 30 秒ほど)"
  (cd "$L" && nohup stt-venv/bin/python -u "$HERE/stt_server.py" --port 8771 > "$L/stt.log" 2>&1 &)
fi

if ! ok http://127.0.0.1:50021/version; then
  VV=$(ls "$L"/voicevox/*/run "$L"/voicevox/run 2>/dev/null | head -1)
  if command -v docker >/dev/null && timeout 8 docker info >/dev/null 2>&1; then
    # GPU 版 (nvidia-latest) は GPUサーバー の RTX PRO 6000 (Blackwell) で「推論に失敗しました」になる (2026-10-08)。CPU 版で 1 文 0.6 秒
    echo "[local] VOICEVOX (Docker) を起動します"
    docker start ai_boss_voicevox >/dev/null 2>&1 || docker run -d --name ai_boss_voicevox --restart unless-stopped \
      -p 127.0.0.1:50021:50021 voicevox/voicevox_engine:cpu-latest >/dev/null
  elif [ -n "$VV" ]; then
    G=""; [ "$GPU" = 1 ] && G="--use_gpu"
    echo "[local] VOICEVOX ($( [ -n "$G" ] && echo GPU || echo CPU)) を起動します"
    (cd "$(dirname "$VV")" && nohup "$VV" $G --host 127.0.0.1 --port 50021 > "$L/voicevox.log" 2>&1 &)
  else
    echo "[local] ⚠ VOICEVOX がありません (Docker も ~/ai_boss_local/voicevox も無い)" >&2
  fi
fi

# 頭の URL (terminal4.sh が読む。無ければ http://127.0.0.1:1234/v1)。★ 2026-10-10 頭が別の PC の時も先に消す
#   (以前は消すのが下の分かれ道の後で、前の回の Windows の LM Studio の URL が残り、terminal4.sh がそれを読んでいた)
rm -f "$L/llm_url"
# ★ 2026-10-10 部長の頭のモデル (この PC で頭を動かす時、選んで読み込んだ物。terminal4.sh が AI_BOSS_LLM_MODEL にして、
#   全試合で同じモデルにする)。前の回の物が残らないよう、ここで先に消す
rm -f "$L/llm_model"
# 頭のモデルを選ぶ決まり (道具を使えるモデルだけ・優先の順 qwen3.5 → qwen2.5-7b-instruct…。local_realtime.py と同じ。標準ライブラリだけ)
PICK="$HERE/../llm_pick.py"
# WSL の中: Windows 側に LM Studio (lms.exe) があればそれを使う (自作PC。GPU は Windows の LM Studio が使う)
WLMS=$(ls /mnt/c/Users/*/.lmstudio/bin/lms.exe 2>/dev/null | head -1)

if [ -n "${AI_BOSS_LLM_URL_FORCE:-}" ]; then
  # 頭は別の PC (terminal4.sh が AI_BOSS_LLM_URL にする)。この PC では頭を起動・読み込みしない (GPU を耳と声に空ける)
  # ★ 2026-10-10 Windows の LM Studio に前の回のモデルが載ったままだと GPU を取り合う (部長の耳・声・sim の画面と)。外しておく
  #   (頭がその Windows の LM Studio 自身 (:1235 / 127.0.0.1) の時・AI_BOSS_UNLOAD_WIN_LMS=0 の時は外さない)
  if [ -n "$WLMS" ] && [ "${AI_BOSS_UNLOAD_WIN_LMS:-1}" != "0" ]; then
    case "$AI_BOSS_LLM_URL_FORCE" in
      *:1235/*|*:1235|*127.0.0.1*|*localhost*) ;;
      *) echo "[local] Windows の LM Studio のモデルを外します (頭は別の PC。GPU を空ける)"
         timeout 30 "$WLMS" unload --all >/dev/null 2>&1 || true ;;
    esac
  fi
  for i in $(seq 1 120); do
    ok http://127.0.0.1:8771/health && ok http://127.0.0.1:50021/version \
      && curl -s -m 3 "$AI_BOSS_LLM_URL_FORCE/models" | grep -q '"id"' && {
      echo "[local] 準備OK: 頭 (別の PC $AI_BOSS_LLM_URL_FORCE) / 文字起こし / VOICEVOX"; exit 0; }
    sleep 2
  done
  echo "[local] ⚠ 準備できない部品があります (頭は $AI_BOSS_LLM_URL_FORCE)" >&2; exit 1
fi

LLAMA=$(ls "$L"/llama/*/llama-server "$L"/llama/llama-server 2>/dev/null | head -1)
# 配布の llama-server は Ubuntu 24.04 (glibc 2.38) 用で、22.04 の WSL では動かない (2026-10-08 自作PC)。動かなければ
#   llama-cpp-python (CUDA 版、~/ai_boss_local/llm-venv) のサーバーを使う
if [ -n "$LLAMA" ] && ! LD_LIBRARY_PATH="$(dirname "$LLAMA")" "$LLAMA" --version >/dev/null 2>&1; then LLAMA=""; fi
PYLLM=""; PYLIBS=$(ls -d "$L"/llm-venv/lib/python3*/site-packages/nvidia/*/lib 2>/dev/null | tr "\n" ":")
[ -x "$L/llm-venv/bin/python" ] && LD_LIBRARY_PATH="${PYLIBS}/usr/lib/wsl/lib" "$L/llm-venv/bin/python" -c "import llama_cpp.server" 2>/dev/null \
  && PYLLM="$L/llm-venv/bin/python"
if [ -z "$(command -v "$LMS" 2>/dev/null)" ] && [ ! -x "$LMS" ] && [ -n "$WLMS" ]; then
  # Windows の LM Studio を LAN 向け (0.0.0.0:1235) に起動し、WSL からは Windows の LAN の IP で使う
  #   (WSL の NAT のゲートウェイ (172.x) からは Windows のファイアウォールで届かない。2026-10-08)
  WIP=$(cmd.exe /c ipconfig 2>/dev/null | tr -d '\r' | awk -F': ' '/IPv4/{print $2}' | grep -v '^172\.' | head -1)
  WURL="http://${WIP:-127.0.0.1}:1235/v1"
  if ! curl -s -m 3 "$WURL/models" >/dev/null; then
    echo "[local] Windows の LM Studio のサーバーを起動します ($WURL)"
    "$WLMS" server start --port 1235 --bind 0.0.0.0 >/dev/null 2>&1
  fi
  # ★ 2026-10-10 部長の頭のモデルを試合ごとに変えない (llm_pick.py の決まり: AI_BOSS_LLM_MODEL があればそれ。無ければ
  #   道具を使えるモデルだけから優先の順)。以前は何も読み込まれていない時だけ選んでいて (道具を使える物 → 大きい物)、
  #   前に読み込まれた google/gemma-2-9b (道具を使えない) が載ったまま 3 試合使われた (31〜59 点。すぐ折れる・道具の名前を読む)。
  #   選んだ物が読み込まれていなければ、他のモデルを外してから (12GB の GPU を耳・声・sim の画面と分ける) 読み込む
  WANT=$("$WLMS" ls --json 2>/dev/null | python3 "$PICK" --want "$MODEL")
  if [ -n "$WANT" ] && ! curl -s -m 5 "${WURL%/v1}/api/v0/models" | python3 "$PICK" --loaded | grep -qxF "$WANT"; then
    if curl -s -m 5 "${WURL%/v1}/api/v0/models" | grep -q '"state": *"loaded"'; then
      echo "[local] Windows の LM Studio のモデルを外します ($WANT を読み込むため。GPU を空ける)"
      timeout 30 "$WLMS" unload --all >/dev/null 2>&1 || true
      sleep 2
    fi
    # GPU の空きに全部載る物から選び直す (外した後の空きで。載る物が無ければ、道具を使える一番小さい物)
    FREE=$(nvidia-smi --query-gpu=memory.free --format=csv,noheader,nounits 2>/dev/null | head -1)
    M=$("$WLMS" ls --json 2>/dev/null | python3 "$PICK" --want "$MODEL" ${FREE:+--free-mb "$FREE"})
    if [ -n "$M" ]; then
      echo "[local] Windows の LM Studio でモデル $M を読み込みます (GPU の空き ${FREE:-?}MB)"
      "$WLMS" load "$M" --gpu max --context-length 8192 -y >/dev/null 2>&1 || true
      WANT="$M"
    fi
  fi
  [ -n "$WANT" ] && echo "$WANT" > "$L/llm_model" && echo "[local] 部長の頭のモデル: $WANT (全試合で同じ)"
  echo "$WURL" > "$L/llm_url"
  llm_ready() { curl -s -m 3 "${WURL%/v1}/api/v0/models" | grep -q '"state": *"loaded"'; }
elif [ -x "$LMS" ]; then
  if ! ok http://127.0.0.1:1234/v1/models; then
    echo "[local] LM Studio のサーバーを起動します"; "$LMS" server start --port 1234 >/dev/null 2>&1
  fi
  llm_ready() { curl -s -m 3 http://127.0.0.1:1234/api/v0/models | grep -q '"state": *"loaded"'; }
  # ★ 2026-10-10 部長の頭のモデルを試合ごとに変えない (llm_pick.py の決まり: AI_BOSS_LLM_MODEL があればそれ。無ければ道具を
  #   使えるモデルだけから優先の順)。選んだ物が読み込まれていなければ読み込む (以前は何も読み込まれていない時だけ、道具を使える
  #   1 つ目)。他のモデルは外さない (GPUサーバー の GPU は大きい)
  M=$(curl -s -m 5 http://127.0.0.1:1234/api/v0/models | python3 "$PICK" --want "$MODEL")
  if [ -n "$M" ] && ! curl -s -m 5 http://127.0.0.1:1234/api/v0/models | python3 "$PICK" --loaded | grep -qxF "$M"; then
    echo "[local] モデル $M を読み込みます (1 分ほど)"
    "$LMS" load "$M" --identifier "$M" --gpu max --context-length 16384 -y >/dev/null 2>&1 || true
  fi
  [ -n "$M" ] && echo "$M" > "$L/llm_model" && echo "[local] 部長の頭のモデル: $M (全試合で同じ)"
elif [ -n "$LLAMA" ] || [ -n "$PYLLM" ]; then
  GG=$( [ "$MODEL" != "auto" ] && ls "$L"/models/"$MODEL"*.gguf 2>/dev/null | head -1 || true )
  [ -n "$GG" ] || GG=$(ls -S "$L"/models/*.gguf 2>/dev/null | head -1)
  if ! ok http://127.0.0.1:1234/v1/models; then
    [ -n "$GG" ] || { echo "[local] ⚠ $L/models に .gguf がありません" >&2; exit 1; }
    NAME=$(basename "$GG" .gguf)
    echo "[local] llama.cpp ($( [ "$GPU" = 1 ] && echo GPU || echo CPU)) で $NAME を起動します"
    if [ -n "$LLAMA" ]; then
      # --jinja: 道具 (関数) の呼び出しをモデルの書式で。-ngl 99: 全部の層を GPU へ。--reasoning-budget 0: 考える文を書かせない
      (cd "$(dirname "$LLAMA")" && LD_LIBRARY_PATH="$(dirname "$LLAMA"):${LD_LIBRARY_PATH:-}" nohup "$LLAMA" -m "$GG" \
         --alias "$NAME" --host 127.0.0.1 --port 1234 -ngl 99 -c 16384 --jinja --reasoning-budget 0 > "$L/llama.log" 2>&1 &)
    else
      # llama-cpp-python: --n_gpu_layers -1 で全部の層を GPU へ。CUDA の .so は pip の nvidia-* から
      (cd "$L" && LD_LIBRARY_PATH="${PYLIBS}/usr/lib/wsl/lib:${LD_LIBRARY_PATH:-}" nohup "$PYLLM" -m llama_cpp.server --model "$GG" \
         --model_alias "$NAME" --host 127.0.0.1 --port 1234 --n_gpu_layers -1 --n_ctx 16384 > "$L/llama.log" 2>&1 &)
    fi
  fi
  llm_ready() { curl -s -m 3 http://127.0.0.1:1234/v1/models | grep -q '"id"'; }
else
  echo "[local] ⚠ 頭 (LM Studio も llama.cpp も) がありません" >&2
  llm_ready() { false; }
fi

for i in $(seq 1 120); do
  ok http://127.0.0.1:8771/health && ok http://127.0.0.1:50021/version && llm_ready && {
    echo "[local] 準備OK: 頭 / 文字起こし / VOICEVOX"; exit 0; }
  sleep 2
done
echo "[local] ⚠ 準備できない部品があります (頭: $(llm_ready && echo OK || echo NG) / 文字起こし: $(ok http://127.0.0.1:8771/health && echo OK || echo NG) / VOICEVOX: $(ok http://127.0.0.1:50021/version && echo OK || echo NG))" >&2
exit 1
