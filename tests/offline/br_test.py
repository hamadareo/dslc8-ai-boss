# offline: only file reads (positions.csv, wav, conversation.jsonl, terminal3 logs). No network, writes nothing.
# 使い方: python br_test.py [runs/<試合> …] [-v]   (試合を省くと runs/ の読める試合を全部。runs/ が無ければ飛ばす。-v で文を全部出す)
# ★ 2026-10-10 (tests/offline へ移した時) 確かめを足した: どの試合でも body_reaction (部長の身体動作と店長の反応) が落ちずに
#   dict (metrics.json に書ける形) を返し、採点に渡す文にできる。runs/ には書かない (読む前と後で中身を比べる)
import sys, json, types
sys.modules["yaml"] = types.ModuleType("yaml")  # stub: yaml is only used to read the API key
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import _offline  # noqa: E402  (REPO を sys.path に・ネットよけ)
import analyze_run as A  # noqa: E402

verbose = "-v" in sys.argv[1:]
args = [a for a in sys.argv[1:] if a != "-v"]
if args:
    runs = [Path(a) for a in args]
else:
    R = _offline.runs_dir()
    if R is None:
        _offline.skip("runs/ がありません (本物の試合の記録を読むテスト)")
    runs = sorted(d for d in R.glob("*/") if all((d / f).exists() for f in ("meta.json", "conversation.jsonl", "positions.csv")))
    if not runs:
        _offline.skip("runs/ に読める試合 (meta.json・conversation.jsonl・positions.csv がそろった物) がありません")
before = _offline.tree_state(*runs)
fails = []
for run in runs:
    try:
        meta = json.loads((run / "meta.json").read_text(encoding="utf-8"))
        conv = [json.loads(l) for l in (run / "conversation.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
        t0 = A.t0_wall_of(run)
        if t0 is None or "started_wall" not in meta:
            print(f"SKIP {run.name}: positions.csv の時刻か meta.json の started_wall がありません")
            continue
        off = t0 - float(meta["started_wall"])
        robot, _ = A.speech_segments(run / "robot_voice.wav")
        robot = [(s - off, e - off) for s, e in robot]
        br = A.body_reaction(run, conv, robot, t0)
        txt = A.body_reaction_text(br)
        json.dumps(br, ensure_ascii=False)                       # metrics.json に書ける形
        ok = isinstance(br, dict) and isinstance(txt, str) and bool(txt) and (not br.get("available") or txt.startswith("(実測"))
        why = (f"available={br.get('available')} 身振り {len(br.get('boss_gestures') or [])} 回 / 歩き {len(br.get('boss_walks') or [])} 回"
               f" / 4m 以内で部長の方を向いていた {(br.get('overall') or {}).get('facing_boss_share_within_4m')}")
    except Exception as e:  # noqa: BLE001
        ok, txt, why = False, "", f"{type(e).__name__}: {e}"
    print(("PASS " if ok else "FAIL ") + f"{run.name}: {why}")
    if verbose:
        print("=====", run.name); print(txt); print()
    if not ok:
        fails.append(run.name)
changed = _offline.tree_diff(before, _offline.tree_state(*runs))
print(("PASS " if not changed else "FAIL ") + f"runs/ not written: {changed[:3]}")
print("ALL PASS" if not (fails or changed) else f"FAILED {fails}")
sys.exit(1 if fails or changed else 0)
