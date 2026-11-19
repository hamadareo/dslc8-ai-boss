"""★ 2026-10-10 offline verification of silence ownership on real runs (no OpenAI, no VOICEVOX, no API key).
Compares ORIGINAL analyze_run (baselines/analyze_run_before_1010c.py = 2026-10-10 02:33 の版) metrics vs NEW compute_metrics;
checks scorer input is byte-identical.
  使い方: python verify_silence.py [runs/<試合> …]   (省くと runs/20261010_*、無ければ runs/ の新しい 3 試合。runs/ が無ければ飛ばす)
  runs/ は読むだけ (前と後で中身を比べる)。refresh_metrics (metrics.json と report.md を作り直す) は一時の場所の写しで動かす。
  ★ 前の版と同じ数値になるかを見るので、analyze_run.py の数値 (沈黙の持ち主以外) をわざと変えた時は、ここが違いを知らせる
    (その時は baselines/ の前の版を新しくするか、このテストをやめる)
  ★ 2026-10-10 (鳴らさなかった返事): 新しい版は、端末3 が作ったが鳴らさなかった店長の返事 (analyze_run.robot_playback) を数値 (text)
    から外し、時刻合わせでは turns.jsonl に書かれない括弧書きの「店長> (…)」の行を数えない。前の版にも同じ物だけを渡して
    (robot_lines から鳴らさなかった返事を除く・画面の出力の写しで括弧書きの行を「店長> 」で始まらなくする) 比べる =
    「数値・採点に渡す文字列の違いは、その 2 つだけ」を確かめる"""
import copy, json, sys, urllib.request
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import _offline  # noqa: E402  (REPO を sys.path に・ネットよけ)
def _blocked(*a, **k): raise RuntimeError("network blocked in offline verification")
urllib.request.urlopen = _blocked                         # no network at all
ORIG = _offline.baseline("analyze_run_before_1010c.py")
if ORIG is None:
    _offline.skip("baselines/analyze_run_before_1010c.py がありません (前の版と比べるテスト)")
if sys.argv[1:]:
    runs = [Path(a) for a in sys.argv[1:]]
else:
    RUNS = _offline.runs_dir()
    if RUNS is None:
        _offline.skip("runs/ がありません (本物の試合の記録を読むテスト)")
    need = ("meta.json", "conversation.jsonl", "positions.csv", "boss_voice.wav", "robot_voice.wav")
    usable = sorted(d for d in RUNS.glob("*/") if all((d / f).exists() for f in need))
    runs = [d for d in usable if d.name.startswith("20261010_")] or usable[-3:]
    if not runs:
        _offline.skip("runs/ に録音と記録がそろった試合がありません")
orig = _offline.load("orig_ar", ORIG)
ar = _offline.load("analyze_run", _offline.REPO / "analyze_run.py")
for m in (orig, ar):                                      # never load keys / call the scorer / VOICEVOX
    m.T3_CONFIG = Path("/nonexistent/config.yaml")
    m.llm_evaluate = _blocked; m.misspeak_candidates = _blocked; m._reading = _blocked
    m.urllib.request.urlopen = _blocked

def neutral_copy(run):
    """★ 2026-10-10 前の版に渡す写し: 画面の出力の、turns.jsonl に書かれない括弧書きの「店長> (…)」の行を「店長> 」で始まらなくする。"""
    d = _offline.copy_run(run, scratch / (run.name + "_t3neutral"))
    f = d / "terminal3_screen.log"
    if f.exists():
        lines = f.read_text(encoding="utf-8", errors="replace").split("\n")
        f.write_text("\n".join(("(読まなかった行) " + l) if l.startswith("店長> ") and ar.t3_line_kind(l[4:])[0] not in ar.T3_LOGGED
                               else l for l in lines), encoding="utf-8")
    return d

def orig_metrics(run):                                    # = original analyze() lines up to metrics.json (verbatim logic)
    import csv, statistics as stats
    meta = json.loads((run / "meta.json").read_text(encoding="utf-8"))
    conv = [json.loads(l) for l in (run / "conversation.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
    boss, total = orig.speech_segments(run / "boss_voice.wav"); robot, _ = orig.speech_segments(run / "robot_voice.wav")
    t_offset, t0_wall = 0.0, None
    for r in csv.DictReader(open(run / "positions.csv", encoding="utf-8")):
        if float(r["elapsed_s"]) > 0:
            t0_wall = float(r["wall_time"]) - float(r["elapsed_s"]); t_offset = t0_wall - float(meta["started_wall"]); break
    shift = lambda segs: [(round(s - t_offset, 2), round(e - t_offset, 2)) for s, e in segs]
    tm = orig.timing_metrics(shift(boss), shift(robot), total)
    rl, src = orig.robot_lines(run)
    rl = [x for x, p in zip(rl, ar.robot_playback(run)) if not (p and p["played"] is False)]   # ★ 2026-10-10 鳴った返事だけ
    robot_texts = [t for _, role, t in rl if role == "assistant"] or [c["text"] for c in conv if c.get("kind") == "robot"]
    rep_n, rep_ex = orig.repeats(robot_texts)
    metrics = {"timing": tm, "position": orig.position_metrics(run / "positions.csv"), "terminal3": orig.t3_metrics(run / "terminal3_screen.log"),
               "text": {"robot_turns": len(robot_texts), "robot_chars_median": int(stats.median([len(t) for t in robot_texts])) if robot_texts else None,
                        "near_repeat_sentences": rep_n, "near_repeat_examples": rep_ex, "boss_turns": sum(1 for c in conv if c.get("kind") == "boss"),
                        "boss_moves": [c["text"] for c in conv if c.get("kind") == "move"]}, "speech_time_offset_s": round(t_offset, 2)}
    usage = next(iter(sorted((run / "terminal3_experiment").glob("*/usage.json"))), None)
    if usage: metrics["terminal3_usage"] = json.loads(usage.read_text(encoding="utf-8"))
    metrics["body_reaction"] = orig.body_reaction(neutral_copy(run), conv, shift(robot), t0_wall)   # ★ 2026-10-10 写しで
    return metrics

def strip_new(m):
    m = copy.deepcopy(m); m.pop("silence_owner", None); m.pop("robot_unplayed", None)   # ★ 2026-10-10 robot_unplayed も新しい欄
    for x in m["timing"]["silences_over_5s"]:
        for k in ar.SILENCE_EXTRA: x.pop(k, None)
    return m

fails = []
before = _offline.tree_state(*runs)
scratch = _offline.tmpdir("silence") / "runs_copy"; scratch.mkdir()
for run in runs:
    meta, conv = ar._load_run(run)
    new, _ = ar.compute_metrics(run, meta, conv)
    old = orig_metrics(run)
    same = strip_new(new) == json.loads(json.dumps(old))
    old_s = json.dumps({k: v for k, v in old.items() if k != "body_reaction"}, ensure_ascii=False)
    new_s = ar._scorer_metrics_json(new)
    ok = (same and old_s == new_s and old_s[:6000] == new_s[:6000] and "owner" not in new_s and "silence_owner" not in new_s
          and "robot_unplayed" not in new_s)
    so = new["silence_owner"]
    print(f"== {run.name}  metrics identical except new fields: {same}  scorer input identical: {old_s == new_s} ({len(new_s)} chars)")
    print("   沈黙の持ち主:", ar.silence_owner_line(so), "| 部長側の不調:", so.get("boss_failures"))
    print("   鳴らさなかった店長の返事 (前の版にも外して渡した):", [f"{x['at']} {x['text'][:16]}" for x in new["robot_unplayed"]["lines"]])
    for x in new["timing"]["silences_over_5s"]:
        print(f"   {ar.fmt_t(x['at_s'])} {x['len_s']:>5}s owner={x['owner']:8s} turn={x['turn']:6s} after={x['after']} walk={x['walking_frac']} "
              f"fail={x['boss_failure']} gen={x['boss_generating_s']}")
    # refresh_metrics は写し (一時の場所。録音は APFS の複製か、ふつうの写し) で: metrics.json / report.md を作り直せるか
    d = _offline.copy_run(run, scratch / run.name)
    ar.refresh_metrics(d)
    refreshed = json.loads((d / "metrics.json").read_text(encoding="utf-8"))
    ok_refresh = refreshed == json.loads(json.dumps(new, ensure_ascii=False)) and (d / "report.md").exists()
    print(("PASS " if ok else "FAIL ") + f"{run.name}: same metrics as the baseline (+ new fields), same scorer input")
    print(("PASS " if ok_refresh else "FAIL ") + f"{run.name}: refresh_metrics on a copy rewrites metrics.json (= compute_metrics) + report.md")
    if not (ok and ok_refresh): fails.append(run.name)
changed = _offline.tree_diff(before, _offline.tree_state(*runs))
print(("PASS " if not changed else "FAIL ") + f"runs/ not written: {changed[:3]}")
if changed: fails.append("runs/ changed")
print("ALL PASS" if not fails else f"FAILED {fails}")
sys.exit(1 if fails else 0)
