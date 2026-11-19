#!/usr/bin/env python3
"""全試合の分析結果を並べて比べる: runs/summary.csv と runs/summary.md を作る。

- 試合ごと: 採点 (Q1〜Q12・総合)・返事の速さ・沈黙・重なり・繰り返し・距離・端末3 の判断
- 端末3 の版ごと (ブランチ + コミット + 主要ファイルの指紋) の平均: 変更で良くなったか悪くなったかを見る
- 部長のタイプごとの平均: どの相手が苦手か
- ★ 2026-10-10 端末3 の環境の A/B (run_series.py --ab の組ごとに A = 既定 / B = 上書き)
- ★ 2026-10-10 5 秒超の沈黙の持ち主 (店長の番 / 部長の番。analyze_run.py の silence_owner。採点には渡していない)・部長のモデル
- よく出る直すべき点 (分類ごとの件数と、最近の例)

  python3 compare_runs.py
"""
import csv
import json
import re
import statistics as st
import sys
from collections import Counter, defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
RUNS = HERE / "runs"
QS = [f"Q{i}" for i in range(1, 13)]


def t3_env(meta):
    """★ 2026-10-10 端末3 に渡した環境変数 (run_series.py の --t3-env / --ab)。(「K=V K2=V2」, A/B の組, 腕, 渡せたか)。
    渡せたか: 操作画面がこの試合のために端末3 を起動して渡した = True、端末3 がすでに動いていて渡せなかった = False、記録なし = None。"""
    t3 = meta.get("terminal3") or {}
    env = t3.get("env_overrides") or {}
    ab = meta.get("ab") or {}
    launch = t3.get("launch")
    applied = None if not isinstance(launch, dict) or not (env or ab) else bool(launch.get("by_panel_for_this_run"))
    return " ".join(f"{k}={v}" for k, v in sorted(env.items())), ab.get("series"), ab.get("arm"), applied


def t3_env_label(r):
    """試合一覧の「端末3 の環境」の欄 (表の中なので「|」は使わない。値の文字は web_panel.py が限っている)。"""
    s = (f"{r['ab_arm']}: " + (r["t3_env"] or "既定")) if r.get("ab_arm") else (r.get("t3_env") or "")
    return s + (" ⚠未適用" if r.get("t3_env_applied") is False else "")


def version(meta):
    t3 = meta.get("terminal3", {})
    md5 = t3.get("md5", {})
    fp = "".join((md5.get(f) or "------")[:3] for f in ("src/mjlab_ctrl/live_dialogue.py", "configs/prompt_dslc8.txt"))
    # ★ 2026-10-10 端末3 に環境変数を渡した試合 (A/B の B 等) は別の版として数える (同じコードでも動きが違う)
    env = t3_env(meta)[0]
    return f"{t3.get('branch', '?')}@{str(t3.get('head', '?'))[:7]}+{fp}" + (f" [{env}]" if env else "")


BOSS_MODEL_PATS = (r"\[local\] 部長の頭のモデル: (\S+)", r"モデルを自動で選びました: (\S+)",
                   r"モデル=(\S+) \(ローカル\)", r"\] 店長=.*?モデル=(\S+)  声=")


def boss_model(d, meta):
    """★ 2026-10-10 部長の頭のモデル (boss_stdout.log の「[local] 部長の頭のモデル: …」。古い記録は「モデルを自動で選びました: …」、
    OpenAI Realtime は「モデル=gpt-realtime…」)。部長のモデルが違う試合どうしは比べにくい (今日の gemma-2-9b と qwen2.5-7b)。"""
    try:
        t = (d / "boss_stdout.log").read_text(encoding="utf-8", errors="replace")[:20000]
    except OSError:
        t = ""
    for pat in BOSS_MODEL_PATS:
        ms = [m for m in re.findall(pat, t) if m != "auto"]
        if ms:
            return ms[0]
    bm = str(meta.get("boss_model") or "")
    return None if (not bm or "auto" in bm) else bm


def load():
    rows = []
    for d in sorted(p for p in RUNS.glob("*/") if (p / "meta.json").exists()):
        meta = json.loads((d / "meta.json").read_text(encoding="utf-8"))
        m = json.loads((d / "metrics.json").read_text(encoding="utf-8")) if (d / "metrics.json").exists() else None
        ev = json.loads((d / "evaluation.json").read_text(encoding="utf-8")) if (d / "evaluation.json").exists() else None
        env, series, arm, applied = t3_env(meta)
        r = {"run": d.name, "started": meta.get("started"), "style": meta.get("style"),
             "style_label": (meta.get("style_def") or {}).get("label", meta.get("style")),
             "set_duration_s": (meta.get("settings") or {}).get("duration"), "version": version(meta),
             "analyzed": m is not None, "scored": bool(ev and "total_100" in ev),
             "boss_model": boss_model(d, meta), "t3_env": env, "t3_env_applied": applied, "ab_series": series, "ab_arm": arm}
        if m:
            tm = m["timing"]
            r.update({"latency_median_s": tm["reply_latency_s"]["median"], "latency_max_s": tm["reply_latency_s"]["max"],
                      "longest_silence_s": tm["longest_silence_s"], "silences_over_5s": len(tm["silences_over_5s"]),
                      "boss_cut_in": len(tm["boss_started_while_robot_talking_at_s"]),
                      "robot_cut_in": len(tm["robot_started_while_boss_talking_at_s"]),
                      "robot_utt_over_15s": tm["robot_utterance_len_s"]["over_15s"],
                      "near_repeats": m["text"]["near_repeat_sentences"], "robot_turns": m["text"]["robot_turns"],
                      "min_distance_m": m.get("position", {}).get("min_distance_m"),
                      "t3_errors": m.get("terminal3", {}).get("エラー"), "lull_remarks": m.get("terminal3", {}).get("一段落の一言")})
            # ★ 2026-10-10 5 秒超の沈黙の持ち主 (analyze_run.py の silence_owner。前の分析の試合には無い = 空欄)
            by = (m.get("silence_owner") or {}).get("by_owner")
            if by:
                r.update({"silences_robot_turn": by["robot"]["n"], "silences_robot_turn_s": by["robot"]["total_s"],
                          "silences_boss_turn": by["boss"]["n"], "silences_boss_turn_s": by["boss"]["total_s"],
                          "silences_boss_turn_boss_failure": by["boss"]["with_boss_failure"],
                          "silences_walking": by["walking"]["n"],
                          "silences_with_boss_failure": sum(v["with_boss_failure"] for v in by.values())})
        if r["scored"]:
            r.update({"total_100": ev["total_100"], "part1": ev["part1_mean"], "part23": ev["part23_mean"]})
            r.update({q: ev["scores"][q]["score"] for q in QS})
            r["_issues"] = ev.get("issues", [])
        rows.append(r)
    return rows


def mean(xs):
    xs = [x for x in xs if isinstance(x, (int, float)) and not isinstance(x, bool)]
    return round(st.mean(xs), 2) if xs else None


def mean_cell(rs, key):
    """平均。値のある試合が一部だけなら「平均 (k 試合)」(沈黙の持ち主は 2026-10-10 より前の分析の試合には無い)。"""
    k = sum(1 for r in rs if isinstance(r.get(key), (int, float)))
    v = mean(r.get(key) for r in rs)
    return "-" if v is None else (f"{v}" if k == len(rs) else f"{v} ({k} 試合)")


def silence_cell(r, who):
    """試合一覧の「店長の番の沈黙」「部長の番の沈黙」の欄: 回数 (合計秒。部長の番は部長の不調と重なった数も)。"""
    n = r.get(f"silences_{who}_turn")
    if n is None:
        return "-"
    out = f"{n} ({r.get(f'silences_{who}_turn_s')}秒" if n else "0"
    if n and who == "boss" and r.get("silences_boss_turn_boss_failure"):
        out += f"・不調 {r['silences_boss_turn_boss_failure']}"
    return out + (")" if n else "")


def main():
    rows = load()
    cols = ["run", "started", "style_label", "set_duration_s", "version", "total_100", "part1", "part23", *QS,
            "latency_median_s", "latency_max_s", "longest_silence_s", "silences_over_5s", "boss_cut_in", "robot_cut_in",
            "robot_utt_over_15s", "near_repeats", "robot_turns", "min_distance_m", "t3_errors", "lull_remarks",
            # ★ 2026-10-10 部長のモデル・端末3 に渡した環境変数 (A/B)・5 秒超の沈黙の持ち主
            "boss_model", "t3_env", "t3_env_applied", "ab_series", "ab_arm",
            "silences_robot_turn", "silences_robot_turn_s", "silences_boss_turn", "silences_boss_turn_s",
            "silences_boss_turn_boss_failure", "silences_walking", "silences_with_boss_failure"]
    with open(RUNS / "summary.csv", "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=cols, extrasaction="ignore")
        w.writeheader()
        for r in rows:
            w.writerow(r)
    scored = [r for r in rows if r["scored"]]
    L = ["# テスト記録のまとめ", "", f"試合 {len(rows)} 件 (採点済み {len(scored)} 件)。採点は AI による目安 (12 項目 Q1〜Q12、100 点換算)。", ""]

    def table(title, key):
        g = defaultdict(list)
        for r in scored:
            g[r[key]].append(r)
        out = [f"## {title}", "", "| " + ("端末3 の版" if key == "version" else "部長のタイプ") +
               " | 試合 | 総合 | 第1部 | 第2・3部 | 返事 (中央値秒) | 5秒超の沈黙 | 店長の番の沈黙 | 部長の番の沈黙 | 繰り返し | 最低の項目 |",
               "|---|---|---|---|---|---|---|---|---|---|---|"]
        for k, rs in g.items():
            qm = {q: mean(r[q] for r in rs) for q in QS}
            low = sorted(qm.items(), key=lambda x: x[1])[:3]
            out.append(f"| `{k}` | {len(rs)} | {mean(r['total_100'] for r in rs)} | {mean(r['part1'] for r in rs)} | "
                       f"{mean(r['part23'] for r in rs)} | {mean(r.get('latency_median_s') for r in rs)} | "
                       f"{mean(r.get('silences_over_5s') for r in rs)} | {mean_cell(rs, 'silences_robot_turn')} | "
                       f"{mean_cell(rs, 'silences_boss_turn')} | {mean(r.get('near_repeats') for r in rs)} | "
                       + ", ".join(f"{q} {v}" for q, v in low) + " |")
        return out + [""]

    def ab_table():
        """★ 2026-10-10 run_series.py --ab の組ごとに、A (既定) と B (端末3 の環境変数を上書き) を並べる (採点前の試合も数える)。"""
        ab = [r for r in rows if r.get("ab_series") and r.get("ab_arm") and r.get("t3_env_applied") is not False]
        if not ab:
            return []
        out = ["## 端末3 の環境の A/B (同じ組の中で比べる。A = 既定、B = 上書き。端末3 に渡せなかった試合は除く)", "",
               "| 組 | 腕 | 端末3 の環境 | 試合 (採点済み) | 総合 | 第1部 | 第2・3部 | 返事 (中央値秒) | 店長の番の沈黙 | 部長の番の沈黙 | 部長のモデル |",
               "|---|---|---|---|---|---|---|---|---|---|---|"]
        for series in sorted({r["ab_series"] for r in ab}, reverse=True):
            arms = defaultdict(list)
            for r in ab:
                if r["ab_series"] == series:
                    arms[r["ab_arm"]].append(r)
            means = {}
            for arm in sorted(arms):
                rs = arms[arm]
                sc = [r for r in rs if r["scored"]]
                means[arm] = {k: mean(r.get(k) for r in (sc if k in ("total_100", "part1", "part23") else rs))
                              for k in ("total_100", "part1", "part23", "latency_median_s", "silences_robot_turn",
                                        "silences_boss_turn")}
                v = means[arm]
                out.append(f"| `{series}` | {arm} | {' / '.join(sorted({r['t3_env'] or '既定' for r in rs}))} | "
                           f"{len(rs)} ({len(sc)}) | {v['total_100']} | {v['part1']} | {v['part23']} | {v['latency_median_s']} | "
                           f"{v['silences_robot_turn']} | {v['silences_boss_turn']} | "
                           f"{', '.join(sorted({r.get('boss_model') or '?' for r in rs}))} |")
            if "A" in means and "B" in means:
                dif = {k: (round(means["B"][k] - means["A"][k], 2) if None not in (means["A"][k], means["B"][k]) else "-")
                       for k in means["A"]}
                out.append(f"| `{series}` | B − A | | | {dif['total_100']} | {dif['part1']} | {dif['part23']} | "
                           f"{dif['latency_median_s']} | {dif['silences_robot_turn']} | {dif['silences_boss_turn']} | |")
        return out + ["", "(部長のモデルが腕で違う時・試合が少ない時は差を信じすぎない。部長の番の沈黙は部長役 (テスト道具) の側)", ""]
    if scored:
        L += table("端末3 の版ごと (変更で良くなったか)", "version")
        L += table("部長のタイプごと (どの相手が苦手か)", "style_label")
    L += ab_table()
    if scored:
        cat = Counter()
        recent = defaultdict(list)
        for r in sorted(scored, key=lambda r: r["run"], reverse=True):
            for it in r["_issues"]:
                cat[it["category"]] += 1
                if len(recent[it["category"]]) < 3:
                    recent[it["category"]].append(f"{r['run']} [{it['at']}] {it['problem']} → {it['fix']}")
        L += ["## よく出る直すべき点 (分類ごとの件数と最近の例)", ""]
        for c, n in cat.most_common():
            L.append(f"### {c} ({n} 件)")
            L += [f"- {x}" for x in recent[c]] + [""]
    # ★ 2026-10-10 店長の番の沈黙 / 部長の番の沈黙 (5 秒超。回数と合計秒、部長の番は部長の不調と重なった数)・部長のモデル・
    #   端末3 に渡した環境変数 (A/B の腕) の欄を足した
    L += ["## 試合一覧", "", "| 試合 | 部長 | 版 | 総合 | 返事(秒) | 最長沈黙(秒) | 店長の番の沈黙 | 部長の番の沈黙 | 繰り返し | "
          "最小距離(m) | 部長のモデル | 端末3 の環境 |", "|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for r in sorted(rows, key=lambda r: r["run"], reverse=True):
        L.append(f"| {r['run']} | {r['style_label']} | `{r['version']}` | {r.get('total_100', '-')} | {r.get('latency_median_s', '-')} | "
                 f"{r.get('longest_silence_s', '-')} | {silence_cell(r, 'robot')} | {silence_cell(r, 'boss')} | "
                 f"{r.get('near_repeats', '-')} | {r.get('min_distance_m', '-')} | {r.get('boss_model') or '-'} | {t3_env_label(r)} |")
    (RUNS / "summary.md").write_text("\n".join(L) + "\n", encoding="utf-8")
    print(f"[まとめ] {RUNS / 'summary.md'} ({len(rows)} 試合)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
