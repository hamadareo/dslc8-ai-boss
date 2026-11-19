#!/bin/bash
# ★ 2026-10-10 offline: local/start_local.sh の「この PC の LM Studio (lms) を使う」部分 (lmsbox) を、偽の lms / LM Studio で動かす。
#   部長の頭のモデルを llm_pick.py の決まりで選び、読み込まれていなければ読み込み (他は外さない)、llm_model に書くか。
#   本物の 127.0.0.1:1234 は偽の LM Studio の番号に替えて試す (ネット・本物の LM Studio は使わない)
#   bash tests/offline/t1010c/shtest/harness2.sh    (python は $PY。既定 python3)
source "$(cd "$(dirname "$0")" && pwd)/common.sh"
start_server
extract 'M=\$\(curl -s -m 5 http://127\.0\.0\.1:1234/api/v0/models \| python3 "\$PICK" --want' \
        '\[ -n "\$M" \] && echo "\$M" > "\$L/llm_model"' "$W/lmsbox_orig.sh"
sed "s#http://127.0.0.1:1234#http://127.0.0.1:$PORT#g" "$W/lmsbox_orig.sh" > "$W/snippet_lmsbox.sh"
LOAD="--gpu max --context-length 16384 -y"

echo "google/gemma-2-9b" > "$FAKE_STATE"
echo "== lmsbox case 1: gemma loaded, auto"
run_snippet "$W/snippet_lmsbox.sh" auto
check_case "lmsbox case 1" qwen2.5-7b-instruct-1m qwen2.5-7b-instruct-1m \
  "load load qwen2.5-7b-instruct-1m --identifier qwen2.5-7b-instruct-1m $LOAD;"

echo "== lmsbox case 2: qwen loaded, auto"
run_snippet "$W/snippet_lmsbox.sh" auto
check_case "lmsbox case 2" qwen2.5-7b-instruct-1m qwen2.5-7b-instruct-1m ""

echo "== lmsbox case 3: explicit qwen2.5-7b-instruct-1m"
run_snippet "$W/snippet_lmsbox.sh" qwen2.5-7b-instruct-1m
check_case "lmsbox case 3" qwen2.5-7b-instruct-1m qwen2.5-7b-instruct-1m ""
finish
