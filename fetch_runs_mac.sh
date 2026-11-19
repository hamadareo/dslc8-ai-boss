#!/usr/bin/env bash
# Linux の PC (AI_BOSS_REMOTE) のテストの記録 (runs/) を、この Mac の ~/dslc8/ai_boss_tester/runs/ に取ってくる (新しい分・分析し直した分を取ってくる。消さない)。
#   bash fetch_runs_mac.sh   (AI_BOSS_REMOTE=user@host)
REMOTE="${AI_BOSS_REMOTE:-}"
[ -n "$REMOTE" ] || { echo "AI_BOSS_REMOTE=user@host (操作画面を動かす Linux の PC) を指定してください" >&2; exit 2; }
mkdir -p "$HOME/dslc8/ai_boss_tester/runs"
rsync -a --update --exclude '*.raw' --exclude '*.mp4' "$REMOTE:dslc8/ai_boss_tester/runs/" "$HOME/dslc8/ai_boss_tester/runs/" && \
  rsync -a --update "$REMOTE:dslc8/ai_boss_tester/videos/" "$HOME/dslc8/ai_boss_tester/videos/" 2>/dev/null; \
  rsync -a "$REMOTE:dslc8/ai_boss_tester/runs/index.csv" "$HOME/dslc8/ai_boss_tester/runs/index.csv" && \
  rsync -a --update "$REMOTE:dslc8/ai_boss_tester/improvements/" "$HOME/dslc8/ai_boss_tester/improvements/" 2>/dev/null; \
  echo "[記録] $(ls -d "$HOME"/dslc8/ai_boss_tester/runs/*/ 2>/dev/null | wc -l | tr -d ' ') 試合分: $HOME/dslc8/ai_boss_tester/runs/"
