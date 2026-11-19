#!/usr/bin/env python3
"""テストの結果を分析して「改善依頼書」を作る (操作画面の「分析して改善に回す」ボタン)。

  python3 improve_request.py                 まだ改善に回していない試合 (分析していなければ先に分析)
  python3 improve_request.py --all           全試合
  python3 improve_request.py --runs A B ...  指定した試合

出力: improvements/<日時>_改善依頼.md と .json。回した試合は improvements/handoffs.json に記録し、次は新しい試合だけを対象にする。
依頼書は、そのまま開発 (Claude Code / Codex) に貼って使えるように、優先順位・根拠 (試合と時刻)・直す場所・直し方・
確かめ方 (どの部長タイプで、どの数値/項目が良くなれば OK か) をまとめる。端末3 のコードはこのスクリプトでは変えない。

★ 2026-10-10 OpenAI の料金を使う前に確かめる (手で動かすと、採点しない試合まで先に採点して送っていた):
  ・採点しない印の試合は飛ばす: 操作画面が meta.json の analysis (skipped / boss_failed / why) に書く物 = 止めた
    (analyze=false)・部長の失敗・部長が一言も話していない・画面を閉じた・部長を止めた後に端末3 を止めた 等。印の無い古い試合も、
    まだ終わっていない (meta.json に ended_wall が無い) 試合と、部長が一言も話していない試合は飛ばす。採点し直してある
    (evaluation.json に点がある) 試合は入れる。飛ばした試合は理由と一緒に出す。入れるなら --include-skipped
    (採点されていなければ先に採点する = OpenAI の料金)。
  ・OpenAI に送る前に見積もり (先に採点する試合の数と料金・改善依頼書のトークン数と料金。値段は api_cost.py の想定値、多めに)
    を出す。送るのは --yes の時か、端末 (標準入力・出力とも) で y と答えた時だけ。端末でなければ --yes が要る (送らずに終わる)。
    操作画面の「分析して改善に回す」は利用者がはっきり頼んだ物なので、web_panel.py が --yes を付ける。
  python3 improve_request.py --runs A B         (見積もりを見て y/N)
  python3 improve_request.py --yes              (確かめずに送る)
  終了コード: 0 = できた / 1 = 回す試合が無い・採点できた試合が無い / 2 = 送らなかった (確かめが無い・N)
"""
import argparse
import json
import os
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent
RUNS = HERE / "runs"
OUT = HERE / "improvements"
T3_DIR = Path(os.environ.get("T3_DIR") or Path.home() / "dslc8/robot")   # ロボット側 (端末3) のリポジトリ
PY = sys.executable
AREAS = ["プロンプト (configs/prompt_dslc8.txt)", "返事の処理 (live_dialogue.py の返事の手直し・フィルタ)",
         "テンポ・ターン (VAD・割り込み・相づち・沈黙の一手)", "身振り", "移動・エスコート・距離", "冒頭",
         "聞き取り (文字起こし・無視の判定)", "不具合", "テスト道具 (AI 部長側)", "その他"]
# ★ 2026-10-10 見積もりの決まり (多めに見る)。値段は api_cost.py の PRICES["scorer"] (gpt-5.5 の想定。読めなければこの値。
#   USD / 100 万トークン)。採点 (analyze_run.py) も改善依頼書も同じ値段で数える
DEFAULT_PRICES = {"in": 5.0, "out": 30.0}
REPLY_TOKENS_GUESS = 8000            # 改善依頼書の返事 (考える分を含む)。10/06 の 2 試合の依頼書は 5,698
SCORE_TOKENS_GUESS = (10000, 6000)   # 1 試合の採点 (送る, 返事) の目安。採点の記録 (evaluation.json の usage) があればその最大
ITEM_CHARS_GUESS = 6000              # まだ採点していない試合 1 つが依頼書に入る分の文字数 (採点済みの試合が無い時の目安)
ITEMS_MAX_CHARS, SUMMARY_MAX_CHARS = 60000, 15000     # 依頼書に入れる長さの上限 (build_prompt と同じ)
META_BAD = "meta.json を読めません"


def handoffs():
    p = OUT / "handoffs.json"
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {"runs": [], "requests": []}


def pick_runs(args):
    all_runs = sorted(d.name for d in RUNS.glob("*/") if (d / "meta.json").exists())
    if args.runs:
        return [r for r in args.runs if r in all_runs]
    if args.all:
        return all_runs
    done = set(handoffs()["runs"])
    return [r for r in all_runs if r not in done]


def scored(d):
    """採点できている (evaluation.json に総合点がある) か。"""
    try:
        return "total_100" in (Path(d) / "evaluation.json").read_text(encoding="utf-8")
    except OSError:
        return False


def skip_reason(d):
    """★ 2026-10-10 改善依頼に入れない理由 (入れるなら None)。採点し直してある (evaluation.json に点がある) 試合は入れる。
    ① 操作画面の「採点しない」の印 (meta.json の analysis.skipped / boss_failed。web_panel.py の _close_run が書く:
       止めた (analyze=false)・部長の失敗・部長が一言も話していない・画面を閉じた・部長を止めた後に端末3 を止めた 等)
    ② まだ終わっていない (meta.json に ended_wall が無い = 記録中か、締められなかった試合)
    ③ 部長が一言も話していない (会話の記録に部長の発言が無い。印の無い古い試合)"""
    d = Path(d)
    try:
        meta = json.loads((d / "meta.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return META_BAD
    if scored(d):
        return None
    an = meta.get("analysis") or {}
    if an.get("skipped") or an.get("boss_failed"):
        return ("部長の失敗" if an.get("boss_failed") else "採点しない印") + (f": {an['why']}" if an.get("why") else "")
    if not meta.get("ended_wall"):
        return "まだ終わっていない試合 (記録中か、締められなかった試合)"
    try:
        conv = (d / "conversation.jsonl").read_text(encoding="utf-8", errors="replace")
    except OSError:
        conv = ""
    if '"kind": "boss"' not in conv:
        return "部長が一言も話していない試合 (採点しても中身がありません)"
    return None


def select_runs(runs, include_skipped=False):
    """★ 2026-10-10 (入れる試合, [(飛ばす試合, 理由)])。include_skipped なら印の試合も入れる (meta.json を読めない試合は除く)。"""
    keep, skipped = [], []
    for r in runs:
        why = skip_reason(RUNS / r)
        if why and (not include_skipped or why == META_BAD):
            skipped.append((r, why))
        else:
            keep.append(r)
    return keep, skipped


def est_tokens(text):
    """★ 2026-10-10 トークン数のおおよそ (多めに): 日本語などの英数字でない文字は 1 字 1 トークン、英数字・記号は 3.5 字で 1。"""
    text = text or ""
    wide = sum(1 for c in text if ord(c) > 127)
    return int(wide + (len(text) - wide) / 3.5) + 1


def prices():
    """★ 2026-10-10 見積もりの値段 {"in", "out"} (USD / 100 万トークン)。api_cost.py の PRICES["scorer"] (読めなければ既定)。"""
    try:
        if str(HERE) not in sys.path:
            sys.path.insert(0, str(HERE))
        import api_cost  # noqa: PLC0415  (標準ライブラリだけ。読むだけで OpenAI には問い合わせない)
        p = api_cost.PRICES["scorer"]
        return {"in": float(p["in"]), "out": float(p["out"])}
    except Exception:  # noqa: BLE001
        return dict(DEFAULT_PRICES)


def score_tokens():
    """★ 2026-10-10 1 試合の採点の (送る, 返事) トークン数の見積もり: 採点の記録 (evaluation.json の usage) の新しい 10 試合の
    最大 (多めに)。記録が無ければ SCORE_TOKENS_GUESS。"""
    rows = []
    for d in sorted(RUNS.glob("*/"), reverse=True):
        try:
            u = json.loads((d / "evaluation.json").read_text(encoding="utf-8")).get("usage") or {}
        except (OSError, ValueError, AttributeError):
            continue
        if isinstance(u.get("input_tokens"), int) and isinstance(u.get("output_tokens"), int):
            rows.append((u["input_tokens"], u["output_tokens"]))
        if len(rows) >= 10:
            break
    if not rows:
        return SCORE_TOKENS_GUESS
    return max(r[0] for r in rows), max(r[1] for r in rows)


def estimate(items, summary_md, n_to_score, model):
    """★ 2026-10-10 OpenAI に送る前の見積もり。items = もう採点できている試合 (gather の形)、n_to_score = 先に採点する試合の数
    (採点の後、それぞれ依頼書に 1 試合分ずつ増える)。{"score_n", "score_in", "score_out", "score_usd", "req_in", "req_out",
    "req_usd", "total_usd", "prices", "model"}。"""
    pr = prices()
    s_in, s_out = score_tokens()
    ij = json.dumps(items, ensure_ascii=False)
    per_char = est_tokens(ij) / len(ij) if items else 0.8
    avg = len(ij) / len(items) if items else ITEM_CHARS_GUESS
    items_tok = min(ITEMS_MAX_CHARS, (len(ij) if items else 0) + n_to_score * avg) * per_char
    rest_tok = est_tokens(build_prompt([], summary_md)) + est_tokens(json.dumps(improvement_schema(), ensure_ascii=False))
    req_in = int(items_tok + rest_tok)
    usd = lambda i, o: (i * pr["in"] + o * pr["out"]) / 1e6  # noqa: E731
    score_usd = n_to_score * usd(s_in, s_out)
    req_usd = usd(req_in, REPLY_TOKENS_GUESS)
    return {"score_n": n_to_score, "score_in": s_in, "score_out": s_out, "score_usd": score_usd, "req_in": req_in,
            "req_out": REPLY_TOKENS_GUESS, "req_usd": req_usd, "total_usd": score_usd + req_usd, "prices": pr, "model": model}


def print_estimate(est, log=print):
    pr = est["prices"]
    log(f"[改善] OpenAI に送る前の見積もり (多めに。値段は api_cost.py の想定 = 100 万トークンあたり 送る ${pr['in']:g} / "
        f"返事 ${pr['out']:g}{'' if est['model'] == 'gpt-5.5' else '。' + est['model'] + ' も gpt-5.5 の値段で計算'}):")
    if est["score_n"]:
        log(f"[改善]   先に採点 (analyze_run.py・gpt-5.5): {est['score_n']} 試合 × 約 {est['score_in']:,} + {est['score_out']:,} "
            f"トークン → 約 ${est['score_usd']:.2f}")
    log(f"[改善]   改善依頼書 1 回 ({est['model']}): 送る 約 {est['req_in']:,} トークン + 返事 約 {est['req_out']:,} トークン"
        f" (考える分を含む) → 約 ${est['req_usd']:.2f}")
    log(f"[改善]   合計 約 ${est['total_usd']:.2f}")


def confirm(yes, ask=input):
    """★ 2026-10-10 OpenAI に送ってよいか。--yes なら送る。端末 (標準入力・出力とも) なら y/N を聞く。それ以外は送らない
    (操作画面の古い版のように出力をファイルに向けて動かされた時、見えない y/N を待って止まらないように)。"""
    if yes:
        return True
    try:
        tty = sys.stdin is not None and sys.stdin.isatty() and sys.stdout.isatty()
    except (AttributeError, ValueError, OSError):
        tty = False
    if not tty:
        print("[改善] OpenAI には送りませんでした。送るなら --yes を付けてください (端末ではないので y/N を聞けません)")
        return False
    try:
        ans = ask("[改善] OpenAI に送りますか? (上の料金がかかります) [y/N] ")
    except (EOFError, KeyboardInterrupt):
        ans = ""
    if str(ans).strip().lower() in ("y", "yes"):
        return True
    print("[改善] やめました (OpenAI には送っていません)")
    return False


def ensure_analyzed(runs, log):
    """採点されていない試合を先に分析・採点する (analyze_run.py = OpenAI の料金)。★ 2026-10-10 main が確かめた後だけ呼ぶ。"""
    for r in runs:
        d = RUNS / r
        if not scored(d):
            log(f"[改善] {r} を先に分析します")
            subprocess.run([PY, str(HERE / "analyze_run.py"), str(d)], timeout=900, stdin=subprocess.DEVNULL)
    subprocess.run([PY, str(HERE / "compare_runs.py")], timeout=120, stdin=subprocess.DEVNULL)


def gather(runs):
    items = []
    for r in runs:
        d = RUNS / r
        meta = json.loads((d / "meta.json").read_text(encoding="utf-8"))
        ev = json.loads((d / "evaluation.json").read_text(encoding="utf-8")) if (d / "evaluation.json").exists() else {}
        m = json.loads((d / "metrics.json").read_text(encoding="utf-8")) if (d / "metrics.json").exists() else {}
        if "total_100" not in ev:
            continue
        t3 = meta.get("terminal3", {})
        items.append({
            "run": r, "boss_type": (meta.get("style_def") or {}).get("label", meta.get("style")),
            "length_s": (meta.get("settings") or {}).get("duration"),
            "terminal3_version": f"{t3.get('branch')}@{str(t3.get('head'))[:7]} live_dialogue.py md5 "
                                 f"{str((t3.get('md5') or {}).get('src/mjlab_ctrl/live_dialogue.py'))[:8]}",
            "total_100": ev["total_100"], "scores": {k: v["score"] for k, v in ev["scores"].items()},
            "score_reasons": {k: v["reason"] for k, v in ev["scores"].items()},
            "summary": ev.get("summary"), "issues": ev.get("issues"), "good": ev.get("good"),
            "misspeaks": ev.get("misspeaks") or [],          # 言い間違え (読み間違い・誤った語・重複 等)
            "metrics": {"timing": {k: v for k, v in m.get("timing", {}).items() if k != "reply_latency_s"}
                        | {"reply_latency": {k: v for k, v in m.get("timing", {}).get("reply_latency_s", {}).items()
                                             if k != "values"}},
                        "position": m.get("position"), "terminal3": {k: v for k, v in (m.get("terminal3") or {}).items()
                                                                     if k != "エラーの行"},
                        "text": m.get("text")},
        })
    return items


def api_error_text(e):
    """OpenAI API の失敗を、操作画面に出す短い日本語にする (残高切れ・利用制限・キーの誤りを見分ける)。"""
    import urllib.error  # noqa: PLC0415
    if isinstance(e, urllib.error.HTTPError):
        try:
            body = e.read().decode("utf-8", "replace")
        except Exception:  # noqa: BLE001
            body = ""
        if e.code == 429 and ("insufficient_quota" in body or "no credits" in body):
            return ("OpenAI の残高がありません。platform.openai.com の Settings → Billing でクレジットを"
                    "足してから、もう一度押してください")
        if e.code == 429:
            return "OpenAI の利用制限に達しました (429)。少し待ってから、もう一度押してください"
        if e.code == 401:
            return "OpenAI の API キーが使えません (401)。端末3 の configs/config.yaml のキーを確認してください"
        return f"OpenAI API のエラー (HTTP {e.code}): {body[:200]}"
    return f"{type(e).__name__}: {e}"


def build_prompt(items, summary_md):
    """改善依頼書を頼む文 (★ 2026-10-10 見積もりにも使うので ask_llm から分けた。中身は前と同じ)。"""
    return f"""あなたは対話ロボット競技 DSLC8 のチームの開発リーダーです。ロボット「清水店長」(端末3) を、AI が演じる部長と
何試合か戦わせたテストの結果 (試合ごとの採点 Q1〜Q12・直すべき点・数値) をまとめて読み、開発に回す「改善依頼書」を作ってください。

## 前提
- 評価は 12 項目 (各 5 段階)。Q1〜Q4 (全体の印象: 心地よさ・顔を立てる/スタッフへの気配り・仕事の相手として・店長として) が総合の 50%、
  Q5〜Q12 (受け取る: 話の中身/声/体の動き/空間、伝える: 説得/テンポ/身振り/一緒に動く) が 50%。Q1〜Q4 を犠牲にしない。
- 採点は AI の目安で、1 試合ごとにぶれる。1 試合だけの指摘より、複数の試合・複数の部長タイプで繰り返し出る問題を優先する。
- 部長役は AI (テスト道具)。部長側の不自然さや、テスト道具の問題は「テスト道具 (AI 部長側)」として分けて書く (端末3 の改善と混ぜない)。
- 端末3 はすでに完成度が高い。大きな作り直しではなく、効果が大きく危険の少ない直しから並べる。
- 直す場所の分類: {', '.join(AREAS)}

## 試合ごとの結果 ({len(items)} 試合)
{json.dumps(items, ensure_ascii=False)[:ITEMS_MAX_CHARS]}

## 全試合のまとめ (版ごと・部長タイプごとの平均・よく出る指摘)
{summary_md[:SUMMARY_MAX_CHARS]}

## 作るもの
- overview: 全体の状況を 3〜5 文 (点の傾向、強み、いちばんの弱み)。
- priorities: 直す項目を優先順に最大 6 個。各項目は
  title (何を直すか、一言) / problem (何が起きているか) / evidence (根拠: 試合名と時刻、実際の発言や数値を引用。複数の試合で出ていれば全部) /
  questions (影響する評価項目) / area (直す場所の分類) / change (具体的な直し方。プロンプトの文案や判定の条件など、そのまま実装に使える粒度) /
  verify (確かめ方: どの部長タイプで何試合、どの数値・どの項目がどうなれば OK か) / risk (この直しで悪くなりうること) /
  confidence (高/中/低: 根拠の強さ)。
- 言い間違え: 各試合の misspeaks (読み間違い・誤った語・重複・言い直し) を見て、複数回出る物・直しやすい物 (発音辞書への追加、
  プロンプトの言い回し、読み上げ前の文の整え方) は priorities に入れる (area は発音辞書ならプロンプト/返事の処理のどちらか近い方)。
  「聞き取りの誤りの疑い」(部長側の耳の誤り) は端末3 の改善に入れない。
- tester_issues: テスト道具 (AI 部長) 側の問題 (あれば)。
- keep: 変えずに守るべき良い点。
- next_tests: 次に回すテスト (部長のタイプと試合数、何を見るため)。"""


def improvement_schema():
    """改善依頼書の返事の形 (★ 2026-10-10 見積もりにも使うので ask_llm から分けた。中身は前と同じ)。"""
    item_schema = {"type": "object", "additionalProperties": False, "properties": {
        "title": {"type": "string"}, "problem": {"type": "string"}, "evidence": {"type": "string"},
        "questions": {"type": "array", "items": {"type": "string"}}, "area": {"type": "string", "enum": AREAS},
        "change": {"type": "string"}, "verify": {"type": "string"}, "risk": {"type": "string"},
        "confidence": {"type": "string", "enum": ["高", "中", "低"]}},
        "required": ["title", "problem", "evidence", "questions", "area", "change", "verify", "risk", "confidence"]}
    schema = {"type": "object", "additionalProperties": False, "properties": {
        "overview": {"type": "string"}, "priorities": {"type": "array", "items": item_schema},
        "tester_issues": {"type": "array", "items": {"type": "string"}}, "keep": {"type": "array", "items": {"type": "string"}},
        "next_tests": {"type": "array", "items": {"type": "string"}}},
        "required": ["overview", "priorities", "tester_issues", "keep", "next_tests"]}
    return schema


def ask_llm(items, summary_md, model):
    """OpenAI (Responses API) に改善依頼書を頼む (料金がかかる。★ 2026-10-10 main が見積もりを出して確かめた後だけ呼ぶ)。"""
    try:
        key = (yaml.safe_load(open(T3_DIR / "configs/config.yaml", encoding="utf-8")) or {}).get("openai", {}).get("api_key")
    except OSError:
        key = None
    key = key or os.environ.get("OPENAI_API_KEY", "")
    body = {"model": model, "input": build_prompt(items, summary_md),
            "text": {"format": {"type": "json_schema", "name": "improvement", "schema": improvement_schema(), "strict": True}}}
    req = urllib.request.Request("https://api.openai.com/v1/responses", data=json.dumps(body).encode(),
                                 headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"})
    try:
        r = json.load(urllib.request.urlopen(req, timeout=600))
    except Exception as e:  # noqa: BLE001
        raise SystemExit(api_error_text(e)) from None      # 最後の行が操作画面に出る
    text = next(c["text"] for o in r.get("output", []) if o.get("type") == "message"
                for c in o.get("content", []) if c.get("type") == "output_text")
    out = json.loads(text)
    out["model"], out["usage"] = model, r.get("usage")
    return out


def write(items, plan, runs):
    ts = time.strftime("%Y%m%d_%H%M%S")
    OUT.mkdir(exist_ok=True)
    scores = [i["total_100"] for i in items]
    L = [f"# 改善依頼書 ({time.strftime('%Y-%m-%d %H:%M')})", "",
         "AI 部長テスター (ターミナル4) の結果から作成。端末3 (`$T3_DIR`) の改善に回す。", "",
         f"- 対象: {len(items)} 試合 (平均 {round(sum(scores) / len(scores), 1) if scores else '-'} 点 / "
         f"最低 {min(scores) if scores else '-'} / 最高 {max(scores) if scores else '-'})",
         "- 試合: " + ", ".join(f"`{i['run']}` ({i['boss_type']}, {i['total_100']}点)" for i in items),
         "- 端末3 の版: " + ", ".join(sorted({f"`{i['terminal3_version']}`" for i in items})), "",
         "## 全体", "", plan["overview"], "", "## 直す項目 (優先順)", ""]
    for n, p in enumerate(plan["priorities"], 1):
        L += [f"### {n}. {p['title']}  (確度: {p['confidence']} / {', '.join(p['questions'])} / {p['area']})", "",
              f"- **起きていること**: {p['problem']}", f"- **根拠**: {p['evidence']}", f"- **直し方**: {p['change']}",
              f"- **確かめ方**: {p['verify']}", f"- **注意 (悪くなりうること)**: {p['risk']}", ""]
    if plan["tester_issues"]:
        L += ["## テスト道具 (AI 部長) 側の問題", ""] + [f"- {x}" for x in plan["tester_issues"]] + [""]
    L += ["## 変えずに守る点", ""] + [f"- {x}" for x in plan["keep"]] + [""]
    L += ["## 次に回すテスト", ""] + [f"- {x}" for x in plan["next_tests"]] + [""]
    L += ["## 開発への渡し方", "",
          "この依頼書を Claude Code / Codex に貼り、「この改善依頼書の 1 番から順に、端末3 を直して。直したら AI 部長テスターの"
          "確かめ方どおりに試合をして、点が上がったか確かめて」と頼む。直した後の試合は `runs/summary.md` の「端末3 の版ごと」で比べられる。",
          "各試合の詳しいレポート: `~/dslc8/ai_boss_tester/runs/<試合>/report.md` (GPUサーバー)。", ""]
    md = OUT / f"{ts}_改善依頼.md"
    md.write_text("\n".join(L), encoding="utf-8")
    (OUT / f"{ts}_改善依頼.json").write_text(json.dumps({"runs": runs, "items": items, "plan": plan}, ensure_ascii=False,
                                                         indent=2), encoding="utf-8")
    h = handoffs()
    h["runs"] = sorted(set(h["runs"]) | set(runs))
    h["requests"].append({"file": md.name, "created": time.strftime("%Y-%m-%d %H:%M:%S"), "runs": runs})
    (OUT / "handoffs.json").write_text(json.dumps(h, ensure_ascii=False, indent=2), encoding="utf-8")
    return md


def main(argv=None):
    ap = argparse.ArgumentParser(description="テスト結果から改善依頼書を作る")
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--runs", nargs="*")
    ap.add_argument("--model", default="gpt-5.5")
    # ★ 2026-10-10 OpenAI の料金の確かめ
    ap.add_argument("--include-skipped", action="store_true",
                    help="採点しない印の試合 (止めた・部長の失敗・部長が一言も話していない・終わっていない) も入れる "
                         "(採点されていなければ先に採点する = OpenAI の料金)")
    ap.add_argument("--yes", "-y", action="store_true",
                    help="見積もりを出した後、確かめずに OpenAI に送る (操作画面のボタンはこれを付ける)")
    a = ap.parse_args(argv)
    runs = pick_runs(a)
    if not runs:
        print("[改善] まだ改善に回していない試合がありません (--all で全試合)")
        return 1
    # ★ 2026-10-10 採点しない印の試合は飛ばす (先に採点 = OpenAI の料金になるので)。飛ばした試合は理由と一緒に出す
    runs, skipped = select_runs(runs, a.include_skipped)
    for r, why in skipped:
        print(f"[改善] 飛ばします: {r} ({why})")
    if skipped:
        print(f"[改善] 採点しない印などの試合 {len(skipped)} 件を飛ばしました"
              + ("" if a.include_skipped else " (入れるなら --include-skipped。採点されていなければ先に採点します = OpenAI の料金)"))
    if not runs:
        print("[改善] 改善に回す試合がありません (採点しない印などの試合は飛ばしました)")
        return 1
    # ★ 2026-10-10 OpenAI に送る前に見積もりを出し、確かめる (--yes / 端末で y)。採点 (analyze_run.py) もこの後
    to_score = [r for r in runs if not scored(RUNS / r)]
    items0 = gather([r for r in runs if r not in to_score])
    if not items0 and not to_score:
        print("[改善] 採点できた試合がありません")
        return 1
    summary0 = (RUNS / "summary.md").read_text(encoding="utf-8") if (RUNS / "summary.md").exists() else ""
    print(f"[改善] 改善に回す試合 {len(runs)} 件" + (f" (うち先に採点する試合 {len(to_score)} 件: {', '.join(to_score)})"
                                                 if to_score else ""))
    print_estimate(estimate(items0, summary0, len(to_score), a.model))
    if not confirm(a.yes):
        return 2
    ensure_analyzed(runs, print)
    items = gather(runs)
    if not items:
        print("[改善] 採点できた試合がありません")
        return 1
    summary = (RUNS / "summary.md").read_text(encoding="utf-8") if (RUNS / "summary.md").exists() else ""
    print(f"[改善] {len(items)} 試合をまとめています…")
    plan = ask_llm(items, summary, a.model)
    u = plan.get("usage") or {}
    if isinstance(u, dict) and isinstance(u.get("input_tokens"), int):    # ★ 2026-10-10 見積もりと比べられるように
        out_t = u.get("output_tokens") if isinstance(u.get("output_tokens"), int) else 0
        print(f"[改善] OpenAI の使用量 (改善依頼書): 送る {u['input_tokens']:,} / 返事 {out_t:,} トークン")
    md = write(items, plan, [i["run"] for i in items])
    print(f"[改善] 改善依頼書: {md}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
