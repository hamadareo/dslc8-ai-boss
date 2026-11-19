"""試合ごとの OpenAI の料金 (見積もり) と残高の見張り。

★ 2026-10-09 利用者「APIの残高を試合ごとに確認するようにしてください。もし予想外の残高減りだったら、こちらに知らせる
  ようにしてください。管理画面などでも確認できるようにしてください。」
  (この日、部長がローカル版のつもりが OpenAI Realtime のまま 14 試合回り、残高が予想より早く尽きた)

どこから数えるか (どれも OpenAI が返した実際の使用量。価格は PRICES の想定値):
  端末3 (店長)  : terminal3_experiment/*/usage.json の api (Realtime の response.done の usage・文字起こし・読み上げ)
  採点          : evaluation.json の usage (Responses API)
  AI 部長       : boss_realtime_events.jsonl の response.done の usage (OpenAI Realtime の時だけ。ローカル版は 0)

残高:
  ・普通の API キー (project key) では、残高も料金も OpenAI から読めない (403。admin key 専用)。
    → 管理画面で「今の残高」を入れてもらい、そこから試合ごとの見積もりを引いて「残高 (見積もり)」を出す。
  ・admin key (sk-admin-…) を ~/.config/ai_boss/openai_admin_key に置けば、OpenAI の料金の記録 (Costs API、日ごと) を
    読み、見積もりと比べる (実際の方が大きく多ければ知らせる)。
予想外 (知らせる): 1 試合が AI_BOSS_COST_ALERT_USD (既定 0.8 ドル) を超えた / 部長が OpenAI だった /
  実際の料金が見積もりより大きく多い / 残高 (見積もり) が AI_BOSS_BALANCE_ALERT_USD (既定 3 ドル) を下回った。

  python3 api_cost.py runs/<試合>     → その試合の cost.json を作って表示
  python3 api_cost.py --status        → 管理画面と同じまとめを表示
"""
import json
import os
import sys
import time
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
RUNS = HERE / "runs"
STATE = HERE / "logs" / "api_balance.json"         # {"balance_usd": 12.3, "set_wall": ..., "set_time": "..."}
LEDGER = RUNS / "api_costs.jsonl"                  # 試合ごとの cost.json を 1 行ずつ
ADMIN_KEY_FILE = Path.home() / ".config" / "ai_boss" / "openai_admin_key"

# USD / 100 万トークン (想定値。変わったらここを直す。記録には使用量も残るので後から計算し直せる)
PRICES = {
    "realtime": {"text_in": 4.0, "text_in_cached": 0.4, "audio_in": 32.0, "audio_in_cached": 0.4,
                 "image_in": 5.0, "image_in_cached": 0.5, "text_out": 16.0, "audio_out": 64.0},
    # 採点 (gpt-5.5)。公開価格を確かめていないので高めに見ておく (見積もりが少なく出ないように)
    "scorer": {"in": 5.0, "in_cached": 0.5, "out": 30.0},
}
ALERT_RUN_USD = float(os.environ.get("AI_BOSS_COST_ALERT_USD", "0.8"))
ALERT_BALANCE_USD = float(os.environ.get("AI_BOSS_BALANCE_ALERT_USD", "3"))


def _add(acc, u):
    if isinstance(u, dict):
        for k, v in u.items():
            if isinstance(v, bool):
                continue
            if isinstance(v, (int, float)):
                acc[k] = acc.get(k, 0) + v
            elif isinstance(v, dict):
                _add(acc.setdefault(k, {}), v)
    return acc


def realtime_usd(u):
    if not u:
        return 0.0
    p = PRICES["realtime"]
    ind = u.get("input_token_details") or {}
    c = ind.get("cached_tokens_details") or {}
    o = u.get("output_token_details") or {}
    t_in, a_in, i_in = ind.get("text_tokens", 0), ind.get("audio_tokens", 0), ind.get("image_tokens", 0)
    c_t, c_a, c_i = c.get("text_tokens", 0), c.get("audio_tokens", 0), c.get("image_tokens", 0)
    if not (t_in or a_in or i_in):
        t_in, c_t = u.get("input_tokens", 0), ind.get("cached_tokens", 0)
    t_out, a_out = o.get("text_tokens", 0), o.get("audio_tokens", 0)
    if not (t_out or a_out):
        t_out = u.get("output_tokens", 0)
    return ((max(0, t_in - c_t) * p["text_in"] + c_t * p["text_in_cached"]
             + max(0, a_in - c_a) * p["audio_in"] + c_a * p["audio_in_cached"]
             + max(0, i_in - c_i) * p["image_in"] + c_i * p["image_in_cached"]
             + t_out * p["text_out"] + a_out * p["audio_out"]) / 1e6)


def _read_json(p):
    try:
        return json.loads(Path(p).read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return None


def run_cost(run):
    """1 試合の料金 (見積もり)。cost.json に書いて返す。"""
    run = Path(run)
    meta = _read_json(run / "meta.json") or {}
    out = {"run": run.name, "started": meta.get("started"), "wall": meta.get("started_wall"), "parts": {}, "notes": []}
    # 端末3
    t3 = 0.0
    for u in sorted((run / "terminal3_experiment").glob("*/usage.json")):
        d = _read_json(u) or {}
        api = d.get("api") or {}
        if api.get("measured"):
            t3 += float(api.get("total_usd") or 0)
        else:
            # 実測の使用量を書かない古い端末3: 1 往復あたりの実測の平均で見ておく (下の FALLBACK)
            t3 += FALLBACK_T3_PER_TURN * float(d.get("turns") or 0)
            out["notes"].append("端末3 は実測の使用量が無いので、1 往復あたりの平均で見積もった")
    out["parts"]["terminal3"] = round(t3, 4)
    # 採点
    ev = _read_json(run / "evaluation.json") or {}
    su = ev.get("usage") or {}
    p = PRICES["scorer"]
    cached = (su.get("input_tokens_details") or {}).get("cached_tokens", 0)
    sc = ((max(0, su.get("input_tokens", 0) - cached) * p["in"] + cached * p["in_cached"]
           + su.get("output_tokens", 0) * p["out"]) / 1e6)
    out["parts"]["scorer"] = round(sc, 4)
    # AI 部長
    boss_openai = "gpt-realtime" in str(meta.get("boss_model", "")) and "local" not in str(meta.get("boss_model", ""))
    bl = run / "boss_stdout.log"
    if bl.exists():
        t = bl.read_text(encoding="utf-8", errors="replace")
        boss_openai = "Realtime に接続しました" in t
    elif not (run / "boss_realtime_events.jsonl").exists():
        # ★ 2026-10-10 部長が起動しなかった試合 (端末3 が先に終わった・部長の準備ができていない等で止めた。採点もしない) は、
        #   部長の料金も「部長が OpenAI だった」の知らせも無し (以前は設定の名前だけで知らせになった)
        boss_openai = False
    bu = {}
    if boss_openai and (run / "boss_realtime_events.jsonl").exists():
        for line in (run / "boss_realtime_events.jsonl").open(encoding="utf-8"):
            if '"response.done"' not in line:
                continue
            try:
                e = json.loads(line)["event"]
            except Exception:  # noqa: BLE001
                continue
            _add(bu, (e.get("response") or {}).get("usage") or {})
    out["parts"]["boss"] = round(realtime_usd(bu), 4)
    out["boss_engine"] = "openai" if boss_openai else "local"
    out["total_usd"] = round(sum(out["parts"].values()), 4)
    alerts = []
    if boss_openai:
        alerts.append(f"部長が OpenAI Realtime で動いていました (この試合 ${out['parts']['boss']:.2f})")
    if out["total_usd"] > ALERT_RUN_USD:
        alerts.append(f"1 試合の料金が ${out['total_usd']:.2f} で、目安 ${ALERT_RUN_USD:.2f} を超えました")
    out["alerts"] = alerts
    (run / "cost.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    # 記録 (同じ試合は上書き: 読み直して置き換える)
    rows = [r for r in ledger() if r.get("run") != run.name] + [out]
    rows.sort(key=lambda r: r.get("wall") or 0)
    LEDGER.parent.mkdir(exist_ok=True)
    LEDGER.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8")
    return out


# 実測の使用量を書かない端末3 (2026-10-09 より前の版) の 1 往復あたりの見積もり (USD)。実測が溜まったら直す
FALLBACK_T3_PER_TURN = 0.02


def ledger():
    if not LEDGER.exists():
        return []
    rows = []
    for line in LEDGER.read_text(encoding="utf-8").splitlines():
        try:
            rows.append(json.loads(line))
        except ValueError:
            pass
    return rows


def set_balance(usd):
    STATE.parent.mkdir(exist_ok=True)
    st = {"balance_usd": float(usd), "set_wall": time.time(), "set_time": time.strftime("%Y-%m-%d %H:%M:%S")}
    STATE.write_text(json.dumps(st, ensure_ascii=False), encoding="utf-8")
    return st


def _admin_key():
    k = os.environ.get("OPENAI_ADMIN_KEY") or ""
    if not k and ADMIN_KEY_FILE.exists():
        k = ADMIN_KEY_FILE.read_text(encoding="utf-8").strip()
    return k if k.startswith("sk-admin") else ""


_actual_cache = {"t": 0, "v": None}


def actual_costs_since(wall):
    """OpenAI の料金の記録 (Costs API、日ごと) から、wall の日の 0 時以降の合計 USD。admin key が無ければ None。"""
    k = _admin_key()
    if not k:
        return None
    if time.time() - _actual_cache["t"] < 300 and _actual_cache["v"] is not None:
        return _actual_cache["v"]
    start = int(time.mktime(time.localtime(wall)[:3] + (0, 0, 0, 0, 0, -1)))
    total, page = 0.0, None
    try:
        for _ in range(10):
            url = f"https://api.openai.com/v1/organization/costs?start_time={start}&bucket_width=1d&limit=31"
            if page:
                url += f"&page={page}"
            r = json.load(urllib.request.urlopen(urllib.request.Request(
                url, headers={"Authorization": f"Bearer {k}"}), timeout=20))
            for b in r.get("data", []):
                for res in b.get("results", []):
                    total += float((res.get("amount") or {}).get("value") or 0)
            page = r.get("next_page")
            if not r.get("has_more") or not page:
                break
    except Exception as e:  # noqa: BLE001
        return {"error": str(e)}
    _actual_cache.update(t=time.time(), v=round(total, 4))
    return _actual_cache["v"]


def status():
    """管理画面のまとめ: 入れてもらった残高・その後の試合ごとの料金・残高 (見積もり)・知らせること。"""
    st = _read_json(STATE) or {}
    rows = ledger()
    since = st.get("set_wall") or 0
    after = [r for r in rows if (r.get("wall") or 0) >= since] if st else rows[-20:]
    spent = round(sum(r.get("total_usd", 0) for r in after), 4)
    out = {"balance_set": st.get("balance_usd"), "balance_set_time": st.get("set_time"),
           "spent_since_set": spent, "runs_since_set": len(after),
           "balance_est": round(st["balance_usd"] - spent, 2) if st else None,
           "recent": rows[-10:], "alerts": [], "admin_key": bool(_admin_key()),
           "alert_run_usd": ALERT_RUN_USD, "alert_balance_usd": ALERT_BALANCE_USD}
    # 知らせるのは、残高を記録した後の試合 (記録が無ければ直近 3 試合) の分だけ
    for r in (after if st else rows[-3:]):
        for a in r.get("alerts") or []:
            out["alerts"].append(f"{r['run']}: {a}")
    if out["balance_est"] is not None and out["balance_est"] < ALERT_BALANCE_USD:
        out["alerts"].append(f"残高 (見積もり) が ${out['balance_est']:.2f} です。少なくなっています")
    if st and out["admin_key"]:
        act = actual_costs_since(since)
        out["actual_since_day"] = act
        if isinstance(act, (int, float)):
            est_day = sum(r.get("total_usd", 0) for r in rows
                          if (r.get("wall") or 0) >= time.mktime(time.localtime(since)[:3] + (0, 0, 0, 0, 0, -1)))
            out["estimated_since_day"] = round(est_day, 4)
            if act > est_day * 1.5 + 0.5:
                out["alerts"].append(f"OpenAI の実際の料金 (その日から ${act:.2f}) が、見積もり (${est_day:.2f}) より大きく多いです")
    return out


def main():
    if len(sys.argv) > 1 and sys.argv[1] == "--status":
        print(json.dumps(status(), ensure_ascii=False, indent=1))
        return 0
    if len(sys.argv) > 2 and sys.argv[1] == "--set-balance":
        print(set_balance(sys.argv[2]))
        return 0
    for a in sys.argv[1:]:
        c = run_cost(a)
        print(f"[料金] {c['run']}: 合計 ${c['total_usd']:.3f} (端末3 ${c['parts']['terminal3']:.3f} / 採点 "
              f"${c['parts']['scorer']:.3f} / 部長 ${c['parts']['boss']:.3f}、部長={c['boss_engine']})"
              + "".join(f"\n[料金] ⚠ {x}" for x in c["alerts"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
