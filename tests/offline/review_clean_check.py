# offline: reads runs/*/conversation.txt only (if runs/ exists; never writes there)
# ★ 2026-10-10 (tests/offline へ移した時) 決まった例文の結果を確かめにした (日本語の体言止め・小文字の英単語は残す /
#   店長の台詞 (「店長：」「清水:」) は読まない / 「AI:」の名乗りは外す / 括弧の中は読まない)。
#   runs/ の全発言の掃除の結果は、見て確かめる用に出すだけ (runs/ が無ければ飛ばす)
import glob, re, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import _offline  # noqa: E402  (REPO を sys.path に・ネットよけ)
import local_realtime as LR  # noqa: E402
tools = {"walk_to": {"type": "object", "properties": {"place": {"type": "string", "enum": ["入口正面"]}}, "required": ["place"]},
         "follow_store_manager": {"properties": {}, "required": []}, "come_to_store_manager": {"properties": {}, "required": []},
         "gesture": {"properties": {"name": {"enum": ["think", "agree", "open", "wave"]}}, "required": ["name"]}}
JA = LR.LocalRealtime.JA
def say_like(said, specs):
    st, out = {}, []
    for sent in LR.LocalRealtime.SENT_END.findall(said + "\n"):
        c = re.sub(r"(?<![A-Za-z0-9_])[（(][^）)]*[）)]", "", sent)
        c = LR.clean_reply_sentence(c, st, specs)
        c = LR.LocalRealtime.JUNK.sub("", c)
        if not re.sub(r"[\s、。！？!?…・「」]", "", c) or not JA.search(c):
            continue
        out.append(c.strip())
    return "".join(out), st
RUNS = _offline.runs_dir()
if RUNS is None:
    print("SKIP runs/ survey: runs/ がありません (例文の確かめだけ)")
else:
    before = _offline.tree_state(*RUNS.glob("*/conversation.txt"))
    seen=set(); n=ch=0
    for f in sorted(glob.glob(str(RUNS / "*" / "conversation.txt"))):
        for line in open(f, encoding="utf-8"):
            mm = re.match(r"\[\d+:\d\d\] (部長|店長): (.*)", line)
            if not mm: continue
            who, said = mm.group(1), mm.group(2).strip()
            if said in seen: continue
            seen.add(said)
            out, st = say_like(said, tools)
            n += 1
            a, b = re.sub(r"[\s。！？!?…、]", "", out), re.sub(r"[\s。！？!?…、]", "", re.sub(r"[（(][^）)]*[）)]", "", said))
            if a != b:
                ch += 1
                print(f"[{who}] {said}\n   -> {out}\n   dropped={st.get('dropped')} calls={st.get('calls')}")
    print("total", n, "changed", ch)
    assert _offline.tree_diff(before, _offline.tree_state(*RUNS.glob("*/conversation.txt"))) == [], "runs/ changed"
fails = []
for s, want in [("一週間様子見。", "一週間様子見。"), ("入口正面、丸テーブル中央。", "入口正面、丸テーブル中央。"),
                ("了解、LED照明も確認しよう。", "了解、LED照明も確認しよう。"), ("POPはsnsでも使えるかな？", "POPはsnsでも使えるかな？"),
                ("店長、ちょっといい?", "店長、ちょっといい?"), ("部長として言うけど、どうかな?", "部長として言うけど、どうかな?"),
                ("それ、user目線だとどう?", "それ、user目線だとどう?"), ("店長：どう思う?", ""), ("清水: 君はどう?", ""),
                ("一応、wi-fiも見ておこう。", "一応、wi-fiも見ておこう。"), ("AI: なるほど。", "なるほど。"),
                ("うん。確かに「見える化」だね。", "うん。確かに「見える化」だね。"), ("例えば(仮に)半分ずつなら?", "例えば半分ずつなら?")]:
    got = say_like(s, tools)[0]
    print(("PASS " if got == want else "FAIL ") + f"{s!r} -> {got!r}" + ("" if got == want else f" (want {want!r})"))
    if got != want: fails.append(s)
print("ALL PASS" if not fails else f"FAILED {fails}")
sys.exit(1 if fails else 0)
