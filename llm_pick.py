#!/usr/bin/env python3
"""AI 部長 (ローカル版) の頭 (LLM) のモデルを選ぶ決まり (標準ライブラリだけ)。
local_realtime.py (試合ごと)・local/start_local.sh・local/start_mac_brain.sh (起動の時に読み込む物) が同じ決まりで選ぶ。

★ 2026-10-10 試合ごとにモデルが変わっていた: 以前の自動の選び方は「読み込み済みの物を先に」だったので、道具 (関数) を
  使えない google/gemma-2-9b を 3 試合 (31〜59 点。すぐ折れる・道具の名前を読み上げる)、qwen2.5-7b-instruct-1m を 2 試合
  (58〜70 点) 選んだ。今の決まり:
  ① AI_BOSS_LLM_MODEL (指定があればそれ。一覧の名前の一部でもよい = 1 つだけ合えばその名前。
     ★ 2026-10-10 試合では、一覧に無ければ始めない = find())
  ② 道具 (tool_use) を使える LLM だけから選ぶ (使えるモデルが 1 つでもあれば、使えないモデルは選ばない)
  ③ 優先の順 (AI_BOSS_LLM_PREFER = 名前の一部をカンマ区切り。既定は qwen3.5 → qwen2.5-7b-instruct の順)
  ④ 同じ順位の中でだけ、読み込み済み → 大きい物 → 名前の順。読み込み済みかどうかで順位は変えない
     (= 入っているモデルが同じなら、毎回同じモデル)。GPU の空き (--free-mb) が分かる時は、載る物だけ。

  python3 llm_pick.py [--want NAME] [--free-mb N] < (LM Studio の /api/v0/models の JSON か `lms ls --json`)
      → 選んだモデルの名前を 1 行 (無ければ空行)。理由は標準エラーへ
  python3 llm_pick.py --loaded < (/api/v0/models の JSON)      → 読み込み済みの LLM の名前を 1 行ずつ
"""
import json
import os
import sys

# GPUサーバー (RTX PRO 6000) にある qwen3.5-35b-a3b を先に (10/08 の基準 約 72 点はこのモデル)。Mac・自作PC には無いので qwen2.5-7b
DEFAULT_PREFER = ["qwen3.5", "qwen2.5-7b-instruct", "qwen2.5", "qwen3", "qwen"]
KV_MARGIN_BYTES = 1.5e9          # GPU の空きから引く文脈 (KV) の分の余裕 (以前の start_local.sh と同じ)


def prefer_list(env=None):
    v = (os.environ if env is None else env).get("AI_BOSS_LLM_PREFER", "")
    out = [p.strip() for p in v.split(",") if p.strip()]
    return out or list(DEFAULT_PREFER)


def norm(row):
    """LM Studio の REST (/api/v0/models の 1 行)・`lms ls --json` の 1 行・/v1/models の 1 行を同じ形に。LLM でなければ None。"""
    if not isinstance(row, dict):
        return None
    mid = row.get("id") or row.get("modelKey")
    typ = str(row.get("type") or "llm").lower()
    if not mid or typ not in ("llm", "vlm") or "embed" in str(mid).lower():
        return None
    caps = row.get("capabilities") or []
    size = row.get("sizeBytes")
    return {"id": str(mid), "tool": "tool_use" in caps or row.get("trainedForToolUse") is True,
            "loaded": row.get("state") == "loaded", "state": row.get("state"),
            "size": float(size) if isinstance(size, (int, float)) else None}


def _pref_index(mid, prefer):
    low = mid.lower()
    return next((i for i, p in enumerate(prefer) if p.lower() in low), len(prefer))


def rank(rows, prefer=None, free_bytes=None):
    """良い順の候補 [norm の行] と、道具を使えるモデルだけから選んだか (bool)。"""
    prefer = prefer_list() if prefer is None else prefer
    c = [n for n in map(norm, rows or []) if n]
    tool = [n for n in c if n["tool"]]
    pool = tool or c
    if free_bytes is not None and pool:
        fit = [n for n in pool if n["size"] is not None and n["size"] <= free_bytes]
        pool = fit or sorted(pool, key=lambda n: n["size"] if n["size"] is not None else float("inf"))[:1]
    pool = sorted(pool, key=lambda n: (_pref_index(n["id"], prefer), not n["loaded"], -(n["size"] or 0), n["id"]))
    return pool, bool(tool)


def find(rows, want):
    """★ 2026-10-10 指定の名前 (AI_BOSS_LLM_MODEL) に合う一覧の行 (norm の形) と理由。完全に同じ名前 → 名前の一部が 1 つだけ
    合う、の順。無い・いくつも合う時は (None, 理由)。local_realtime.py と web_panel.py は、無ければ試合を始めない
    (以前は一覧に無い名前のまま頼み、LM Studio が断るたびに繋ぎの一言を言う 5 分の試合になり、それを採点していた)。"""
    c = [n for n in map(norm, rows or []) if n]
    exact = [n for n in c if n["id"] == want]
    if exact:
        return exact[0], "指定どおり"
    part = [n for n in c if want and want.lower() in n["id"].lower()]
    if len(part) == 1:
        return part[0], f"指定「{want}」に合うモデル"
    if part:
        return None, f"指定「{want}」に合うモデルが {len(part)} 個あります ({', '.join(n['id'] for n in part)})"
    return None, f"指定「{want}」は一覧にありません (一覧: {', '.join(n['id'] for n in c) or 'LLM なし'})"


def loaded_alternative(rows, exclude=None, prefer=None):
    """★ 2026-10-10 読み込めなかったモデルの代わり (読み込み済みの物から、この決まりで選ぶ)。道具を使えるモデルが一覧に
    1 つでもあれば、代わりも道具を使える物だけ (以前は読み込み済みの物だけで選び直したので、道具を使えるモデルが読み込み前だと
    道具を使えない google/gemma-2-9b に替わった)。(行 または None, 理由)。"""
    c = [n for n in map(norm, rows or []) if n]
    tool_exists = any(n["tool"] for n in c)
    cand = [r for r, n in ((r, norm(r)) for r in rows or []) if n and n["loaded"] and n["id"] != exclude
            and (n["tool"] or not tool_exists)]
    if not cand:
        return None, ("道具を使えるモデルで読み込み済みの物がありません" if tool_exists else "読み込み済みの LLM がありません")
    return pick(cand, None, prefer)


def server_models(llm_url, timeout=5.0):
    """★ 2026-10-10 部長の頭のサーバーのモデルの一覧: (rows, "v0") = LM Studio の /api/v0/models (全部のモデルと読み込みの
    状態) / (rows, "v1") = /v1/models (llama-server 等)。どちらにも届かなければ例外 (urllib の URLError など)。"""
    import urllib.request  # noqa: PLC0415
    base = llm_url.rstrip("/")
    root = base[:-3] if base.endswith("/v1") else base
    try:
        rows = json.loads(urllib.request.urlopen(root + "/api/v0/models", timeout=timeout).read()).get("data", [])
        if rows:
            return rows, "v0"
    except Exception:  # noqa: BLE001  # LM Studio 以外 (/api/v0 が無い)。/v1/models で確かめる
        pass
    rows = json.loads(urllib.request.urlopen(base + "/models", timeout=timeout).read()).get("data", [])
    return rows, "v1"


def pick(rows, want=None, prefer=None, free_bytes=None):
    """(選んだ行 または None, 理由の短い日本語)。want = AI_BOSS_LLM_MODEL ("auto" か空なら自動)。
    指定が一覧に無い時は、その名前のままの行を返す (起動の時に読み込む start_local.sh 等の決まり。試合を始める
    local_realtime.py は find() で確かめて、無ければ始めない)。"""
    prefer = prefer_list() if prefer is None else prefer
    if want and want != "auto":
        hit, why = find(rows, want)
        if hit is not None:
            return hit, why
        return {"id": want, "tool": None, "loaded": None, "state": None, "size": None}, \
            f"⚠ {why} (そのままの名前で頼みます)"
    pool, tool_ok = rank(rows, prefer, free_bytes)
    if not pool:
        return None, "LLM がありません"
    best = pool[0]
    i = _pref_index(best["id"], prefer)
    bits = [best["state"]] if best["state"] else []
    bits.append("道具を使える" if best["tool"] else "⚠ 道具を使えるモデルが無いので、道具を使えないモデル")
    bits.append(f"優先 {i + 1} 番「{prefer[i]}」" if i < len(prefer) else "優先の一覧に無い物")
    return best, "・".join(bits)


def main(argv=None):
    import argparse  # noqa: PLC0415
    ap = argparse.ArgumentParser(description="AI 部長の頭のモデルを選ぶ (標準入力に LM Studio の一覧の JSON)")
    ap.add_argument("--want", default=os.environ.get("AI_BOSS_LLM_MODEL", "auto"))
    ap.add_argument("--free-mb", type=float, default=None, help="GPU の空き (MB)。これに載るモデルだけから選ぶ")
    ap.add_argument("--loaded", action="store_true", help="読み込み済みの LLM の名前を 1 行ずつ出す")
    ap.add_argument("--strict", action="store_true",
                    help="★ 2026-10-10 指定のモデル (--want) が一覧に無い・いくつも合う時は空行 (終了コード 1。そのままの名前を出さない)")
    a = ap.parse_args(argv)
    try:
        d = json.loads(sys.stdin.read() or "[]")
    except ValueError:
        d = []
    rows = d.get("data", []) if isinstance(d, dict) else d
    if a.loaded:
        for n in map(norm, rows or []):
            if n and n["loaded"]:
                print(n["id"])
        return 0
    free = None if a.free_mb is None else max(0.0, a.free_mb * 1024 * 1024 - KV_MARGIN_BYTES)
    if a.strict and a.want and a.want != "auto":
        best, why = find(rows, a.want)
        print(best["id"] if best else "")
        print(f"[llm_pick] {best['id'] if best else '(なし)'}: {why}", file=sys.stderr)
        return 0 if best else 1
    best, why = pick(rows, a.want, None, free)
    print(best["id"] if best else "")
    print(f"[llm_pick] {best['id'] if best else '(なし)'}: {why}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
