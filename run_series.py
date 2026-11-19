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
  (ターミナル3 で手で起動した端末3 は止めておく)。記録: meta.json の terminal3.env_overrides / ab、まとめ (summary.md) の A/B の表。
  渡せる名前と値は web_panel.py の T3_ENV_ALLOW (ふるまいだけを変える端末3 の設定) だけ
  例) python3 run_series.py standard stubborn --repeat 2 --ab VOICE_LULL_PLAYFUL=0 --expect-boss-model qwen2.5-7b-instruct
      → standard A / stubborn B / standard B / stubborn A
★ 2026-10-10 (レビュー) 試合はどう終わっても止める: 途中で終わる (Ctrl-C・確かめで止める・予定の時間を過ぎても終わらない) 時は
  「試合を止める」を送り、止まったかを確かめる (だめなら 1 回やり直し、それでもだめなら大きく知らせる)。部長の失敗
  (最初の一言の前に終わった・頭の失敗が続いた) で操作画面が止めた試合は採点されないので、そこでシリーズを終える。
  採点の終わりは、試合ごとの状態 (/api/run/<試合> の state) で待つ。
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
HERE = Path(__file__).resolve().parent
# 部長の頭のモデルの行 (新しい local_realtime.py → 古い版の自動の選択 → 古い版の指定 → OpenAI Realtime)。compare_runs.py と同じ
CANON_MODEL_PAT = r"\[local\] 部長の頭のモデル: (\S+)"
BOSS_MODEL_PATS = (CANON_MODEL_PAT, r"モデルを自動で選びました: (\S+)",
                   r"モデル=(\S+) \(ローカル\)", r"\] 店長=.*?モデル=(\S+)  声=")
# ★ 2026-10-10 部長が起動してから頭のモデルの行が出るまでの待ちの上限 (local_realtime.py の読み込みの待ち
#   AI_BOSS_LLM_WARMUP_S + AI_BOSS_LLM_WARMUP_EXTRA_S と、その前後の分)。以前は試合の記録ができた時から 150 秒で、
#   端末3 の起動 + 読み込みの待ち (最大 120 秒) を越えることがあった
MODEL_WAIT_S = (float(os.environ.get("AI_BOSS_LLM_WARMUP_S", "120"))
                + float(os.environ.get("AI_BOSS_LLM_WARMUP_EXTRA_S", "60")) + 60.0)
BOSS_START_WAIT_S = float(os.environ.get("AI_BOSS_FIRST_LINE_S", "90")) + 60.0   # 端末3 の準備 → 部長の起動までの待ち
END_MARGIN_S = 240.0         # 試合の長さ + これだけ待っても終わらなければ、止めて終える
FINAL_STATES = ("done", "failed", "skipped")


def get(path, timeout=10):
    return json.loads(urllib.request.urlopen(BASE + path, timeout=timeout).read())


def post(path, body, timeout=10):
    req = urllib.request.Request(BASE + path, data=json.dumps(body).encode(), method="POST",
                                 headers={"Content-Type": "application/json"})
    try:
        return json.loads(urllib.request.urlopen(req, timeout=timeout).read())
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


def _panel_rules():
    """★ 2026-10-10 端末3 に渡す環境変数の決まりは web_panel.py の clean_t3_env (同じ所の web_panel.py を読む。決まりを 2 か所に
    書かない)。"""
    if str(HERE) not in sys.path:
        sys.path.insert(0, str(HERE))
    try:
        import web_panel  # noqa: PLC0415
    except Exception as e:  # noqa: BLE001
        raise ValueError(f"端末3 の環境変数の決まり (web_panel.py) を読めません: {e}") from None
    return web_panel


def parse_env(items, opt):
    """["KEY=VAL", …] → {KEY: VAL}。決まり (web_panel.py の T3_ENV_ALLOW) に合わなければ ValueError (日本語の理由)。"""
    out = {}
    for it in items or []:
        k, sep, v = str(it).partition("=")
        if not sep:
            raise ValueError(f"{opt} は KEY=VAL の形で書いてください ({it!r})")
        out[k] = v
    if not out:
        return {}
    try:
        return _panel_rules().clean_t3_env(out)
    except ValueError as e:
        raise ValueError(f"{opt}: {e}") from None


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


def canonical_model_of(text):
    """★ 2026-10-10 「[local] 部長の頭のモデル: …」の行のモデルだけ (--expect-boss-model 用。設定の名前の行は使わない)。"""
    ms = [m for m in re.findall(CANON_MODEL_PAT, text or "") if m != "auto"]
    return ms[-1] if ms else None


def _is_run(s, run):
    """操作画面の status の記録中の試合が run か。"""
    rd = str((s or {}).get("run_dir") or "").rstrip("/")
    return bool(run) and bool(rd) and rd.split("/")[-1] == run


def stop_match(reason, feats, run=None):
    """試合を止める (部長・端末3・タイマー)。★ 2026-10-10 新しい操作画面なら、その試合は採点 (OpenAI) もしない。
    古い操作画面は analyze を知らない (止めると採点する) ので、以前どおり部長だけ止める。
    ★ 2026-10-10 (レビュー) 止まったか (部長が動いていない・その試合の記録が閉じた) を確かめる。断られた・届かない・止まらない時は
    1 回だけやり直し、それでもだめなら大きく知らせて False (以前は失敗しても黙って「止めました」と言った)。"""
    new = "matchstop_no_analysis" in feats
    path, body = ("/api/matchstop", {"analyze": False, "reason": reason}) if new else ("/api/stop", {})
    why = ""
    for attempt in (1, 2):
        try:
            r = post(path, body, timeout=60)        # 記録を締める (録画を閉じる) まで返事が来ないので長めに待つ
            ok, why = r.get("ok") is not False, str(r.get("message") or "")
        except Exception as e:  # noqa: BLE001
            ok, why = False, str(e)
        s = wait(lambda s: not s.get("running") and (not new or not _is_run(s, run)), 30 if ok else 10, 1)
        if s is not None:
            if not ok:
                print(f"[series] (止める頼みの返事は失敗 ({why[:80]}) でしたが、試合は止まっています)", flush=True)
            if not new:
                print("[series] ⚠ 古い操作画面なので、部長だけ止めました。端末3 が動いていれば操作画面で止めてください", flush=True)
            return True
        if attempt == 1:
            print(f"[series] ⚠ 試合を止められたか確かめられません ({why[:100] or '止まらない'})。もう一度止めます", flush=True)
    print("[series] ⚠⚠⚠ 試合を止められませんでした。操作画面 (http://localhost:8765/) で「試合を止める」を押してください。"
          "端末3 が OpenAI に接続したまま動いているかもしれません (料金がかかります) ⚠⚠⚠", flush=True)
    return False


class SeriesStop(Exception):
    """★ 2026-10-10 この試合を止めて (reason があれば操作画面に「試合を止める」を送る。採点しない)、シリーズを終える。"""

    def __init__(self, msg, reason=None, code=1):
        super().__init__(msg)
        self.msg, self.reason, self.code = msg, reason, code


def run_state(run):
    """★ 2026-10-10 操作画面の試合ごとの状態 ({"state": …, "why": …})。取れなければ {}。"""
    try:
        return get(f"/api/run/{urllib.parse.quote(run)}").get("state") or {}
    except Exception:  # noqa: BLE001
        return {}


def wait_state(run, timeout, every=3):
    """★ 2026-10-10 試合の状態が終わり (done / failed / skipped) になるまで待つ。最後に見た状態を返す。"""
    end, last = time.time() + timeout, {}
    while True:
        last = run_state(run) or last
        if last.get("state") in FINAL_STATES or time.time() >= end:
            return last
        time.sleep(every)


def ended_note(run, feats):
    """操作画面が自分で締めた試合の、終わり方の説明 (部長の失敗など)。"""
    st = wait_state(run, 60, 2) if "run_state" in feats else {}
    why = st.get("why") or ""
    return st, (f"{why}" if why else "試合が途中で終わりました (理由は操作画面・panel_events.jsonl を見てください)")


def play_match(st, arm, a, feats, expect, live):
    """1 試合: 始まりを待ち、部長の動かし方・頭のモデルを確かめ、終わり・採点まで待つ。live["on"] は止める必要がある間 True。
    確かめで止める時は SeriesStop。戻り値 {run, run_dir, model, state}。"""
    s = wait(lambda s: s["run_dir"], 120, 2)
    if not s:
        raise SeriesStop("[series] ⚠ 試合の記録が始まりません (操作画面を見てください)。ここで止めます", "試合の記録が始まらない")
    run_dir = s["run_dir"]
    run = run_dir.rstrip("/").split("/")[-1]
    live["run"] = run
    # ★ 2026-10-10 (レビュー) 部長が起動するまで待ってから、頭のモデルの行を待つ (以前は記録ができた時から数え、端末3 の起動と
    #   頭のモデルの読み込みで 150 秒を越えると、まだ読み込み中の試合を「モデルが記録に見つからない」で止めた)
    s2 = wait(lambda s: s.get("running") or not _is_run(s, run), BOSS_START_WAIT_S, 2)
    if s2 is None:
        raise SeriesStop(f"[series] ⚠ {run}: 部長が {BOSS_START_WAIT_S:.0f} 秒たっても始まりません。ここで止めます",
                         "部長が始まらない")
    if not _is_run(s2, run):
        live["on"] = False
        _, why = ended_note(run, feats)
        raise SeriesStop(f"[series] ⚠ {run}: 部長が始まる前に試合が終わりました: {why}。ここで止めます (採点しません)")
    # ★ 始まった試合の部長の記録で、本当にローカル版で動いているか (設定ではなく実際の動き) と、部長の頭のモデルを確かめる
    #   (★ 2026-10-10 今日は試合によって google/gemma-2-9b と qwen2.5-7b-instruct-1m が入れ替わり、点数が比べられなかった)
    t, end, gone = "", time.time() + (MODEL_WAIT_S if expect else 60), False
    while True:                                          # 締め切りの後にも 1 回読む
        t = run_text(run, run_dir, "boss_stdout.log")
        if "Realtime に接続しました" in t or re.search(CANON_MODEL_PAT, t) or (not expect and "ローカル版 (LM Studio" in t):
            break
        if time.time() >= end:
            break
        try:
            cur = get("/api/status")
        except Exception:  # noqa: BLE001
            cur = None
        if cur is not None and not _is_run(cur, run):
            gone = True                                  # 頭のモデルの行の前に試合が終わった (部長の失敗など)
            break
        time.sleep(2)
    if gone:
        live["on"] = False
        _, why = ended_note(run, feats)
        raise SeriesStop(f"[series] ⚠ {run}: 部長の頭のモデルが決まる前に試合が終わりました: {why}。ここで止めます (採点しません)")
    realtime = "Realtime に接続しました" in t
    if realtime and not a.allow_openai_boss:
        raise SeriesStop(f"[series] {run}: 部長が OpenAI Realtime で動いていたので止めました (API 代がかかるため)",
                         "部長が OpenAI Realtime")
    # ★ 2026-10-10 --expect-boss-model は「[local] 部長の頭のモデル:」の行だけで確かめる (設定の名前の行では確かめない)
    model = (boss_model_of(t) if realtime else canonical_model_of(t)) if expect else boss_model_of(t)
    print(f"[series] {run}: 部長の頭のモデル {model or '(記録に見つかりません)'}", flush=True)
    if expect and (not model or expect.lower() not in model.lower()):
        raise SeriesStop(f"[series] {run}: 部長の頭のモデルが「{model or '記録に見つからない'}」で「{expect}」ではないので、"
                         "試合を止めました (この試合は採点しません)", f"部長のモデルが {model or '不明'} (期待 {expect})")
    if wait(lambda s: not _is_run(s, run), a.minutes * 60 + END_MARGIN_S) is None:
        raise SeriesStop(f"[series] ⚠ {run}: 予定の時間 ({a.minutes:g} 分) を過ぎても試合が終わりません。止めて、ここで終わります",
                         "予定の時間を過ぎても終わらない")
    live["on"] = False                                   # 操作画面が試合を締めた (ここからは止めなくてよい)
    if "run_state" in feats:
        state = wait_state(run, 960)                     # ★ 2026-10-10 採点の終わり (done / failed / skipped) まで
    else:
        wait(lambda s: not s["analyzing"], 900)          # 古い操作画面
        state = {}
    return {"run": run, "run_dir": run_dir, "model": model, "state": state}


def read_launch(run, run_dir, timeout=30):
    """★ 2026-10-10 meta.json の terminal3 (launch は試合を締めた時に書かれる。書かれるまで待つ)。"""
    end = time.time() + timeout
    while True:
        try:
            t3m = json.loads(run_text(run, run_dir, "meta.json") or "{}").get("terminal3") or {}
        except (ValueError, AttributeError):
            t3m = {}
        if "launch" in t3m or time.time() >= end:
            return t3m
        time.sleep(2)


def print_summary(res, over, b_label):
    print("\n[series] 一覧")
    for st, arm, run, score, qs, model, applied in res:
        print(f"  {st:12s} {arm or '':1s} {score:>5s}  {run}  {model or ''}{'  ⚠端末3 に未適用' if applied is False else ''}")
    if over:                             # ★ 2026-10-10 A/B の腕ごとの平均 (詳しくは runs/summary.md の A/B の表)
        for arm in ("A", "B"):
            sc = [float(x[3]) for x in res if x[1] == arm and x[3] != "?" and x[6] is not False]
            print(f"  {arm} ({'既定' if arm == 'A' else b_label}): {len(sc)} 試合"
                  + (f" 平均 {statistics.mean(sc):.1f} 点" if sc else ""))


def stop_after_skipped(state, feats):
    """採点しなかった試合 (skipped) の後にシリーズを止めるか。★ 2026-10-13 練習モードの画面 (features に practice) では
    毎試合が「練習 (採点しない)」なので止めない (部長の失敗は止める)。"""
    if state.get("state") != "skipped":
        return False
    if state.get("boss_failed"):
        return True
    return "practice" not in set(feats or [])


def stop_when_unscored(score, rep, why, state, feats):
    """採点が無い試合でシリーズを止めるか (残高切れ・採点の失敗)。練習モードは採点しないのが普通なので、failed の時だけ止める。"""
    if state.get("state") == "failed":
        return True
    if "practice" in set(feats or []):
        return False
    return score == "?" and ("残高" in why or "insufficient_quota" in why or "採点失敗" in why or not rep)


def wait_cost_json(feats):
    """試合ごとの料金 (cost.json) を待つか。練習モードは料金の集計を作らないので待たない。"""
    return "practice" not in set(feats or [])


def main():
    global BASE
    ap = argparse.ArgumentParser()
    ap.add_argument("--panel", default=os.environ.get("AI_BOSS_PANEL") or BASE,
                    help="操作画面の URL (既定 http://127.0.0.1:8765。練習モードの画面は 8766)")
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
    BASE = a.panel.rstrip("/")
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
    res, early = [], False               # ★ 2026-10-10 early: 途中で止めた (終了コード 1)
    for i, (st, arm) in enumerate(matches, 1):
        wait(lambda s: not s["run_dir"] and not s["analyzing"] and not s["running"], 900)
        env = dict(common, **(over if arm == "B" else {}))
        if common or over:
            # ★ 2026-10-10 環境変数は端末3 を起動する時にしか渡せない。操作画面が試合ごとに起動するので、止まっているのを確かめる
            if wait(lambda s: str(s.get("t3") or "").startswith("未起動"), 60, 2) is None:
                print("[series] 端末3 が動いたままです (ターミナル3 で手で起動した端末3 には環境変数を渡せません)。"
                      "端末3 を止めてから、もう一度回してください", flush=True)
                early = True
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
            early = True
            break
        # ★ 2026-10-10 (レビュー) ここから試合が終わるまでは、どう抜けても (確かめで止める・Ctrl-C・思わぬ失敗) 試合を止める
        live = {"on": True, "run": None}
        try:
            info = play_match(st, arm, a, feats, expect, live)
        except SeriesStop as e:
            if live["on"] and e.reason:
                stop_match(e.reason, feats, live["run"])
                live["on"] = False
            print(e.msg, flush=True)
            if res:
                print_summary(res, over, b_label)
            sys.exit(e.code)
        finally:
            if live["on"]:
                print("[series] ⚠ 試合の途中で run_series が終わるので、試合を止めます", flush=True)
                stop_match("run_series が試合の途中で終わった", feats, live["run"])
        run, run_dir, model, state = info["run"], info["run_dir"], info["model"], info["state"]
        rep = ""
        try:
            rep = get(f"/api/run/{run}").get("report_md") or ""
        except Exception:  # noqa: BLE001
            pass
        m = re.search(r"\*\*([\d.]+) 点\*\*", rep)
        qs = dict(re.findall(r"^\| (Q\d+) \| (\d) \|", rep, re.M))
        score = m.group(1) if m else "?"
        skipped = state.get("state") == "skipped"
        applied = None
        if env or over:                  # ★ 2026-10-10 端末3 に環境変数を渡せたか (操作画面がこの試合のために端末3 を起動したか)
            applied = (read_launch(run, run_dir).get("launch") or {}).get("by_panel_for_this_run")
            if applied is False:
                print(f"[series] ⚠ {run}: 端末3 に環境変数を渡せていません (端末3 がすでに動いていた)。A/B の比べには使えません",
                      flush=True)
        if not skipped:
            res.append((st, arm, run, score, qs, model, applied))
            print(f"[series] {st}{' [' + arm + ']' if arm else ''}: {run} → {score} 点  "
                  + " ".join(f"{k}={v}" for k, v in qs.items()), flush=True)
        else:
            print(f"[series] ⚠ {st}{' [' + arm + ']' if arm else ''}: {run} → 採点しませんでした ({state.get('why') or '理由不明'})",
                  flush=True)
        # ★ 試合ごとの OpenAI の料金 (api_cost.py が分析の後に cost.json を作る。★ 2026-10-10 採点しない試合も作る)。
        #   予想外ならそこで止めて知らせる
        c = None
        for _ in range(30 if wait_cost_json(feats) else 0):
            raw = run_text(run, run_dir, "cost.json")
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
            early = True
            break
        if stop_after_skipped(state, feats):   # ★ 2026-10-10 操作画面が採点しなかった試合 (部長の失敗・止めた): ここで終える
            print(f"[series] {run}: {'部長の失敗' if state.get('boss_failed') else '採点しない試合'}なので、ここで止めます",
                  flush=True)
            early = True
            break
        # ★ 2026-10-09: 残高が尽きた後も、採点できない試合を回し続けた。残高切れ・採点の失敗が出たらそこで止める
        why = run_text(run, run_dir, "analysis.log")
        if stop_when_unscored(score, rep, why, state, feats):
            print(f"[series] {run}: 採点できませんでした ({'残高切れ' if '残高' in why else '理由は analysis.log'})。ここで止めます",
                  flush=True)
            early = True
            break
    print_summary(res, over, b_label)
    if early:
        sys.exit(1)


if __name__ == "__main__":
    main()
