#!/bin/bash
# ★ 2026-10-10 offline: local/start_local.sh の「WSL の中から Windows の LM Studio (lms.exe) を使う」部分 (自作PC) を、
#   偽の lms.exe / LM Studio (/api/v0/models) / nvidia-smi で動かす。部長の頭のモデルを llm_pick.py の決まりで選び、
#   読み込まれていなければ他を外してから読み込み、~/ai_boss_local/llm_model に書くか (ネット・本物の LM Studio は使わない)
#   bash tests/offline/t1010c/shtest/harness.sh     (python は $PY。既定 python3)
source "$(cd "$(dirname "$0")" && pwd)/common.sh"
start_server
extract 'WANT=\$\("\$WLMS" ls --json' '\[ -n "\$WANT" \] && echo "\$WANT" > "\$L/llm_model"' "$W/snippet.sh"
LOAD="--gpu max --context-length 8192 -y"

echo "google/gemma-2-9b" > "$FAKE_STATE"
echo "== case 1: gemma loaded (today), auto"
run_snippet "$W/snippet.sh" auto
check_case "case 1" qwen2.5-7b-instruct-1m qwen2.5-7b-instruct-1m "unload unload --all;load load qwen2.5-7b-instruct-1m $LOAD;"

echo "== case 2: qwen already loaded, auto (no reload expected)"
run_snippet "$W/snippet.sh" auto
check_case "case 2" qwen2.5-7b-instruct-1m qwen2.5-7b-instruct-1m ""

echo "== case 3: explicit AI_BOSS_LLM_MODEL=gemma while qwen loaded"
run_snippet "$W/snippet.sh" gemma
check_case "case 3" google/gemma-2-9b google/gemma-2-9b "unload unload --all;load load google/gemma-2-9b $LOAD;"

echo "== case 4: nothing loaded, auto"
: > "$FAKE_STATE"
run_snippet "$W/snippet.sh" auto
check_case "case 4" qwen2.5-7b-instruct-1m qwen2.5-7b-instruct-1m "load load qwen2.5-7b-instruct-1m $LOAD;"
finish
