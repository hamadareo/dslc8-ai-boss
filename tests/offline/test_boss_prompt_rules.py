#!/usr/bin/env python3
"""部長の指示文の決まり: 口を挟んだら譲る・合意の後に店長本人へ軽く尋ねる、の指示があり、
冒頭の決まった台詞は ai_boss.py の LINE1 / LINE2 と一字一句同じ (指示文とコードがずれていない)。"""
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _offline  # noqa: E402,F401

ok = True
txt = (_offline.REPO / "boss_prompt.txt").read_text(encoding="utf-8")
src = (_offline.REPO / "ai_boss.py").read_text(encoding="utf-8")
if "店長が話している途中で口を挟んでしまったら" not in txt:
    print("FAIL 「口を挟んでしまったら譲る」の決まりが無い"); ok = False
if "店長本人について軽く一つ尋ねる" not in txt:
    print("FAIL 本人への軽い質問を混ぜる決まりが無い"); ok = False
for name in ("LINE1", "LINE2"):
    m = re.search(rf'^{name} = "([^"]+)"', src, re.M)
    if not m:
        print("FAIL ai_boss.py に", name, "が無い"); ok = False
    elif f"「{m.group(1)}」" not in txt:
        print("FAIL 指示文の冒頭の台詞が ai_boss.py と違う:", name, m.group(1)); ok = False
    else:
        print("PASS", name, "は指示文と同じ")
print("PASS boss_prompt_rules" if ok else "FAIL boss_prompt_rules")
sys.exit(0 if ok else 1)
