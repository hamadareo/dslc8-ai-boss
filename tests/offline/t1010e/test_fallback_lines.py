"""★ 2026-10-10 部長の繋ぎの一言 (local_realtime.LocalRealtime.FALLBACK_LINES。LM Studio が締め切りに間に合わない時に言う) が、
端末3 に合意・締め・考えておく・反対・新しい話題・止まって・歩いて等に受け取られないか。端末3 の本物の判定
(src/mjlab_ctrl/live_dialogue.py の LiveDialogue。読むだけ・import するだけ) に通す。
  以前の「うーん…ちょっと考えさせて。で、どう思う?」は「考えさせて」(_THINK_IT_OVER) = 部長が歩み寄ったとされ、話し合いの最中に
  一段落の後の一手 (飲みのお誘い) が出た (runs/20261010_123129_impatient 2:47 → 3:13)。「ちょっと待ってね」は案内を止める言葉。
  端末3 のコードは $T3_DIR (無ければ ~/dslc8/robot。web_panel.py と同じ) から読む。無ければその確かめだけ飛ばす。
  使い方: python tests/offline/t1010e/test_fallback_lines.py"""
import contextlib
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import _offline  # noqa: E402,F401  (REPO を sys.path に・ネットよけ)
import local_realtime as LR  # noqa: E402

T3_DIR = Path(os.environ.get("T3_DIR") or Path.home() / "dslc8/robot")
fails = []


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + (f"  -> {detail}" if (detail != "" and not ok) else ""))
    if not ok:
        fails.append(name)


@contextlib.contextmanager
def env(**kw):
    old = {k: os.environ.get(k) for k in kw}
    os.environ.update({k: str(v) for k, v in kw.items()})
    try:
        yield
    finally:
        for k, v in old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


LINES = list(LR.LocalRealtime.FALLBACK_LINES)
# 利用者 (2026-10-10) が挙げた語 + 端末3 が別の意味に取る語 (待って = 案内を止める・どうぞ/続けて = 話を譲る・ところで = 別の話・
# やっぱり/反対 = 反対・帰る = 締め)
BANNED = ["考えさせて", "考えておく", "考えとく", "持ち帰", "いいね", "わかった", "分かった", "それで", "任せ", "なるほど", "賛成",
          "納得", "OK", "ＯＫ", "オーケー", "オッケー", "待って", "どうぞ", "続けて", "ところで", "そういえば", "やっぱ", "反対", "帰"]
check(f"FALLBACK_LINES: {len(LINES)} lines, all different", len(LINES) >= 2 and len(set(LINES)) == len(LINES), LINES)
for s in LINES:
    hit = [w for w in BANNED if w in s]
    check(f"no agreement/closing/think-over/objection/new-topic word: {s}", not hit, hit)
    check(f"hands the turn back (ends with a question): {s}", s.rstrip().endswith(("?", "？")))

SRC = T3_DIR / "src"
if not (SRC / "mjlab_ctrl" / "live_dialogue.py").exists():
    print(f"SKIP terminal 3 detector checks: {SRC}/mjlab_ctrl/live_dialogue.py がありません (T3_DIR で場所を指定できる)")
else:
    sys.path.insert(0, str(SRC))
    from mjlab_ctrl.live_dialogue import LiveDialogue as L  # noqa: E402

    check("terminal 3 has _voice_agreement_heard / _THINK_IT_OVER",
          callable(getattr(L, "_voice_agreement_heard", None)) and getattr(L, "_THINK_IT_OVER", None) is not None)
    # この確かめが効いていること: 以前の繋ぎの一言は当たる
    old = "うーん…ちょっと考えさせて。で、どう思う?"
    check("sanity: the old fallback line hits _THINK_IT_OVER", L._THINK_IT_OVER.search(old) is not None)
    with env(VOICE_THINK_ASK_OPEN="0"):
        check("sanity: the old fallback line is agreement when VOICE_THINK_ASK_OPEN=0", L._voice_agreement_heard(old))
    check("sanity: 「うん、それでいこう。」 is agreement", L._voice_agreement_heard("うん、それでいこう。"))

    # 端末3 が聞き取る形 (部長の声 → 端末3 の文字起こし): そのまま・「…」が消える/読点になる・「?」が消える
    def heard_forms(s):
        out = [s, s.replace("…", ""), s.replace("…", "、"), s.rstrip("?？"), s.replace("…", "").rstrip("?？")]
        return list(dict.fromkeys(out))

    PATTERNS = {   # 当たってはいけない、端末3 の言葉の判定 (無い物は飛ばす: 端末3 のコードは毎日変わる)
        "_THINK_IT_OVER": "考えておく・持ち帰る (一段落)", "_AGREEMENT": "合意", "_SETTLED_EXTRA": "合意 (会場の言い方)",
        "_SETTLED_ENDING": "締め (本部に説明しておく・半分ずつ比べる…)", "_BOSS_LEAVING": "帰る (締め)",
        "_OBJECT_AGAIN": "また反対", "_PLAYFUL_WORRY": "新しい心配・別の話 (ところで…)", "_TRAINING_TOPIC": "研修の話",
        "_STOP_WORDS": "止まって", "_DANGER_WORDS": "危ない", "_AUTO_GUIDE_STOP": "案内をやめる (待って…)",
        "_COME_HERE": "こっちに来て", "_FOLLOW_ME": "ついて来て", "_BOSS_GOES": "部長が自分から歩く",
        "_GUIDE_REQUEST": "案内して", "_LOOK_AT_ME": "こっちを見て", "_CURT_BOSS": "そっけない (短く返す)",
        "_DANCE_OK": "踊っていいよ"}
    FUNCS = {"_voice_is_go_ahead": "話を譲る (続けて)", "_voice_is_backchannel": "相づち (返事を読まない)",
             "_voice_is_repeat_request": "言い直しを頼む", "_voice_is_unfinished": "言いかけ (返事を待たせる)",
             "_voice_objects_again": "また反対", "_voice_playful_agreement": "遊び心のお誘いを出してよい合意",
             "_voice_is_noise_transcript": "雑音"}
    missing = sorted(n for n in list(PATTERNS) + list(FUNCS) if getattr(L, n, None) is None)
    if missing:
        print("   (この版の端末3 に無い判定は飛ばす: " + ", ".join(missing) + ")")
    for s in LINES:
        bad = []
        for h in heard_forms(s):
            for e in ({}, {"VOICE_THINK_ASK_OPEN": "0"}, {"VOICE_SETTLED_ENDINGS": "1", "VOICE_AGREE_DETAIL_OK": "0"}):
                with env(**e):
                    if L._voice_agreement_heard(h):
                        bad.append(f"agreement {h!r} {e or ''}")
                    f = getattr(L, "_voice_playful_agreement", None)
                    if f is not None and f(h):
                        bad.append(f"playful agreement {h!r} {e or ''}")
            if L._THINK_IT_OVER.search(h):
                bad.append(f"_THINK_IT_OVER {h!r}")
            for n, what in PATTERNS.items():
                p = getattr(L, n, None)
                if p is not None and p.search(h):
                    bad.append(f"{n} ({what}) {p.search(h).group(0)!r} in {h!r}")
            for n, what in FUNCS.items():
                f = getattr(L, n, None)
                if f is not None and f(h):
                    bad.append(f"{n} ({what}) {h!r}")
            f = getattr(L, "_voice_needs_answer", None)
            if f is not None and not f(h):
                bad.append(f"_voice_needs_answer False {h!r} (店長が答えない)")
        check(f"terminal 3 reads it as neutral (no agreement/think-over/closing/objection/topic/stop/move): {s}", not bad,
              "; ".join(bad[:4]))

print("ALL PASS" if not fails else f"FAILED {fails}")
sys.exit(1 if fails else 0)
