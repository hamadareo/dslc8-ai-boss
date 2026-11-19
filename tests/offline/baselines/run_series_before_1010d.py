#!/usr/bin/env python3
"""操作画面 (http://127.0.0.1:8765) から、性格を順番に 1 試合ずつ回して点数を集める (テスト用)。
  python3 run_series.py stubborn logical impatient     (既定 5 分。--minutes で変える)
試合が終わって採点が出るまで待ってから次へ。結果は 1 行ずつ表示し、最後に一覧を出す。

★ 2026-10-10
  --repeat N                  性格の並びを N 回くり返す
  --expect-boss-model NAME    部長の頭のモデル (boss_stdout.log の「[local] 部長の頭のモデル: …」) が NAME を含まなければ、その試合を
                              止めて (採点しない) 終わる。試合ごとに確かめる。環境変数 AI_BOSS_EXPECT_MODEL でも
  --t3-env KEY=VAL            全試合の端末3 に環境変数を渡す (何度でも書ける)
  --ab KEY=VAL                A/B: 試合ごとに A (既定) と B (KEY=VAL で上書き) を交互に (何度でも書ける = B の上書きが増える)。
                              性格ごとに A → B → A …、並びの 2 つ目の性格は B から。--repeat を偶数にすると性格ごとに同じ数
  端末3 の環境変数は端末3 を起動する時にしか渡せないので、--t3-env / --ab の時は、操作画面が試合ごとに端末3 を起動する
  (ターミナル3 で手で起動した端末3 は止めておく)。記録: meta.json の terminal3.env_overrides / ab、まとめ (summary.md) の A/B の表
  例) python3 run_series.py standard stubborn --repeat 2 --ab VOICE_LULL_PLAYFUL=0 --expect-boss-model qwen2.5-7b-instruct
      → standard A / stubborn B / standard B / stubborn A
"""
import argparse
import json
import os
import re
import statistics
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter
from pathlib import Path

BASE = "http://127.0.0.1:8765"
# ★ 2026-10-10 端末3 に渡す環境変数の決まり (web_panel.py の T3_ENV_* と同じ。操作画面でももう一度確かめる)
T3_ENV_KEY = re.compile(r"^[A-Z][A-Z0-9_]{0,63}$")
T3_ENV_VAL = re.compile(r"^[A-Za-z0-9_.,:/+\-]{0,128}$")
T3_ENV_PREFIXES = ("VOICE_", "LIVE_", "MJLAB_", "TOUR_", "DSLC8_", "REC_")
T3_ENV_DENY = ("VOICE_AUDIO_BACKEND", "VOICE_MIC_DEVICE", "VOICE_SPEAKER_DEVICE", "VOICE_PIPEWIRE_")
# 部長の頭のモデルの行 (新しい local_realtime.py → 古い版の自動の選択 → 古い版の指定 → OpenAI Realtime)。compare_runs.py と同じ
BOSS_MODEL_PATS = (r"\[local\] 部長の頭のモデル: (\S+)", r"モデルを自動で選びました: (\S+)",
                   r"モデル=(\S+) \(ローカル\)", r"\] 店長=.*?モデル=(\S+)  声=")


def get(path):
    return json.loads(urllib.request.urlopen(BASE + path, timeout=10).read())


def post(path, body):
    req = urllib.request.Request(BASE + path, data=json.dumps(body).encode(), method="POST",
                                 headers={"Content-Type": "application/json"})
    try:
        return json.loads(urllib.request.urlopen(req, timeout=10).read())
    except urllib.error.HTTPError as e:            # ★ 2026-10-10 断られた (409 等): 理由 (message) を返す
        try:
            return json.loads(e.read())
        except Exception:  # noqa: BLE001
            return {"ok": False, "message": f"HTTP {e.code}"}


def wait(cond, timeout, every=5):
    end = time.time() + timeout
    while time.time() < end:
        try:
            s = get("/api/status")
            if cond(s):
                return s
        except Exception:  # noqa: BLE001
            pass
        time.sleep(every)
    return None


def run_text(run, run_dir, name, timeout=10):
    """試合フォルダのファイルの中身 (無ければ "")。操作画面の /runs/ から読む。
    ★ 2026-10-10 run_series を Mac で動かすと run_dir は相手の PC の場所なので手元に無く、以前の「部長が本当にローカル版か」の
    確かめは何も読めないまま通っていた。同じ PC で動かしている時は、読めなければ手元のファイルも見る。"""
    try:
        return urllib.request.urlopen(f"{BASE}/runs/{urllib.parse.quote(run)}/{urllib.parse.quote(name)}",
                                      timeout=timeout).read().decode("utf-8", "replace")
    except Exception:  # noqa: BLE001
        pass
    try:
        return (Path(run_dir) / name).read_text(encoding="utf-8", errors="replace") if run_dir else ""
    except OSError:
        return ""


def parse_env(items, opt):
    """["KEY=VAL", …] → {KEY: VAL}。決まりに合わなければ ValueError (日本語の理由)。"""
    out = {}
    for it in items or []:
        k, sep, v = str(it).partition("=")
        if not sep:
            raise ValueError(f"{opt} は KEY=VAL の形で書いてください ({it!r})")
        if not T3_ENV_KEY.match(k) or not k.startswith(T3_ENV_PREFIXES) or k.startswith(T3_ENV_DENY):
            raise ValueError(f"{opt} {k!r}: 名前は {' '.join(T3_ENV_PREFIXES)} で始まる大文字・数字・_ (音声のつなぎの設定は不可)")
        if not T3_ENV_VAL.match(v):
            raise ValueError(f"{opt} {k}: 値 {v!r} に使えない文字があります (英数字と . , : / + - _ だけ、128 字まで)")
        out[k] = v
    return out


def plan(styles, repeat=1, ab=False):
    """[(性格, 腕)]。腕は ab の時 "A"/"B"、それ以外は None。性格ごとに A → B → A …、並びの 2 つ目 (偶数番目) の性格は B から
    (= 同じ回の中でも A と B が交互。性格と腕が重ならない。--repeat が偶数なら性格ごとに A と B が同じ数)。"""
    first, occ, out = {}, Counter(), []
    for st in styles:
        first.setdefault(st, len(first))
    for _ in range(max(1, int(repeat))):
        for st in styles:
            out.append((st, ("B" if (occ[st] + first[st]) % 2 else "A") if ab else None))
            occ[st] += 1
    return out


def boss_model_of(text):
    """boss_stdout.log から部長の頭のモデルの名前 (無ければ None)。"""
    for pat in BOSS_MODEL_PATS:
        ms = [m for m in re.findall(pat, text or "") if m != "auto"]
        if ms:
            return ms[-1]
    return None


def stop_match(reason, feats):
    """試合を止める (部長・端末3・タイマー)。★ 2026-10-10 新しい操作画面なら、その試合は採点 (OpenAI) もしない。
    古い操作画面は analyze を知らない (止めると採点する) ので、以前どおり部長だけ止める。"""
    try:
        if "matchstop_no_analysis" in feats:
            post("/api/matchstop", {"analyze": False, "reason": reason})
        else:
            post("/api/stop", {})
    except Exception:  # noqa: BLE001
        pass


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("styles", nargs="+")
    ap.add_argument("--minutes", type=float, default=5)
    ap.add_argument("--repeat", type=int, default=1, help="性格の並びを N 回くり返す")
    ap.add_argument("--expect-boss-model", default=os.environ.get("AI_BOSS_EXPECT_MODEL", ""), metavar="NAME",
                    help="部長の頭のモデルの名前がこれを含まなければ、その試合を止めて終わる (環境変数 AI_BOSS_EXPECT_MODEL でも)")
    ap.add_argument("--t3-env", action="append", default=[], metavar="KEY=VAL", help="全試合の端末3 に渡す環境変数 (何度でも)")
    ap.add_argument("--ab", action="append", default=[], metavar="KEY=VAL",
                    help="A/B: 試合ごとに既定 (A) と、この上書き (B) を交互に (何度でも書ける)")
    ap.add_argument("--allow-openai-boss", action="store_true",
                    help="部長が OpenAI Realtime でも回す (既定は止める。部長 1 試合ごとに API 代がかかる)")
    ap.add_argument("--ignore-cost-alerts", action="store_true", help="予想外の料金でも止めない")
    a = ap.parse_args()
    if a.repeat < 1:
        sys.exit("[series] --repeat は 1 以上にしてください")
    try:
        common, over = parse_env(a.t3_env, "--t3-env"), parse_env(a.ab, "--ab")
    except ValueError as e:
        sys.exit(f"[series] {e}")
    if set(common) & set(over):
        sys.exit(f"[series] {', '.join(sorted(set(common) & set(over)))} を --t3-env と --ab の両方に書かないでください")
    expect = (a.expect_boss_model or "").strip()
    matches = plan(a.styles, a.repeat, bool(over))
    series = f"ab_{time.strftime('%Y%m%d_%H%M%S')}" if over else None
    b_label = " ".join(f"{k}={v}" for k, v in over.items())
    print(f"[series] 予定 {len(matches)} 試合: " + " / ".join(f"{st}{' ' + arm if arm else ''}" for st, arm in matches)
          + (f"  (A = 既定、B = {b_label}。組 {series})" if over else "")
          + (f"  端末3 の環境変数: {' '.join(f'{k}={v}' for k, v in common.items())}" if common else "")
          + (f"  部長のモデル: 「{expect}」を含むこと" if expect else ""), flush=True)
    if over:
        cnt = Counter(matches)
        uneven = sorted({st for st, _ in matches if cnt[(st, "A")] != cnt[(st, "B")]})
        if uneven:
            print(f"[series] ⚠ 性格ごとの A と B の数がそろいません ({', '.join(uneven)})。--repeat を偶数にするとそろいます", flush=True)
    status = get("/api/status")
    # ★ 2026-10-09: 自作PC で部長がローカル版のつもりが OpenAI Realtime のまま 14 試合回り、残高が早く尽きた
    eng = status.get("boss_engine", "openai")
    print(f"[series] AI 部長: {'ローカル版 (API 代なし)' if eng == 'local' else 'OpenAI Realtime (API 代がかかる)'}", flush=True)
    if eng != "local" and not a.allow_openai_boss:
        sys.exit("[series] 部長がローカル版ではありません。ターミナル4 をローカル版で起動し直すか、--allow-openai-boss を付けてください")
    feats = set(status.get("features") or [])
    if (common or over) and "t3_env" not in feats:
        sys.exit("[series] 操作画面 (web_panel.py) が古く、端末3 に環境変数を渡せません (黙って捨てられます)。"
                 "新しい web_panel.py でターミナル4 を起動し直してください")
    views = get("/api/styles").get("video_views") or []
    res = []
    for i, (st, arm) in enumerate(matches, 1):
        wait(lambda s: not s["run_dir"] and not s["analyzing"] and not s["running"], 900)
        env = dict(common, **(over if arm == "B" else {}))
        if common or over:
            # ★ 2026-10-10 環境変数は端末3 を起動する時にしか渡せない。操作画面が試合ごとに起動するので、止まっているのを確かめる
            if wait(lambda s: str(s.get("t3") or "").startswith("未起動"), 60, 2) is None:
                print("[series] 端末3 が動いたままです (ターミナル3 で手で起動した端末3 には環境変数を渡せません)。"
                      "端末3 を止めてから、もう一度回してください", flush=True)
                break
        boss = {"style": st, "video_views": [v["key"] if isinstance(v, dict) else v for v in views]}
        if env:
            boss["t3_env"] = env
        if over:
            boss["ab"] = {"series": series, "arm": arm, "override": over}
        r = post("/api/timer", {"action": "start", "duration": a.minutes * 60, "boss": boss})
        print(f"[series] {i}/{len(matches)} {st}{' [' + arm + ']' if arm else ''}: {r.get('message')}", flush=True)
        if r.get("ok") is False:
            print("[series] 操作画面に断られたので、ここで止めます", flush=True)
            break
        s = wait(lambda s: s["run_dir"], 120, 2)
        run = s["run_dir"].rstrip("/").split("/")[-1] if s else "?"
        model = None
        # ★ 始まった試合の部長の記録で、本当にローカル版で動いているか (設定ではなく実際の動き) と、部長の頭のモデルを確かめる
        #   (★ 2026-10-10 今日は試合によって google/gemma-2-9b と qwen2.5-7b-instruct-1m が入れ替わり、点数が比べられなかった)
        if s:
            t, end = "", time.time() + (150 if expect else 60)   # 読み込まれていないモデルは読み込みを待つ (1〜2 分)
            while time.time() < end:
                t = run_text(run, s["run_dir"], "boss_stdout.log")
                if "Realtime に接続しました" in t or "ローカル版 (LM Studio" in t or "[local] 部長の頭のモデル:" in t:
                    break
                time.sleep(2)
            if "Realtime に接続しました" in t and not a.allow_openai_boss:
                stop_match("部長が OpenAI Realtime", feats)
                sys.exit(f"[series] {run}: 部長が OpenAI Realtime で動いていたので止めました (API 代がかかるため)")
            model = boss_model_of(t)
            print(f"[series] {run}: 部長の頭のモデル {model or '(記録に見つかりません)'}", flush=True)
            if expect and (not model or expect.lower() not in model.lower()):
                stop_match(f"部長のモデルが {model or '不明'} (期待 {expect})", feats)
                sys.exit(f"[series] {run}: 部長の頭のモデルが「{model or '記録に見つからない'}」で「{expect}」ではないので、"
                         "試合を止めました (この試合は採点しません)")
        wait(lambda s: not s["run_dir"], a.minutes * 60 + 240)
        wait(lambda s: not s["analyzing"], 900)
        rep = ""
        try:
            rep = get(f"/api/run/{run}").get("report_md") or ""
        except Exception:  # noqa: BLE001
            pass
        m = re.search(r"\*\*([\d.]+) 点\*\*", rep)
        qs = dict(re.findall(r"^\| (Q\d+) \| (\d) \|", rep, re.M))
        score = m.group(1) if m else "?"
        applied = None
        if env or over:                  # ★ 2026-10-10 端末3 に環境変数を渡せたか (操作画面がこの試合のために端末3 を起動したか)
            try:
                t3m = json.loads(run_text(run, s["run_dir"] if s else None, "meta.json") or "{}").get("terminal3") or {}
                applied = (t3m.get("launch") or {}).get("by_panel_for_this_run")
            except (ValueError, AttributeError):
                applied = None
            if applied is False:
                print(f"[series] ⚠ {run}: 端末3 に環境変数を渡せていません (端末3 がすでに動いていた)。A/B の比べには使えません",
                      flush=True)
        res.append((st, arm, run, score, qs, model, applied))
        print(f"[series] {st}{' [' + arm + ']' if arm else ''}: {run} → {score} 点  "
              + " ".join(f"{k}={v}" for k, v in qs.items()), flush=True)
        # ★ 試合ごとの OpenAI の料金 (api_cost.py が分析の後に cost.json を作る)。予想外ならそこで止めて知らせる
        c = None
        for _ in range(30):
            raw = run_text(run, s["run_dir"], "cost.json") if s else ""
            if raw:
                try:
                    c = json.loads(raw)
                except ValueError:
                    c = None
                break
            time.sleep(2)
        try:
            bal = get("/api/cost")
        except Exception:  # noqa: BLE001
            bal = {}
        if c:
            print(f"[series] {run}: 料金 ${c['total_usd']:.2f} (端末3 ${c['parts']['terminal3']:.2f} / 採点 "
                  f"${c['parts']['scorer']:.2f} / 部長 ${c['parts']['boss']:.2f})"
                  + (f"  残高 (見積もり) ${bal['balance_est']:.2f}" if bal.get("balance_est") is not None else ""), flush=True)
        alerts = (c or {}).get("alerts") or []
        if bal.get("balance_est") is not None and bal["balance_est"] < bal.get("alert_balance_usd", 3):
            alerts.append(f"残高 (見積もり) が ${bal['balance_est']:.2f} です")
        if alerts and not a.ignore_cost_alerts:
            for x in alerts:
                print(f"[series] ⚠ 料金: {x}", flush=True)
            print("[series] 予想外の料金なので、ここで止めます (--ignore-cost-alerts で続けられます)", flush=True)
            break
        # ★ 2026-10-09: 残高が尽きた後も、採点できない試合を回し続けた。残高切れ・採点の失敗が出たらそこで止める
        why = run_text(run, s["run_dir"], "analysis.log") if s else ""
        if score == "?" and ("残高" in why or "insufficient_quota" in why or "採点失敗" in why or not rep):
            print(f"[series] {run}: 採点できませんでした ({'残高切れ' if '残高' in why else '理由は analysis.log'})。ここで止めます",
                  flush=True)
            break
    print("\n[series] 一覧")
    for st, arm, run, score, qs, model, applied in res:
        print(f"  {st:12s} {arm or '':1s} {score:>5s}  {run}  {model or ''}{'  ⚠端末3 に未適用' if applied is False else ''}")
    if over:                             # ★ 2026-10-10 A/B の腕ごとの平均 (詳しくは runs/summary.md の A/B の表)
        for arm in ("A", "B"):
            sc = [float(x[3]) for x in res if x[1] == arm and x[3] != "?" and x[6] is not False]
            print(f"  {arm} ({'既定' if arm == 'A' else b_label}): {len(sc)} 試合"
                  + (f" 平均 {statistics.mean(sc):.1f} 点" if sc else ""))


if __name__ == "__main__":
    main()
