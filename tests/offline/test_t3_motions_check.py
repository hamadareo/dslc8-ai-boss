#!/usr/bin/env python3
"""端末3 の置き場に身振りの動作データ (data/motions/<名前>/sample_1.npz) が無ければ試合を始めない (★ 2026-10-13)。
GPUサーバー の 10/12 の 2 試合は sparse clone に data/ が無く、お辞儀を含む身振り 16 回が全部失敗していた (採点 Q7 2・Q11 3)。"""
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _offline  # noqa: E402,F401

os.environ["T3_DIR"] = str(_offline.tmpdir("t3_motions_empty"))     # web_panel は読み込み時に T3_DIR を見る
import web_panel  # noqa: E402

ok = True
d = Path(os.environ["T3_DIR"])
if web_panel.t3_missing_motions() != []:
    print("FAIL 端末3 の置き場でない (live_dialogue.py が無い) なら見ない:", web_panel.t3_missing_motions()); ok = False
(d / "src" / "mjlab_ctrl").mkdir(parents=True)
(d / "src" / "mjlab_ctrl" / "live_dialogue.py").write_text("# fake\n")
miss = web_panel.t3_missing_motions()
if miss != list(web_panel.T3_MOTION_CHECK):
    print("FAIL 空の置き場で全部「無い」になるべき:", miss); ok = False
for n in web_panel.T3_MOTION_CHECK:
    (d / "data" / "motions" / n).mkdir(parents=True)
    (d / "data" / "motions" / n / "sample_1.npz").write_bytes(b"x")
if web_panel.t3_missing_motions():
    print("FAIL 揃っているのに「無い」:", web_panel.t3_missing_motions()); ok = False
(d / "data" / "motions" / "arms_open" / "sample_1.npz").unlink()
if web_panel.t3_missing_motions() != ["arms_open"]:
    print("FAIL 1 つ無い:", web_panel.t3_missing_motions()); ok = False
other = _offline.tmpdir("t3_motions_other")
(other / "src" / "mjlab_ctrl").mkdir(parents=True)
(other / "src" / "mjlab_ctrl" / "live_dialogue.py").write_text("# fake\n")
if web_panel.t3_missing_motions(other) != list(web_panel.T3_MOTION_CHECK):
    print("FAIL 引数の置き場:", web_panel.t3_missing_motions(other)); ok = False
# 試合を始める所でこの確かめが使われている (端末3 をこの画面が起動する時だけ)
src = (Path(web_panel.__file__)).read_text(encoding="utf-8")
if "missing = t3_missing_motions()" not in src or "この試合は始めません" not in src:
    print("FAIL start() で t3_missing_motions を使っていない"); ok = False
print("PASS t3_motions_check" if ok else "FAIL t3_motions_check")
sys.exit(0 if ok else 1)
