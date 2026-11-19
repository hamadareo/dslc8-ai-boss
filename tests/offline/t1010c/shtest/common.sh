# shtest の共通の部分 (harness.sh / harness2.sh が source する。単独では動かさない)。
#   - 一時の場所 W (終わったら消す。KEEP_TMP=1 なら残す) に、偽の LM Studio の状態 (FAKE_STATE = 読み込み済みのモデル)・
#     偽の lms の呼び出しの記録 (FAKE_LOG)・llm_model の置き場 (L)
#   - 偽の LM Studio (rest.py) を 127.0.0.1 の空いている番号 (PORT) で起動 (python は $PY。既定 python3)
#   - curl の見張り: 偽の LM Studio (127.0.0.1:$PORT) 以外の URL は止める (本物の LM Studio・ネットには出ない)。ssh / scp も止める
#   - 試す部分は、本物の local/start_local.sh から毎回切り出す (古い写しで試さない)。llm_pick.py もリポジトリの物をそのまま (PICK)
#   - 偽の lms.exe / nvidia-smi / timeout はこのフォルダの bin/
set -u
SH_HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO="$(cd "$SH_HERE/../../../.." && pwd)"
PY="${PY:-python3}"
W="$(mktemp -d "${TMPDIR:-/tmp}/ai_boss_shtest.XXXXXX")"
SRV=""
FAILS=0
cleanup() {
  [ -n "$SRV" ] && kill "$SRV" 2>/dev/null
  if [ "${KEEP_TMP:-}" = 1 ]; then echo "[offline] 一時の場所を残しました: $W" >&2; else rm -rf "$W"; fi
}
trap cleanup EXIT
trap 'exit 143' TERM INT
export FAKE_STATE="$W/state" FAKE_LOG="$W/log"
L="$W/L"
PICK="$REPO/llm_pick.py"
mkdir -p "$L" "$W/bin"
: > "$FAKE_STATE"; : > "$FAKE_LOG"

start_server() {
  "$PY" "$SH_HERE/rest.py" "$W/port" > "$W/rest.log" 2>&1 &
  SRV=$!
  local i
  for i in $(seq 1 100); do [ -s "$W/port" ] && break; sleep 0.05; done
  PORT=$(cat "$W/port" 2>/dev/null)
  [ -n "$PORT" ] || { echo "FAIL 偽の LM Studio (rest.py) が起動しません: $(cat "$W/rest.log")"; exit 1; }
  local real_curl
  real_curl=$(command -v curl)
  cat > "$W/bin/curl" <<EOF
#!/bin/bash
# curl の見張り (テストの中だけ): 偽の LM Studio 以外の URL には繋がない
for a in "\$@"; do
  case "\$a" in
    *://*) case "\$a" in http://127.0.0.1:$PORT/*) ;; *) echo "[offline-guard] curl を止めました: \$a" >&2; exit 7;; esac;;
  esac
done
exec "$real_curl" "\$@"
EOF
  local t
  for t in ssh scp; do
    printf '#!/bin/bash\necho "[offline-guard] %s を止めました: $*" >&2\nexit 255\n' "$t" > "$W/bin/$t"
  done
  chmod +x "$W/bin/"*
}

# extract <始めの行の正規表現> <終わりの行の正規表現> <書き出す先>: 本物の local/start_local.sh から、その間の行を切り出す
extract() {
  S_RE="$1" E_RE="$2" awk 'p == 0 && $0 ~ ENVIRON["S_RE"] {p = 1} p {print} p && $0 ~ ENVIRON["E_RE"] {exit}' \
    "$REPO/local/start_local.sh" > "$3"
  if ! [ -s "$3" ] || ! tail -1 "$3" | grep -qE "$2"; then
    echo "FAIL local/start_local.sh から試す部分を切り出せません (行が変わった? $SH_HERE の目印を直す)"
    exit 1
  fi
  echo "   (local/start_local.sh から $(wc -l < "$3" | tr -d ' ') 行を切り出して試す)"
}

# run_snippet <切り出した部分> <MODEL>: 本物と同じ set -u で、偽の lms と curl の見張りを PATH の先頭にして動かす
run_snippet() {
  rm -f "$L/llm_model"
  : > "$FAKE_LOG"
  ( set -u
    export PATH="$W/bin:$SH_HERE/bin:$PATH"
    WLMS="$SH_HERE/bin/lms.exe"; LMS="$SH_HERE/bin/lms.exe"; WURL="http://127.0.0.1:$PORT/v1"; MODEL="$2"
    source "$1" ) 2>&1 | sed 's/^/    /'
  GOT_MODEL=$(cat "$L/llm_model" 2>/dev/null)
  GOT_STATE=$(cat "$FAKE_STATE")
  GOT_CALLS=$(tr '\n' ';' < "$FAKE_LOG")
}

expect() {  # 名前 実際 期待
  if [ "$2" = "$3" ]; then echo "PASS $1: $2"; else echo "FAIL $1: [$2] (want [$3])"; FAILS=$((FAILS + 1)); fi
}

# check_case <名前> <llm_model に書かれるモデル> <読み込み済みになっているモデル> <lms の呼び出し (; 区切り)>
check_case() {
  expect "$1: llm_model" "$GOT_MODEL" "$2"
  expect "$1: loaded" "$GOT_STATE" "$3"
  expect "$1: lms calls" "$GOT_CALLS" "$4"
}

finish() {
  if [ "$FAILS" = 0 ]; then echo "ALL PASS"; exit 0; fi
  echo "FAILED ($FAILS)"; exit 1
}
