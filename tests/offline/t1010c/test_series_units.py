"""★ 2026-10-10 offline: run_series の A/B の組み方・環境変数の決まり・部長のモデルの読み取りと、web_panel の同じ決まり。
runs/ があれば、その boss_stdout.log から部長のモデルを読めるかも確かめる (読むだけ。無ければ飛ばす)。"""

import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import _offline  # noqa: E402  (REPO を sys.path に・ネットよけ)
import run_series as RS
fails = []
def check(name, got, want):
    ok = got == want; print(("PASS " if ok else "FAIL ") + f"{name}: {got!r}" + ("" if ok else f" (want {want!r})"))
    if not ok: fails.append(name)
check("plan 1 style x4", RS.plan(["standard"], 4, True), [("standard", a) for a in "ABAB"])
check("plan 2 styles x2 (ABBA, no style/arm confound)", RS.plan(["standard", "stubborn"], 2, True),
      [("standard", "A"), ("stubborn", "B"), ("standard", "B"), ("stubborn", "A")])
check("plan dup styles", RS.plan(["standard", "standard"], 1, True), [("standard", "A"), ("standard", "B")])
check("plan 3 styles x2", [a for _, a in RS.plan(["a", "b", "c"], 2, True)], list("ABABAB"))
check("plan no ab", RS.plan(["a", "b"], 2, False), [("a", None), ("b", None), ("a", None), ("b", None)])
# ★ 2026-10-10 (review #3) 名前は T3_ENV_ALLOW だけ・値は名前ごと (DSLC8_X・空の値・未知の VOICE_X は通さない。test_env_allowlist.py)
check("parse ok", RS.parse_env(["VOICE_LULL_PLAYFUL=0", "VOICE_TTS_SPEED=1.15", "VOICE_WRAPUP_S=225,270"], "--ab"),
      {"VOICE_LULL_PLAYFUL": "0", "VOICE_TTS_SPEED": "1.15", "VOICE_WRAPUP_S": "225,270"})
bad = ["VOICE_X", "voice_x=1", "PATH=/tmp", "LD_PRELOAD=/tmp/x.so", "OPENAI_API_KEY=sk", "VOICE_AUDIO_BACKEND=alsa",
       "VOICE_PIPEWIRE_MIC_TARGET=x", "VOICE_X=$(rm -rf ~)", "VOICE_X=a;b", "VOICE_X=a b", "VOICE_X=`id`", "VOICE_X='q'",
       "VOICE_X=a|b", "VOICE_X=a\nb", "1VOICE=1", "VOICE_X=" + "a" * 129, "VOICE-X=1",
       "DSLC8_X=a/b:c", "VOICE_X=", "VOICE_LULL_PLAYFUL=0\n", "VOICE_REALTIME_MODEL=x", "MJLAB_HOST=1.2.3.4"]
for b in bad:
    try:
        RS.parse_env([b], "--ab"); check(f"reject {b[:30]!r}", "accepted", "rejected")
    except ValueError as e:
        check(f"reject {b[:30]!r}", "rejected", "rejected")
check("model new line", RS.boss_model_of("[ai-boss] 店長=(0,0)  部長=(1,0)  タイプ=x  モデル=auto (ローカル)  声=VOICEVOX 13\n[local] LM Studio のモデルを自動で選びました: q (…)\n[local] 部長の頭のモデル: qwen2.5-7b-instruct-1m\n"), "qwen2.5-7b-instruct-1m")
check("model old auto line", RS.boss_model_of("[ai-boss] 店長=(0,0)  モデル=auto (ローカル)  声=VOICEVOX 13\n[local] LM Studio のモデルを自動で選びました: google/gemma-2-9b (loaded。候補 3 個)\n"), "google/gemma-2-9b")
check("model old explicit", RS.boss_model_of("[ai-boss] 店長=(-0.04,-0.00)  部長=(1.80,-0.00)  タイプ=standard  モデル=qwen2.5-7b-instruct-1m (ローカル)  声=VOICEVOX 13\n"), "qwen2.5-7b-instruct-1m")
check("model realtime", RS.boss_model_of("[ai-boss] 店長=(0.00,0.00)  部長=(1.80,0.00)  タイプ=standard  モデル=gpt-realtime-2.1  声=ash\n[ai-boss] Realtime に接続しました\n"), "gpt-realtime-2.1")
check("model none", RS.boss_model_of("[ai-boss] 店長=(0,0)  モデル=auto (ローカル)  声=VOICEVOX 13\n"), None)
# real boss_stdout logs (runs/ があれば。読むだけ): 「[local] 部長の頭のモデル: X」がある記録は X と読む
RUNS = _offline.runs_dir()
logs = sorted(RUNS.glob("*/boss_stdout.log")) if RUNS else []
if not logs:
    print("SKIP real boss_stdout.log: runs/ がありません")
for f in logs:
    text = f.read_text(encoding="utf-8", errors="replace")
    got, canon = RS.boss_model_of(text), RS.canonical_model_of(text)
    if canon:
        check(f"real log {f.parent.name} (canonical line wins)", got, canon)
    else:
        print("   run", f.parent.name, got)
# web_panel validators agree with run_series
WP = _offline.load("web_panel", _offline.REPO / "web_panel.py")
for b in bad:
    k, _, v = b.partition("=")
    try:
        WP.clean_t3_env({k: v} if _ else {k: None}); check(f"panel reject {b[:30]!r}", "accepted", "rejected")
    except ValueError:
        check(f"panel reject {b[:30]!r}", "rejected", "rejected")
check("panel accepts ints", WP.clean_t3_env({"VOICE_TTS_SPEED": 1.1, "VOICE_VAD_SILENCE_MS": 1000}),
      {"VOICE_TTS_SPEED": "1.1", "VOICE_VAD_SILENCE_MS": "1000"})
for v in (True, None, [1], {"a": 1}):
    try: WP.clean_t3_env({"VOICE_X": v}); check(f"panel reject value {v!r}", "accepted", "rejected")
    except ValueError: check(f"panel reject value {v!r}", "rejected", "rejected")
check("cfg clean ab", WP.clean_match_cfg({"style": "standard", "t3_env": {"VOICE_LULL_PLAYFUL": "0"}, "ab": {"series": "ab_20261010_1200", "arm": "B", "override": {"VOICE_LULL_PLAYFUL": "0"}}}),
      {"style": "standard", "t3_env": {"VOICE_LULL_PLAYFUL": "0"}, "ab": {"series": "ab_20261010_1200", "arm": "B", "override": {"VOICE_LULL_PLAYFUL": "0"}}})
check("cfg clean empty drops keys", WP.clean_match_cfg({"style": "s", "t3_env": {}, "ab": None}), {"style": "s"})
for ab in ({"series": "x;rm", "arm": "A"}, {"series": "ok", "arm": "C"}, "AB", {"series": "ok", "arm": "B", "override": {"PATH": "/x"}}):
    try: WP.clean_match_cfg({"ab": ab}); check(f"cfg reject ab {ab!r}", "accepted", "rejected")
    except ValueError: check(f"cfg reject ab {ab!r}", "rejected", "rejected")
print("ALL PASS" if not fails else f"FAILED {fails}"); sys.exit(1 if fails else 0)
