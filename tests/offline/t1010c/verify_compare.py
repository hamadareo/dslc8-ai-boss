"""★ 2026-10-10 offline: compare_runs.py (A/B の組・部長のモデル・沈黙の持ち主の欄) を本物の試合の記録の写しで確かめる。
runs/ の各試合の小さいファイル (meta.json・metrics.json・evaluation.json・boss_stdout.log) を一時の場所へ写し、そこに
A/B の組 (ab_test: A = 既定 / B = VOICE_LULL_PLAYFUL=0 / B だが端末3 に渡せなかった) の試合を 3 つ足して compare_runs.main() を
動かす (summary.csv / summary.md も一時の場所に書く)。runs/ には書かない (前と後で中身を比べる)。runs/ が無ければ飛ばす。"""
import csv
import json
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import _offline  # noqa: E402  (REPO を sys.path に・ネットよけ)

RUNS = _offline.runs_dir()
if RUNS is None:
    _offline.skip("runs/ がありません (本物の試合の記録を読むテスト)")
src_runs = sorted(d for d in RUNS.glob("*/") if (d / "meta.json").exists())
complete = [d for d in src_runs if all((d / f).exists() for f in ("metrics.json", "boss_stdout.log"))]
if not complete:
    _offline.skip("runs/ に meta.json・metrics.json・boss_stdout.log がそろった試合がありません")
# A/B の写しの元 (2026-10-10 に確かめた 2 試合があればそれ、無ければ新しい方の 2 試合)
names = {d.name: d for d in complete}
base_a = names.get("20261010_011503_standard") or complete[-1]
base_b = names.get("20261010_010542_impatient") or complete[-2 if len(complete) > 1 else -1]
before = _offline.tree_state(*src_runs)

S = _offline.tmpdir("compare") / "runs"
S.mkdir()
for d in src_runs:
    o = S / d.name
    o.mkdir()
    for f in ("meta.json", "metrics.json", "evaluation.json", "boss_stdout.log"):
        if (d / f).exists():
            shutil.copy2(d / f, o / f)
SYN = (("20991011_000001_standard", base_a, "A", {}, True),
       ("20991011_000002_standard", base_b, "B", {"VOICE_LULL_PLAYFUL": "0"}, True),
       ("20991011_000003_standard", base_a, "B", {"VOICE_LULL_PLAYFUL": "0"}, False))      # 端末3 がすでに動いていて渡せなかった
for name, base, arm, env, applied in SYN:
    o = S / name
    shutil.copytree(S / base.name, o)
    m = json.loads((o / "meta.json").read_text(encoding="utf-8"))
    m.setdefault("terminal3", {})["env_overrides"] = env
    m["ab"] = {"series": "ab_test", "arm": arm, "override": {"VOICE_LULL_PLAYFUL": "0"}}
    m["terminal3"]["launch"] = {"by_panel_for_this_run": applied, "env_applied": env if applied else {}}
    (o / "meta.json").write_text(json.dumps(m, ensure_ascii=False), encoding="utf-8")

cr = _offline.load("compare_runs", _offline.REPO / "compare_runs.py")
cr.RUNS = S
cr.main()
fails = []


def check(name, got, want):
    ok = got == want
    print(("PASS " if ok else "FAIL ") + f"{name}: {got!r}" + ("" if ok else f" (want {want!r})"))
    if not ok:
        fails.append(name)


md = (S / "summary.md").read_text(encoding="utf-8")
rows = {r["run"]: r for r in csv.DictReader(open(S / "summary.csv", encoding="utf-8"))}
cols = list(next(iter(rows.values())).keys())
print("csv cols:", cols[-12:])
check("rows = runs with meta.json + 3 synthetic", len(rows), len(src_runs) + 3)
check("new columns present", [c for c in ("boss_model", "t3_env", "t3_env_applied", "ab_series", "ab_arm", "silences_robot_turn",
                                           "silences_robot_turn_s", "silences_boss_turn", "silences_boss_turn_s",
                                           "silences_boss_turn_boss_failure", "silences_walking", "silences_with_boss_failure")
                               if c not in cols], [])
check("synthetic A/B rows (t3_env, applied, series, arm)",
      [(rows[n]["t3_env"], rows[n]["t3_env_applied"], rows[n]["ab_series"], rows[n]["ab_arm"]) for n, *_ in SYN],
      [("", "True", "ab_test", "A"), ("VOICE_LULL_PLAYFUL=0", "True", "ab_test", "B"), ("VOICE_LULL_PLAYFUL=0", "False", "ab_test", "B")])
check("synthetic rows keep the base run's boss model + silences",
      [tuple(rows[n][k] for k in ("boss_model", "silences_robot_turn", "silences_boss_turn")) for n, *_ in SYN],
      [tuple(rows[b.name][k] for k in ("boss_model", "silences_robot_turn", "silences_boss_turn")) for _, b, *_ in SYN])
# 沈黙の持ち主の欄 = metrics.json の silence_owner.by_owner (前の分析の試合は空欄)
bad = []
for d in src_runs:
    by = None
    if (d / "metrics.json").exists():
        by = (json.loads((d / "metrics.json").read_text(encoding="utf-8")).get("silence_owner") or {}).get("by_owner")
    want = (str(by["robot"]["n"]), str(by["boss"]["n"]), str(by["walking"]["n"])) if by else ("", "", "")
    r = rows[d.name]
    if (r["silences_robot_turn"], r["silences_boss_turn"], r["silences_walking"]) != want:
        bad.append(d.name)
check("silence columns = metrics.json silence_owner (empty for older analyses)", bad, [])
print(f"   runs with silence_owner: {sum(1 for r in rows.values() if r['silences_boss_turn'])} / {len(rows)}")
ab_lines = [l for l in md.splitlines() if l.startswith("| `ab_test` |")]
check("summary.md A/B table: A, B, B − A", [l.split(" | ")[1] for l in ab_lines], ["A", "B", "B − A"])
check("A/B table leaves out the not-applied run (B = 1 run)", ab_lines[1].split(" | ")[3].split(" (")[0] if len(ab_lines) > 1 else None, "1")
check("run list marks the not-applied run", any(l.startswith("| 20991011_000003_standard |") and "⚠未適用" in l for l in md.splitlines()), True)
changed = _offline.tree_diff(before, _offline.tree_state(*src_runs))
check("runs/ not written", changed[:3], [])
print("ALL PASS" if not fails else f"FAILED {fails}")
sys.exit(1 if fails else 0)
