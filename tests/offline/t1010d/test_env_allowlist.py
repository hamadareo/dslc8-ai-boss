"""★ 2026-10-10 offline: 端末3 に渡す環境変数 (review #3) — 名前は T3_ENV_ALLOW だけ・値は名前ごとに確かめる・fullmatch
(最後の改行を通さない)。run_series.py の --t3-env / --ab も同じ決まり (web_panel.clean_t3_env)。端末3 のコードは読むだけ
(場所は web_panel と同じ: $T3_DIR、無ければ ~/dslc8/robot。無ければその確かめだけ飛ばす)。"""
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from panel_harness import check, done  # noqa: E402  (REPO を sys.path に・ネットよけ)
import run_series as RS  # noqa: E402
import web_panel as WP  # noqa: E402


def ok(d):
    try:
        return WP.clean_t3_env(d)
    except ValueError as e:
        return "rejected: " + str(e)[:60]


good = {"VOICE_LULL_PLAYFUL": ["0", "1", "drink", "high_five"], "VOICE_TTS_SPEED": ["0.8", "1.15", "1.6"],
        "VOICE_VAD_SILENCE_MS": ["500", "1000", "1500"], "VOICE_MAX_REPLY_CHARS": ["20", "150", "200"],
        "VOICE_WRAPUP_S": ["225,270", "240"], "VOICE_OPENING_SILENCE_S": ["3", "10.5", "30"],
        "VOICE_NO_GOTO_AFTER_S": ["0", "260"], "VOICE_UNFINISHED_HOLD_S": ["0", "1.5", "3"],
        "VOICE_PLAYFUL_MIN_ELAPSED_S": ["0", "90", "290"],
        "VOICE_LULL_HUMOR": ["0", "1"], "VOICE_THINK_FILLER": ["0", "1"], "VOICE_WALK_LOOKBACK": ["1"],
        "VOICE_BACKCHANNEL_BLEED_GUARD": ["0"], "VOICE_INITIATIVE": ["0"], "VOICE_TRACK_GUEST": ["0"]}
for k, vs in good.items():
    for v in vs:
        check(f"accept {k}={v}", ok({k: v}), {k: v})
check("accept JSON numbers", ok({"VOICE_VAD_SILENCE_MS": 1000, "VOICE_TTS_SPEED": 1.1}), {"VOICE_VAD_SILENCE_MS": "1000", "VOICE_TTS_SPEED": "1.1"})
bad = [("VOICE_REALTIME_MODEL", "gpt-realtime"), ("VOICE_TRANSCRIBE_MODEL", "x"), ("VOICE_TTS_HEDGE_MODEL", ""),
       ("MJLAB_HOST", "10.0.0.1"), ("MJLAB_IFACE", "lo"), ("MJLAB_DOMAIN_ID", "3"), ("MJLAB_BIND", "0.0.0.0"),
       ("VOICE_AUDIO_BACKEND", "alsa"), ("VOICE_MIC_DEVICE", "hw:1"), ("VOICE_SPEAKER_DEVICE", "x"),
       ("VOICE_PIPEWIRE_MIC_TARGET", "x"), ("VOICE_TTS_STREAM", "1"), ("VOICE_SPECULATIVE_TTS", "1"),
       ("VOICE_TTS_HEDGE_S", "1"), ("VOICE_BREVITY", "0"), ("VOICE_PERSON_YOLO", "1"), ("VOICE_PRONUNCIATION_IN_PROMPT", "1"),
       ("VOICE_DEBUG_AVOID", "1"), ("VOICE_NOISE_REDUCTION", "off"), ("VOICE_START_WAYPOINT", "x"),
       ("DSLC8_X", "1"), ("REC_DIR", "/tmp"), ("LIVE_X", "1"), ("TOUR_X", "1"), ("PATH", "/tmp"), ("LD_PRELOAD", "/x.so"),
       ("OPENAI_API_KEY", "sk"), ("VOICE_LULL_PLAYFUL\n", "0"), ("VOICE_LULL_PLAYFUL", "0\n"), ("voice_lull_playful", "0"),
       ("VOICE_TTS_SPEED", "0.7"), ("VOICE_TTS_SPEED", "1.7"), ("VOICE_TTS_SPEED", "abc"), ("VOICE_TTS_SPEED", "1.1 "),
       ("VOICE_TTS_SPEED", "1e0"), ("VOICE_VAD_SILENCE_MS", "400"), ("VOICE_VAD_SILENCE_MS", "1600"),
       ("VOICE_VAD_SILENCE_MS", "1000.5"), ("VOICE_MAX_REPLY_CHARS", "0"), ("VOICE_MAX_REPLY_CHARS", "201"),
       ("VOICE_MAX_REPLY_CHARS", "150.0"), ("VOICE_WRAPUP_S", "225,270,300"), ("VOICE_WRAPUP_S", "225,"),
       ("VOICE_WRAPUP_S", "10"), ("VOICE_LULL_HUMOR", "2"), ("VOICE_LULL_HUMOR", "true"), ("VOICE_LULL_HUMOR", ""),
       ("VOICE_LULL_PLAYFUL", "always"), ("VOICE_OPENING_SILENCE_S", "2"), ("VOICE_UNFINISHED_HOLD_S", "-1")]
for k, v in bad:
    r = ok({k: v})
    check(f"reject {k!r}={v!r}", isinstance(r, str) and r.startswith("rejected"), True)
for v in (True, None, [1], {"a": 1}):
    check(f"reject value {v!r}", isinstance(ok({"VOICE_LULL_HUMOR": v}), str), True)
check("reject > 16 keys", isinstance(ok({k: "0" for k in sorted(WP.T3_ENV_ALLOW)[:17]}), str), True)
print("   msg:", ok({"VOICE_REALTIME_MODEL": "x"})[:140])
# ab
for series, want in (("ab_20261010_120000", True), ("ab_x\n", False), ("x;rm", False), ("a" * 41, False)):
    try:
        WP.clean_match_cfg({"ab": {"series": series, "arm": "B", "override": {"VOICE_LULL_PLAYFUL": "0"}}})
        got = True
    except ValueError:
        got = False
    check(f"ab series {series[:12]!r}", got, want)
# run_series は同じ決まり
check("run_series parse ok", RS.parse_env(["VOICE_LULL_PLAYFUL=0", "VOICE_TTS_SPEED=1.15"], "--ab"),
      {"VOICE_LULL_PLAYFUL": "0", "VOICE_TTS_SPEED": "1.15"})
for b in ["VOICE_X", "VOICE_REALTIME_MODEL=x", "MJLAB_HOST=1.2.3.4", "VOICE_LULL_PLAYFUL=0\n", "VOICE_TTS_SPEED=9",
          "VOICE_MAX_REPLY_CHARS=0", "DSLC8_X=1", "VOICE_LULL_HUMOR="]:
    try:
        RS.parse_env([b], "--ab")
        check(f"run_series reject {b!r}", "accepted", "rejected")
    except ValueError as e:
        check(f"run_series reject {b!r}", "rejected", "rejected")
check("no *_MODEL key allowed", [k for k in WP.T3_ENV_ALLOW if k.endswith("_MODEL")], [])
# 端末3 のコード (読むだけ): 許す名前は全部、端末3 が読む名前。モデル (_MODEL) は 1 つも許さない
T3_SRC = Path(WP.T3_DIR) / "src" / "mjlab_ctrl"
t3_files = sorted(T3_SRC.glob("*.py"))
if not t3_files:
    print(f"SKIP terminal 3 code checks: {T3_SRC} がありません (T3_DIR で場所を指定できる)")
else:
    src = "".join(p.read_text(encoding="utf-8") for p in t3_files)
    used = set(re.findall(r'"(VOICE_[A-Z0-9_]+)"', src))
    check("every allowed key is read by terminal 3 (no typos)", sorted(k for k in WP.T3_ENV_ALLOW if k not in used), [])
    check("terminal 3 model keys exist (so the deny is meaningful)", sorted(k for k in used if k.endswith("_MODEL")),
          ["VOICE_REALTIME_MODEL", "VOICE_TRANSCRIBE_MODEL", "VOICE_TTS_HEDGE_MODEL"])
    print(f"   allowed {len(WP.T3_ENV_ALLOW)} of {len(used)} VOICE_* keys terminal 3 reads; not allowed:",
          " ".join(sorted(used - set(WP.T3_ENV_ALLOW))))
done()
