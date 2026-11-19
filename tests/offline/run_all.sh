#!/usr/bin/env bash
# AI 部長テスター (ターミナル4) の手元テストを全部動かし、結果の表を出す。1 つでも失敗があれば 1 で終わる。
#   ネット・OpenAI・本物の LM Studio / VOICEVOX / 端末3 / sim は使わない (偽のサーバーは 127.0.0.1 の空いている番号)。
#   runs/ logs/ improvements/ (本物の記録) には書かない: 前と後で中身を比べ、変わっていれば失敗にする。
#
#   bash tests/offline/run_all.sh              # 全部
#   bash tests/offline/run_all.sh -k panel     # 名前に panel を含む物だけ
#   bash tests/offline/run_all.sh --list       # 動かす物の一覧だけ
#   bash tests/offline/run_all.sh --live       # + live/ (この PC の本物の LM Studio が要る物。既定では動かさない)
#   PY=/path/to/python bash tests/offline/run_all.sh
#     PY           既定 $T3_DIR/.venv/bin/python (T3_DIR の既定 ~/dslc8/robot)。無ければ python3
#     TEST_TIMEOUT 1 本の上限 (秒、既定 600)    LOG_DIR  記録の置き場 (既定: 一時の場所。終わりに場所を出す)
#     KEEP_TMP=1   テストの一時の場所を消さずに残す
HERE="$(cd "$(dirname "$0")" && pwd)"
REPO="$(cd "$HERE/../.." && pwd)"
LIVE=0; ONLY=""; LIST=0
while [ $# -gt 0 ]; do
  case "$1" in
    --live) LIVE=1 ;;
    -k) shift; ONLY="${1:-}" ;;
    --list) LIST=1 ;;
    -h|--help) sed -n '2,14p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *) echo "使い方: bash tests/offline/run_all.sh [--live] [-k 名前の一部] [--list]" >&2; exit 2 ;;
  esac
  shift
done

if [ -z "${PY:-}" ]; then
  PY="${T3_DIR:-$HOME/dslc8/robot}/.venv/bin/python"
  [ -x "$PY" ] || PY=python3
fi
if ! [ -x "$PY" ] && ! command -v "$PY" >/dev/null 2>&1; then
  echo "python がありません: $PY  (PY=/path/to/python で指定してください)" >&2; exit 2
fi
if ! "$PY" -c "import numpy, yaml, zmq, websockets" 2>/dev/null; then
  echo "$PY に numpy / yaml / zmq / websockets がありません (pip install -r requirements.txt した python を PY で指定してください)" >&2; exit 2
fi
TEST_TIMEOUT="${TEST_TIMEOUT:-600}"

# 本物の部品の場所・料金の鍵は渡さない (テストは自分で決めた値だけを使う)
for v in $(env | sed -n 's/^\(AI_BOSS_[A-Za-z0-9_]*\)=.*/\1/p'); do unset "$v"; done
unset OPENAI_API_KEY OPENAI_ADMIN_KEY
export PY PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1

# ── 動かす物 (浅い順・名前順)。baselines/ (前の版のコード) は動かさない。live/ は --live の時だけ ──
TESTS=()
[ -f "$REPO/test_local_realtime.py" ] && TESTS+=("$REPO/test_local_realtime.py")
while IFS= read -r f; do TESTS+=("$f"); done < <(
  cd "$HERE" && find . -type f \( -name 'test_*.py' -o -name 'verify_*.py' -o -name 'review_*.py' -o -name 'br_test.py' \
       -o -name 'harness*.sh' -o -path './live/*.py' \) -not -path './baselines/*' -not -path '*/__pycache__/*' \
    | awk -F/ '{print NF "\t" $0}' | sort -n -k1,1 -k2 | cut -f2- | sed "s#^\./#$HERE/#")

name_of() {   # 表に出す名前
  case "$1" in
    "$REPO/test_local_realtime.py") echo "test_local_realtime (repo root)" ;;
    *) local n="${1#$HERE/}"; echo "${n%.*}" ;;
  esac
}
selected() {
  local n; n=$(name_of "$1")
  case "$n" in live/*) [ "$LIVE" = 1 ] || return 1 ;; esac
  [ -z "$ONLY" ] && return 0
  case "$n" in *"$ONLY"*) return 0 ;; esac
  return 1
}

if [ "$LIST" = 1 ]; then
  for f in "${TESTS[@]}"; do selected "$f" && name_of "$f"; done
  exit 0
fi
N_SEL=0
for f in "${TESTS[@]}"; do selected "$f" && N_SEL=$((N_SEL + 1)); done
[ "$N_SEL" -gt 0 ] || { echo "動かすテストがありません${ONLY:+ (-k $ONLY)}" >&2; exit 2; }
LOG_DIR="${LOG_DIR:-$(mktemp -d "${TMPDIR:-/tmp}/ai_boss_offline_logs.XXXXXX")}"
mkdir -p "$LOG_DIR"

now() { perl -MTime::HiRes=time -e 'printf("%.1f", time)' 2>/dev/null || date +%s; }
trunc() { perl -CSDA -e 'print substr(join(" ", @ARGV), 0, 150)' -- "$1" 2>/dev/null || printf '%s' "$1" | cut -c1-150; }   # 文字で数える

WORK="$(mktemp -d "${TMPDIR:-/tmp}/ai_boss_offline_cwd.XXXXXX")"     # テストの作業場所 (リポジトリの外)
trap 'rm -rf "$WORK"' EXIT

run_with_timeout() {   # <記録> <コマンド…>: TEST_TIMEOUT 秒で止める (bash 3.2 でも動く形)
  local log="$1"; shift
  ( cd "$WORK" && exec "$@" ) > "$log" 2>&1 < /dev/null &
  local pid=$!
  ( i=0
    while [ "$i" -lt "$TEST_TIMEOUT" ]; do sleep 1; kill -0 "$pid" 2>/dev/null || exit 0; i=$((i + 1)); done
    echo "[run_all] TIMEOUT ${TEST_TIMEOUT}s" >> "$log"
    kill -TERM "$pid" 2>/dev/null; sleep 3; kill -KILL "$pid" 2>/dev/null ) &
  local wd=$!
  wait "$pid" 2>/dev/null          # (止めた時の bash の「Terminated」の知らせは出さない。記録に TIMEOUT と書く)
  local rc=$?
  kill "$wd" 2>/dev/null
  wait "$wd" 2>/dev/null
  return $rc
}

DATA=()
for d in runs logs improvements; do [ -d "$REPO/$d" ] && DATA+=("$REPO/$d"); done
snapshot() { if [ ${#DATA[@]} -gt 0 ]; then "$PY" "$HERE/_offline.py" --tree-state "${DATA[@]}"; fi; }
snapshot > "$LOG_DIR/data_before.tsv" 2>/dev/null

echo "== AI 部長テスター 手元テスト (ネット・OpenAI なし) =="
echo "PY   : $PY ($("$PY" -c 'import sys; print(sys.version.split()[0])'))"
GIT=""
if git -C "$REPO" rev-parse --short HEAD >/dev/null 2>&1; then
  GIT=" ($(git -C "$REPO" rev-parse --abbrev-ref HEAD)@$(git -C "$REPO" rev-parse --short HEAD)$( [ -n "$(git -C "$REPO" status --porcelain 2>/dev/null)" ] && echo ' + 未コミットの変更'))"
fi
echo "REPO : $REPO$GIT"
echo "LOGS : $LOG_DIR"
[ -d "$REPO/runs" ] || echo "(runs/ が無いので、本物の試合の記録を読むテストは飛ばします)"
[ "$LIVE" = 1 ] && echo "(--live: live/ はこの PC の本物の LM Studio を使います。OpenAI は使いません)"
echo
printf "%-3s %-40s %-7s %6s %7s  %s\n" "#" "test" "result" "sec" "checks" "note"
printf "%s\n" "-----------------------------------------------------------------------------------------------"

N=0; NP=0; NF=0; NS=0; NT=0; FAILED=""
T_ALL=$(now)
for f in "${TESTS[@]}"; do
  selected "$f" || continue
  N=$((N + 1))
  name=$(name_of "$f")
  log="$LOG_DIR/$(echo "$name" | sed 's#[ /()]#_#g; s#__*#_#g; s#_$##').log"
  t0=$(now)
  case "$f" in
    "$REPO/test_local_realtime.py") run_with_timeout "$log" "$PY" "$HERE/_run_guarded.py" "$f" ;;
    *.sh) run_with_timeout "$log" bash "$f" ;;
    *) run_with_timeout "$log" "$PY" "$f" ;;
  esac
  rc=$?
  sec=$(awk -v a="$t0" -v b="$(now)" 'BEGIN { printf("%.1f", b - a) }')
  np=$(grep -c '^PASS ' "$log"); nf=$(grep -c '^FAIL ' "$log"); nsk=$(grep -c '^SKIP ' "$log")
  ng=$(grep -c '^\[offline-guard\]' "$log")
  checks="$np"; [ "$np" = 0 ] && [ "$nf" = 0 ] && checks="-"
  if grep -q '^\[run_all\] TIMEOUT' "$log"; then
    res=TIMEOUT; NT=$((NT + 1)); FAILED="$FAILED $name"
    note="${TEST_TIMEOUT} 秒で止めました"
  elif [ "$rc" = 77 ]; then
    res=SKIP; NS=$((NS + 1))
    note=$(grep -m1 '^SKIP: ' "$log" | sed 's/^SKIP: //')
  elif [ "$rc" = 0 ] && [ "$nf" = 0 ]; then
    res=PASS; NP=$((NP + 1)); note=""
    [ "$nsk" != 0 ] && note="一部飛ばした $nsk (理由は記録)"
  else
    res=FAIL; NF=$((NF + 1)); FAILED="$FAILED $name"
    note=$(grep -m1 '^FAIL ' "$log")
    [ -n "$note" ] || note="rc=$rc: $(grep -v '^\s*$' "$log" | tail -1)"
    [ "$nf" -gt 1 ] && note="($nf 件) $note"
  fi
  [ "$ng" != 0 ] && note="$note [ネットよけが $ng 回止めた]"
  printf "%-3s %-40s %-7s %6s %7s  %s\n" "$N" "$name" "$res" "$sec" "$checks" "$(trunc "$note")"
done

# 本物の記録 (runs/ logs/ improvements/) に書いていないか
snapshot > "$LOG_DIR/data_after.tsv" 2>/dev/null
DATA_OK=1
if ! cmp -s "$LOG_DIR/data_before.tsv" "$LOG_DIR/data_after.tsv"; then
  DATA_OK=0
  diff "$LOG_DIR/data_before.tsv" "$LOG_DIR/data_after.tsv" > "$LOG_DIR/data_changed.diff"
fi
printf "%s\n" "-----------------------------------------------------------------------------------------------"
SEC_ALL=$(awk -v a="$T_ALL" -v b="$(now)" 'BEGIN { printf("%.0f", b - a) }')
echo "合計 $N 本 (${SEC_ALL} 秒): PASS $NP / FAIL $NF / SKIP $NS / TIMEOUT $NT"
if [ ${#DATA[@]} = 0 ]; then
  echo "本物の記録 (runs/ logs/ improvements/): ありません"
elif [ "$DATA_OK" = 1 ]; then
  echo "本物の記録 (runs/ logs/ improvements/): 変わっていません"
else
  echo "⚠ 本物の記録 (runs/ logs/ improvements/) が変わりました (テストの間に他の物が書いた可能性もあります): $LOG_DIR/data_changed.diff"
  sed -n '1,10p' "$LOG_DIR/data_changed.diff"
fi
if [ -n "$FAILED" ]; then
  echo
  for f in "${TESTS[@]}"; do
    selected "$f" || continue
    name=$(name_of "$f"); log="$LOG_DIR/$(echo "$name" | sed 's#[ /()]#_#g; s#__*#_#g; s#_$##').log"
    case " $FAILED " in *" $name "*) ;; *) continue ;; esac
    echo "---- $name (最後の 15 行。全部は $log)"
    tail -15 "$log"
  done
fi
echo "記録: $LOG_DIR"
if [ "$NF" = 0 ] && [ "$NT" = 0 ] && [ "$DATA_OK" = 1 ]; then
  echo "ALL PASS"; exit 0
fi
echo "FAILED:$FAILED$( [ "$DATA_OK" = 1 ] || echo ' (runs/ logs/ improvements/ が変わった)')"
exit 1
