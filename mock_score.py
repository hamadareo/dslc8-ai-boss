#!/usr/bin/env python3
"""模擬採点 (料金ゼロ): 本物の採点 (analyze_run.py、gpt-5.5) と同じ指示文を LM Studio の qwen に送り、mock_evaluation.json にだけ書く。
★ 絶対値は見ない。プロンプトを変える前後の相対比較だけに使う (設計書 docs/superpowers/specs/2026-10-13-score85-design.md 4-2)。
  本物の evaluation.json・report.md・metrics.json には触れない。

  python mock_score.py RUN_DIR...                 採点して mock_evaluation.json を書く (済みの物は --force で採点し直す)
  python mock_score.py --summary RUN_DIR...       表 (試合ごとの Q1〜Q12・総合) と中央値 (採点はしない)
  python mock_score.py --compare A_DIR B_DIR      A と B (それぞれ試合のフォルダの親。シンボリックリンク可) の中央値を並べる
  --llm http://127.0.0.1:1234/v1  --model qwen3.5-35b-a3b  --timeout 600
"""
import argparse
import json
import re
import statistics
import sys
import urllib.error
import urllib.request
from pathlib import Path

import analyze_run as A

DEFAULT_LLM = "http://127.0.0.1:1234/v1"
DEFAULT_MODEL = "qwen3.5-35b-a3b"


def _extract_json(text):
    """返事の中の最初の JSON の物 ({ … }) を取り出す (<think>…</think> や前後の文章は捨てる)。"""
    text = re.sub(r"<think>.*?</think>", "", text or "", flags=re.S)
    start = text.find("{")
    if start < 0:
        raise ValueError("JSON が見つからない")
    depth = 0
    in_str = False
    esc = False
    for i in range(start, len(text)):
        ch = text[i]
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return json.loads(text[start:i + 1])
    raise ValueError("JSON が閉じていない")


def mock_evaluate(run, llm_url=DEFAULT_LLM, model=DEFAULT_MODEL, timeout=600):
    """1 試合を模擬採点して mock_evaluation.json に書く。読めない返事は {"error": …} を書いて返す (落ちない)。"""
    run = Path(run)
    out = {"mock": True, "model": model, "llm_url": llm_url, "run": run.name}
    if not (run / "conversation.jsonl").exists() or not (run / "meta.json").exists():
        # 試合でないフォルダ (付属の _voice 等・打ち切った試合): 指示文を送らず、失敗として書く (summarize/medians は error の行を数えない)
        out["error"] = "試合の記録でない (conversation.jsonl / meta.json が無い)"
        (run / "mock_evaluation.json").write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
        return out
    meta, conv = A._load_run(run)
    if not conv:
        out["error"] = "会話が空 (conversation.jsonl に発言が無い)"
        (run / "mock_evaluation.json").write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
        return out
    metrics, t0_wall = A.compute_metrics(run, meta, conv)       # metrics.json には書かない (analyze と違う)
    body_text = A.body_reaction_text(metrics["body_reaction"])
    conv_text = A.merged_conversation(run, conv, t0_wall)
    cands = A.misspeak_candidates(run, conv, t0_wall)
    prompt = A.evaluation_prompt(run, meta, conv_text, metrics, cands, body_text)
    body = {"model": model, "temperature": 0.0, "reasoning_effort": "none",
            "messages": [{"role": "user", "content": prompt}],
            "response_format": {"type": "json_schema",
                                "json_schema": {"name": "evaluation", "strict": True, "schema": A.evaluation_schema()}}}
    text = None
    try:
        req = urllib.request.Request(llm_url.rstrip("/") + "/chat/completions", data=json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json"})
        r = json.load(urllib.request.urlopen(req, timeout=timeout))
        text = r["choices"][0]["message"]["content"]
        ev = _extract_json(text)
        if not isinstance(ev.get("scores"), dict) or any(q not in ev["scores"] for q in A.QUESTIONS):
            raise ValueError("scores に Q1〜Q12 が揃っていない")
        out.update(ev)
        out.update(A.score_totals(ev["scores"]))
    except urllib.error.HTTPError as e:
        # LM Studio の失敗 (モデル未読込・response_format 非対応 等) は本文に理由がある: raw に残す
        try:
            text = e.read().decode("utf-8", "replace")
        except Exception:  # noqa: BLE001
            pass
        out["error"] = f"HTTPError: {e.code} {str(e.reason)[:120]}"
        if text:
            out["raw"] = text[:400]
    except Exception as e:  # noqa: BLE001
        out["error"] = f"{type(e).__name__}: {str(e)[:200]}"
        if text:
            out["raw"] = text[:400]
    (run / "mock_evaluation.json").write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    return out


def summarize(runs):
    """mock_evaluation.json のある試合の行 (run, error, total_100, part1_mean, Q1〜Q12)。"""
    rows = []
    for r in runs:
        p = Path(r) / "mock_evaluation.json"
        if not p.exists():
            continue
        ev = json.loads(p.read_text(encoding="utf-8"))
        row = {"run": Path(r).name, "error": ev.get("error"), "total_100": ev.get("total_100"),
               "part1_mean": ev.get("part1_mean")}
        for q in A.QUESTIONS:
            row[q] = (ev.get("scores") or {}).get(q, {}).get("score")
        rows.append(row)
    return rows


def medians(runs):
    rows = [r for r in summarize(runs) if not r["error"]]
    keys = ["total_100", "part1_mean"] + list(A.QUESTIONS)
    med = {k: (statistics.median(r[k] for r in rows) if rows else None) for k in keys}
    med["n"] = len(rows)
    return med


def _print_table(rows, med):
    qs = list(A.QUESTIONS)
    print("試合 | 総合 | 第1部 | " + " | ".join(qs))
    for r in rows:
        if r["error"]:
            print(f"{r['run']} | (失敗: {r['error'][:60]})")
            continue
        print(f"{r['run']} | {r['total_100']} | {r['part1_mean']} | " + " | ".join(str(r[q]) for q in qs))
    print(f"中央値 (n={med['n']}) | {med['total_100']} | {med['part1_mean']} | " + " | ".join(str(med[q]) for q in qs))


def _runs_under(d):
    return sorted(p for p in Path(d).iterdir() if (p / "mock_evaluation.json").exists())


def main(argv=None):
    ap = argparse.ArgumentParser(description="模擬採点 (LM Studio)。相対比較専用")
    ap.add_argument("runs", nargs="*")
    ap.add_argument("--llm", default=DEFAULT_LLM)
    ap.add_argument("--model", default=DEFAULT_MODEL)
    ap.add_argument("--timeout", type=float, default=600)
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--summary", action="store_true")
    ap.add_argument("--compare", nargs=2, metavar=("A", "B"))
    a = ap.parse_args(argv)
    if a.compare:
        for label, d in zip(("A", "B"), a.compare):
            runs = _runs_under(d)
            print(f"== {label}: {d}")
            _print_table(summarize(runs), medians(runs))
        return 0
    runs = [Path(r) for r in a.runs]
    if not a.summary:
        for r in runs:
            if (r / "mock_evaluation.json").exists() and not a.force:
                print(f"[mock] {r.name}: 済み (--force で採点し直す)", flush=True)
                continue
            ev = mock_evaluate(r, a.llm, a.model, a.timeout)
            print(f"[mock] {r.name}: " + (f"失敗 {ev['error']}" if ev.get("error")
                                          else f"総合 {ev['total_100']} 第1部 {ev['part1_mean']}"), flush=True)
    _print_table(summarize(runs), medians(runs))
    return 0


if __name__ == "__main__":
    sys.exit(main())
