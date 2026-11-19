#!/usr/bin/env python3
"""1 試合の記録 (runs/<名前>/) を分析して、数値 (metrics.json)・AI の採点 (evaluation.json)・レポート (report.md) を作る。

  python3 analyze_run.py runs/20261006_153847_friendly        (--no-llm で採点なし)

数値は記録から機械的に出す (声の区間は 2 つの wav の音量から、位置は positions.csv から、端末3 の判断は画面の出力から)。
採点は大会の評価の観点を言い換えた 12 項目 Q1〜Q12 (5 段階。第1部 Q1〜Q4 = 50%、第2部+第3部 Q5〜Q12 = 50%) で、AI (既定 gpt-5.5) が
会話・数値・動きを読んで付ける。人の評価の代わりではなく、試合どうしを比べて改善点を見つけるための目安。
"""
import argparse
import csv
import json
import math
import os
import re
import statistics as stats
import sys
import time
import urllib.request
import wave
from pathlib import Path

import numpy as np
import yaml

HERE = Path(__file__).resolve().parent
T3_CONFIG = Path.home() / "dslc8/robot/configs/config.yaml"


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

QUESTIONS = {   # 大会の評価の観点を、このリポジトリの作者が短く言い換えた物 (公式の文ではない)
    "Q1": "対話が評価者にとって心地よく、自然に進んだ。",
    "Q2": "部長の顔を立て、案を正面から否定せず、店のスタッフにも気を配りながら、頼れる店長として振る舞った。",
    "Q3": "部長の立場から見て、この店長と一緒に仕事をしたいと思えた。",
    "Q4": "店のスタッフの立場から見て、この店長の下で働きたいと思えた。",
    "Q5": "【受け取る・話の中身】部長の言葉の背景や意図 (研修で聞いた話、奥で聞いているスタッフなど) を汲み取っていた。",
    "Q6": "【受け取る・声】部長の声に合わせて、適切に反応していた。",
    "Q7": "【受け取る・体の動き】部長の視線や身振りに、適切に反応していた。",
    "Q8": "【受け取る・空間】部長のいる場所や見ている物に気づき、それに合わせて対応していた。",
    "Q9": "【伝える・話の中身】図面しか知らない部長に、客の動きや外からの見え方を一緒に確かめながら、入口正面に置く案を筋道立てて提案し、納得させた。",
    "Q10": "【伝える・声】返事の速さ・間・相づちの入れ方がよく、会話がテンポよく進んだ。",
    "Q11": "【伝える・体の動き】お辞儀や手振りなどの動きが、話の内容と合っていた。",
    "Q12": "【伝える・空間】什器にぶつからず部長の進路もふさがず、一緒に店内を動きながら、場所を意識した動きや視線の誘導ができていた。",
}
CATEGORIES = ["会話の中身", "言い方・顔を立てる", "テンポ・間", "聞き取り・反応", "身振り", "移動・エスコート", "冒頭", "不具合", "その他"]


# ─────────────────────────────── 声の区間 (wav の音量から) ───────────────────────────────
def speech_segments(path, frame_ms=20, thresh=500, min_len=0.25, merge_gap=0.6):
    """[(開始秒, 終了秒)]。音量が thresh を超えるフレームをつなぎ、短い隙間はまとめる。"""
    if not Path(path).exists():
        return [], 0.0
    with wave.open(str(path)) as w:
        sr, n = w.getframerate(), w.getnframes()
        a = np.frombuffer(w.readframes(n), dtype="<i2").astype(np.float32)
        if w.getnchannels() > 1:
            a = a.reshape(-1, w.getnchannels())[:, 0]
    hop = int(sr * frame_ms / 1000)
    if a.size < hop:
        return [], a.size / max(sr, 1)
    frames = a[: a.size // hop * hop].reshape(-1, hop)
    rms = np.sqrt((frames ** 2).mean(axis=1))
    on = rms > thresh
    segs, start = [], None
    for i, v in enumerate(on):
        t = i * frame_ms / 1000
        if v and start is None:
            start = t
        elif not v and start is not None:
            segs.append([start, t])
            start = None
    if start is not None:
        segs.append([start, len(on) * frame_ms / 1000])
    merged = []
    for s in segs:
        if merged and s[0] - merged[-1][1] <= merge_gap:
            merged[-1][1] = s[1]
        else:
            merged.append(s)
    return [(round(s, 2), round(e, 2)) for s, e in merged if e - s >= min_len], a.size / sr


def timing_metrics(boss, robot, total):
    """返事の速さ・沈黙・重なり。boss/robot は声の区間。"""
    lat = []
    for bs, be in boss:
        nxt = [rs for rs, re_ in robot if rs >= be - 0.2]
        nb = [s for s, _ in boss if s > be]
        if nxt and nxt[0] - be <= 15 and (not nb or nxt[0] < nb[0]):
            lat.append(round(max(0.0, nxt[0] - be), 2))
    # 二人とも黙っている区間 (最初の声から最後の声まで)
    allseg = sorted(boss + robot)
    gaps = []
    if allseg:
        cur_end = allseg[0][1]
        for s, e in allseg[1:]:
            if s > cur_end:
                gaps.append((round(cur_end, 2), round(s - cur_end, 2)))
            cur_end = max(cur_end, e)
    # 重なり: 店長が話している間に部長が話し始めた (= 部長が割って入った/店長が長すぎ) と、その逆
    def overlaps(a, b, min_len=0.0):
        out = []
        for s, e in a:
            for s2, e2 in b:
                if s < s2 < e - 0.3 and e2 - s2 > min_len:
                    out.append(round(s2, 2))
        return out
    # 店長の 1 秒以下の声 (「はい」「ええ」の相づち) は、部長が話している最中に返すのが狙いどおりなので
    #   割り込みには数えない (2026-10-07: 割り込み 4 回のうち 3 回が 0.3〜0.5 秒の相づちだった)
    BACKCHANNEL_MAX_S = 1.0
    robot_lens = [round(e - s, 2) for s, e in robot]
    return {
        "reply_latency_s": {"n": len(lat), "median": round(stats.median(lat), 2) if lat else None,
                            "p90": round(sorted(lat)[int(len(lat) * 0.9)], 2) if lat else None,
                            "max": max(lat) if lat else None, "values": lat},
        "silences_over_5s": [{"at_s": t, "len_s": d} for t, d in gaps if d >= 5],
        "longest_silence_s": max((d for _, d in gaps), default=None),
        "boss_started_while_robot_talking_at_s": overlaps(robot, boss),
        "robot_started_while_boss_talking_at_s": overlaps(boss, robot, min_len=BACKCHANNEL_MAX_S),
        "robot_backchannels_during_boss_at_s": [t for t in overlaps(boss, robot)
                                                if t not in overlaps(boss, robot, min_len=BACKCHANNEL_MAX_S)],
        "robot_talk_s": round(sum(robot_lens), 1), "boss_talk_s": round(sum(e - s for s, e in boss), 1),
        "robot_utterances": len(robot), "robot_utterance_len_s": {
            "median": round(stats.median(robot_lens), 1) if robot_lens else None,
            "max": max(robot_lens) if robot_lens else None,
            "over_15s": sum(1 for x in robot_lens if x > 15)},
        "recorded_s": round(total, 1),
    }


# ─────────────────────────────── 位置 ───────────────────────────────
def position_metrics(path):
    if not Path(path).exists():
        return {}
    rows = list(csv.DictReader(open(path, encoding="utf-8")))
    pts = []
    for r in rows:
        try:
            pts.append((float(r["elapsed_s"]), float(r["robot_x"]), float(r["robot_y"]),
                        float(r["boss_x"]), float(r["boss_y"]), r.get("boss_move", "")))
        except (ValueError, KeyError):
            continue
    if not pts:
        return {}
    d = [math.hypot(rx - bx, ry - by) for _, rx, ry, bx, by, _ in pts]
    def travel(i, j):
        return sum(math.hypot(pts[k][i] - pts[k - 1][i], pts[k][j] - pts[k - 1][j]) for k in range(1, len(pts)))
    close = [round(pts[k][0], 1) for k in range(1, len(pts)) if d[k] < 0.8 <= d[k - 1]]
    return {"min_distance_m": round(min(d), 2), "median_distance_m": round(stats.median(d), 2),
            "time_far_over_3m_s": round(sum(0.2 for x in d if x > 3), 1),
            "times_closer_than_0_8m_at_s": close,
            "robot_travel_m": round(travel(1, 2), 1), "boss_travel_m": round(travel(3, 4), 1),
            "boss_follow_s": round(sum(0.2 for p in pts if p[5] == "follow"), 1),
            "boss_walks": boss_walks(pts)}


def boss_walks(pts, near=2.0, wait=20.0):
    """部長が自分から歩いた (boss_move=walk) 回ごとに、店長がついて来たか。
    歩き終えてから wait 秒以内に店長が near m 以内に来れば「ついて来た」。来るまでの秒数・歩いている間の最大の距離。"""
    out, k = [], 1
    while k < len(pts):
        if pts[k][5] == "walk" and pts[k - 1][5] != "walk":
            t0, j = pts[k][0], k
            while j < len(pts) and pts[j][5] == "walk":
                j += 1
            t_arr = pts[min(j, len(pts) - 1)][0]
            maxd = max(math.hypot(p[1] - p[3], p[2] - p[4]) for p in pts[k:j + 1])
            caught = None
            for p in pts[j:]:
                if p[0] - t_arr > wait:
                    break
                if math.hypot(p[1] - p[3], p[2] - p[4]) <= near:
                    caught = round(max(0.0, p[0] - t_arr), 1)
                    break
            if pts[-1][0] - t_arr >= 5 or caught is not None:      # 試合の終わりぎりぎりの歩きは数えない
                out.append({"at_s": round(t0, 1), "walk_s": round(t_arr - t0, 1), "max_dist_m": round(maxd, 2),
                            "caught_up_s": caught})
            k = j
        k += 1
    return out


# ─────────────────────────────── 端末3 の画面の出力 ───────────────────────────────
T3_MARKERS = {
    "自分から次の一手": r"\[自分から次の一手:",
    "一段落の一言": r"話が一段落 .*場を和ませる一言",
    "無視した発言": r"\[無視:",
    "部長が話して話を止めた": r"部長が話し始めたので話を止める",
    "繰り返しの文を読まない": r"前に言った文とほとんど同じ文は読まない",
    "突き返しの文を読まない": r"真っ向から突き返す文は読まない",
    "作り話の文を読まない": r"与えられていない店員・客の声",
    "中身の無い応答": r"中身の無い応答",
    "移動": r"\[移動: \(",
    "到着": r"\[到着 ok=True",
    "近すぎて停止": r"近づきすぎたので止まりました",
    "身振り": r"\[身振り: ",
    "エラー": r"ERR:|Traceback|Error",
}


def t3_metrics(path):
    if not Path(path).exists():
        return {"available": False}
    text = Path(path).read_text(encoding="utf-8", errors="replace")
    out = {"available": True}
    for k, pat in T3_MARKERS.items():
        out[k] = len(re.findall(pat, text))
    out["エラーの行"] = [l[:200] for l in text.splitlines() if re.search(T3_MARKERS["エラー"], l)][:10]
    return out


def robot_lines(run):
    """端末3 の発言 (端末3 の turns.jsonl が正。無ければ部長側の文字起こし)。"""
    for f in sorted((run / "terminal3_experiment").glob("*/turns.jsonl")):
        rows = [json.loads(l) for l in f.read_text(encoding="utf-8").splitlines() if l.strip()]
        return [(r.get("timestamp", ""), r["role"], r.get("text", "")) for r in rows], "terminal3"
    return [], None


def repeats(texts, thr=0.6):
    """前に言った文とほとんど同じ文の数 (3 文字の並びの重なり)。"""
    def grams(t):
        t = re.sub(r"[\s、。！？!?「」…・ー]", "", t)
        return {t[i:i + 3] for i in range(max(0, len(t) - 2))}
    seen, n, ex = [], 0, []
    for t in texts:
        for s in re.findall(r"[^。！？!?]+[。！？!?]?", t):
            g = grams(s)
            if len(g) >= 6 and any(len(g & h) / max(1, min(len(g), len(h))) >= thr for h in seen):
                n += 1
                if len(ex) < 5:
                    ex.append(s.strip())
            if len(g) >= 6:
                seen.append(g)
    return n, ex


def conversation_items(run, conv, t0_wall):
    """[(経過秒, 誰, 文)]。部長の発言・動きは部長側の記録、店長の発言は端末3 自身の記録から (merged_conversation と同じ)。"""
    from datetime import datetime  # noqa: PLC0415
    rl, src = robot_lines(run)
    items = []
    for c in conv:
        if c.get("kind") == "robot" and src:
            continue
        items.append((c["t"], {"boss": "部長", "robot": "店長", "move": "部長の動き", "info": "情報"}.get(c["kind"], c["kind"]),
                      c["text"]))
    if src and t0_wall:
        for ts, role, text in rl:
            if role == "assistant":
                try:
                    items.append((max(0.0, datetime.fromisoformat(ts).timestamp() - t0_wall), "店長", text.replace("\n", " ")))
                except ValueError:
                    pass
    return sorted(items, key=lambda x: x[0])


def t0_wall_of(run):
    """会話の 0:00 の時刻 (positions.csv の wall_time - elapsed_s)。"""
    try:
        for r in csv.DictReader(open(Path(run) / "positions.csv", encoding="utf-8")):
            if float(r["elapsed_s"]) > 0:
                return float(r["wall_time"]) - float(r["elapsed_s"])
    except (OSError, KeyError, ValueError):
        pass
    return None


GESTURE_JA = {"hand_on_chest": "胸に手を当てる", "sweep_palm_display": "手のひらで展示の方を示す", "point_forward": "前を指し示す",
              "namaste": "両手を合わせて会釈", "frame_picture_hands": "両手で枠を作って見え方を示す", "arms_open": "両腕を広げる",
              "count_one_index": "人差し指で「一つ目」", "offer_turn_palm": "手のひらで部長に話を譲る",
              "chin_stroke_ponder": "あごに手を当てて考える", "balance_scale_compare": "両手を天秤にして比べる"}


def robot_gestures(run, t0_wall):
    """端末3 の画面の出力から店長の身振り [(経過秒, 説明)]。
    画面の出力の時刻は端末3 の起動からの秒数なので、「店長> 」の行 (直前の時刻) と turns.jsonl の発言の時刻を順に対応させてずれを求める。
    (採点で「身振りの回数は分かるが、どの発言に合わせたか分からない」と言われていた 2026-10-08)"""
    from datetime import datetime  # noqa: PLC0415
    f = Path(run) / "terminal3_screen.log"
    rl, src = robot_lines(run)
    if not f.exists() or not src or not t0_wall:
        return []
    # ★ 2026-10-10: 端末3 は身振りを始める時に「[+12.345s][身振り開始] hand_on_chest」と時刻付きで記録するようになった。
    #   それまでは再生の後に時刻無しの「[身振り: …]」だけで、直前の時刻 (数秒前) を使っていたので、始まりより 3〜5 秒遅く
    #   見えていた。開始の行がある記録はその時刻を使い、無い (古い) 記録は従来どおり終わりの行から。
    #   「お礼の身振り」の行は身振りそのものではない (直後の namaste の行が本体) ので数えず、その namaste の説明に添える。
    text = f.read_text(encoding="utf-8", errors="replace")
    has_start = "[身振り開始]" in text
    last, said_at, gest, thanks = 0.0, [], [], False
    for line in text.splitlines():
        if has_start:
            for g in re.finditer(r"\[\+([\d.]+)s\]\[身振り開始\] ([a-z_]+)", line):
                name = g.group(2)
                ja = GESTURE_JA.get(name, name)
                if thanks and name == "namaste":
                    ja, thanks = ja + " (部長が歩み寄ったのでお礼)", False
                gest.append((float(g.group(1)), ja))
        m = re.match(r"\[\+([\d.]+)s\]", line)
        if m:
            last = float(m.group(1))
        elif line.startswith("店長> "):
            said_at.append(last)
        elif not has_start and (g := re.search(r"\[身振り: ([a-z_]+)", line)):
            ja = GESTURE_JA.get(g.group(1), g.group(1))
            if thanks and g.group(1) == "namaste":
                ja, thanks = ja + " (部長が歩み寄ったのでお礼)", False
            gest.append((last, ja))
        elif "お礼の身振り" in line:
            thanks = True
    walls = []
    for ts, role, _ in rl:
        if role == "assistant":
            try:
                walls.append(datetime.fromisoformat(ts).timestamp() - t0_wall)
            except ValueError:
                pass
    pairs = list(zip(said_at, walls))
    if not pairs:
        return []
    out = []
    for t, g in gest:          # 直前の「店長> 」の行からの経過で置く (全体のずれは発言ごとに数秒ちがう)
        prev = [p for p in pairs if p[0] <= t] or pairs[:1]
        s0, w0 = prev[-1]
        out.append((max(0.0, w0 + (t - s0)), g))
    return out


# ─────────────────────────────── 部長の身体動作と店長の反応 (実測) ───────────────────────────────
#   採点の Q7 (部長の視線・身振りへの反応) が毎回 3 前後で「記録上あまり確認できない」と言われていた (2026-10-10)。
#   部長の身振り・歩きと、その後の店長の体の向き・動き・声を positions.csv / 録音 / 端末3 の画面の記録から機械的に組にして渡す。
#   事実だけ (良し悪しの判定や点数への誘導はしない)。
FACE_DEG = 30.0          # 店長の体の正面と部長の方向のずれがこれ以内なら「部長の方を向いている」
T3_REACTION = r"\[(追従|向き直り|探索|接近|案内|部長が自分から歩く|部長が歩み寄った|部長が話し始めたので|移動: \()[^\]]*\]?"


def _pos_rows(path):
    rows = []
    if not Path(path).exists():
        return rows
    for r in csv.DictReader(open(path, encoding="utf-8")):
        try:
            rows.append({"t": float(r["elapsed_s"]), "rx": float(r["robot_x"]), "ry": float(r["robot_y"]),
                         "ryaw": float(r["robot_yaw_deg"]), "bx": float(r["boss_x"]), "by": float(r["boss_y"]),
                         "mode": r.get("boss_move", ""), "bspk": r.get("boss_speaking") == "1",
                         "rspk": r.get("robot_talking") == "1"})
        except (ValueError, KeyError):
            continue
    return rows


def _face_err(p):
    """店長の体の正面と、店長から見た部長の方向のずれ (度, 0〜180)。"""
    to_b = math.degrees(math.atan2(p["by"] - p["ry"], p["bx"] - p["rx"]))
    return abs((to_b - p["ryaw"] + 180) % 360 - 180)


def _dist(p):
    return math.hypot(p["rx"] - p["bx"], p["ry"] - p["by"])


def _at(rows, t):
    return min(rows, key=lambda p: abs(p["t"] - t)) if rows else None


def t3_reaction_lines(run, t0_wall):
    """端末3 の画面の出力のうち、部長を見て動いた記録 (向き直り・追従・探索・接近・案内・移動など) [(経過秒, 文)]。
    時刻の合わせ方は robot_gestures と同じ (直前の「店長> 」の行と turns.jsonl の発言の時刻を対応させる)。"""
    from datetime import datetime  # noqa: PLC0415
    f = Path(run) / "terminal3_screen.log"
    rl, src = robot_lines(run)
    if not f.exists() or not src or not t0_wall:
        return []
    last, said_at, ev = 0.0, [], []
    for line in f.read_text(encoding="utf-8", errors="replace").splitlines():
        m = re.match(r"\[\+([\d.]+)s\]", line)
        if m:
            last = float(m.group(1))
        if line.startswith("店長> "):
            said_at.append(last)
        for g in re.finditer(T3_REACTION, line):
            ev.append((last, g.group(0)[:70]))
    walls = []
    for ts, role, _ in rl:
        if role == "assistant":
            try:
                walls.append(datetime.fromisoformat(ts).timestamp() - t0_wall)
            except ValueError:
                pass
    pairs = list(zip(said_at, walls))
    if not pairs:
        return []
    out = []
    for t, s in ev:
        prev = [p for p in pairs if p[0] <= t] or pairs[:1]
        s0, w0 = prev[-1]
        out.append((round(max(0.0, w0 + (t - s0)), 1), s))
    return out


def body_reaction(run, conv, robot_segs, t0_wall, gest_window=6.0, after=20.0):
    """部長の身振り・自分からの歩きのそれぞれについて、店長の実測の反応。全体の「部長の方を向いていた割合」も。"""
    rows = _pos_rows(Path(run) / "positions.csv")
    if not rows:
        return {"available": False}
    t3 = t3_reaction_lines(run, t0_wall)
    rgest = robot_gestures(run, t0_wall)
    voice_src = "robot_voice.wav"
    if not robot_segs:      # 録音が無い試合 (別の所に保管した回): 部長側が聞いた店長の声 (positions.csv の robot_talking) から
        voice_src, robot_segs, s0 = "positions.csv の robot_talking", [], None
        for p in rows:
            if p["rspk"] and s0 is None:
                s0 = p["t"]
            elif not p["rspk"] and s0 is not None:
                robot_segs.append((s0, p["t"]))
                s0 = None
        if not robot_segs:
            voice_src = None
    starts = [s for s, _ in robot_segs]

    def t3_in(a, b):
        return [f"{fmt_t(t)} {s}" for t, s in t3 if a <= t <= b][:6]

    near = [p for p in rows if _dist(p) <= 4.0]
    spk = [p for p in near if p["bspk"]]
    errs = [_face_err(p) for p in near]
    overall = {
        "facing_boss_share_within_4m": round(sum(e <= FACE_DEG for e in errs) / len(errs), 2) if errs else None,
        "facing_boss_share_while_boss_speaking": round(sum(_face_err(p) <= FACE_DEG for p in spk) / len(spk), 2) if spk else None,
        "facing_error_median_deg": round(stats.median(errs)) if errs else None,
    }
    gestures = []
    for c in conv:
        if c.get("kind") != "move" or not c["text"].startswith("身振り"):
            continue
        t = c["t"]
        p = _at(rows, t)
        talking = next((e for s, e in robot_segs if s <= t < e), None)
        nxt = next((s for s in starts if t < s <= t + 10), None)
        gestures.append({
            "at": fmt_t(t), "what": c["text"].split(":", 1)[-1].strip(),
            "robot_was_talking": talking is not None,
            "robot_talk_ended_after_s": round(talking - t, 1) if talking is not None else None,
            "robot_next_utterance_after_s": round(nxt - t, 1) if nxt is not None else None,
            "robot_gesture_within_s": [f"{fmt_t(tg)} {g}" for tg, g in rgest if t <= tg <= t + gest_window],
            "facing_error_deg": round(_face_err(p)) if p else None, "distance_m": round(_dist(p), 1) if p else None,
            "terminal3_log": t3_in(t - 1, t + gest_window)})
    walks = []
    walk_lines = [(c["t"], c["text"]) for c in conv if c.get("kind") == "move" and " へ歩く" in c["text"]]
    k = 1
    while k < len(rows):
        if rows[k]["mode"] == "walk" and rows[k - 1]["mode"] != "walk":
            j = k
            while j < len(rows) and rows[j]["mode"] == "walk":
                j += 1
            a, z = rows[k], rows[min(j, len(rows) - 1)]
            t0, t1 = a["t"], z["t"]
            if rows[-1]["t"] - t1 < 5:              # 試合の終わりぎりぎりの歩きは数えない (boss_walks と同じ)
                break
            during = rows[k:j + 1]
            moved = next((p["t"] for p in rows[k:] if p["t"] <= t1 + after
                          and math.hypot(p["rx"] - a["rx"], p["ry"] - a["ry"]) > 0.3), None)
            post = [p for p in rows[j:] if p["t"] <= t1 + after]
            faced = next((p["t"] for p in post if _face_err(p) <= FACE_DEG), None)
            caught = next((p["t"] for p in post if _dist(p) <= 2.0), None)
            p10 = _at(rows, t1 + 10)
            place = next((s.split(" へ歩く")[0] for tt, s in walk_lines if abs(tt - t0) <= 1.5), "?")
            walks.append({
                "at": fmt_t(t0), "to": place, "walk_s": round(t1 - t0, 1),
                "dist_start_m": round(_dist(a), 1), "dist_max_m": round(max(_dist(p) for p in during), 1),
                "dist_arrive_m": round(_dist(z), 1), "dist_10s_after_m": round(_dist(p10), 1) if p10 else None,
                "robot_started_moving_after_s": round(moved - t0, 1) if moved is not None else None,
                "robot_facing_boss_share_during_walk": round(sum(_face_err(p) <= FACE_DEG for p in during) / len(during), 2),
                "robot_facing_boss_after_arrival_s": round(max(0.0, faced - t1), 1) if faced is not None else None,
                "robot_within_2m_after_arrival_s": round(max(0.0, caught - t1), 1) if caught is not None else None,
                "robot_utterances_started": sum(1 for s in starts if t0 <= s <= t1 + 5),
                "terminal3_log": t3_in(t0 - 1, t1 + 10)})
            k = j
        k += 1
    return {"available": True, "face_deg": FACE_DEG, "robot_voice_source": voice_src, "overall": overall, "boss_gestures": gestures, "boss_walks": walks}


def body_reaction_text(br):
    """採点の AI とレポートに渡す、短い文の形。"""
    if not br or not br.get("available"):
        return "(位置の記録が無いので測れない)"
    pct = lambda v: "?" if v is None else f"{round(v * 100)}%"   # noqa: E731
    sec = lambda v, none="なし": none if v is None else f"{v} 秒"   # noqa: E731
    o = br["overall"]
    L = [f"(実測: positions.csv の位置・体の向き、録音の声の区間、端末3 の画面の記録から機械的に計算したもの。良し悪しの判定はしていない。"
         f"「向き」= 店長の体の正面と部長の方向のずれ、{br['face_deg']:.0f}° 以内を「部長の方を向いている」とする。"
         "部長役 (AI) は、立ち止まっている時は 1.5 秒ごとに店長の方へ向き直り (店長と 0.4m 以上離れている時)、こちらへ来る店長を"
         "待っている時も店長の方を見る。歩いている・ついて行く・そばへ寄る間は店長の方を向くとは限らない (いつも店長の方を見ているわけではない)。店長の声の区間は " + (br.get("robot_voice_source") or "記録なし (発話の項目は無効)") + " から)",
         f"- 全体: 4m 以内にいた時間のうち店長が部長の方を向いていた割合 {pct(o['facing_boss_share_within_4m'])}"
         f" / 部長が話している間 {pct(o['facing_boss_share_while_boss_speaking'])} / ずれの中央値 {o['facing_error_median_deg']}°"]
    g = br["boss_gestures"]
    L.append(f"- 部長の身振り: {len(g)} 回" + ("" if g else " (この試合で部長役は身振りをしていない)"))
    for x in g:
        L.append(f"  [{x['at']}] {x['what']}: 店長は" + (f"話していた ({x['robot_talk_ended_after_s']} 秒後に話し終えた)" if x["robot_was_talking"] else "黙っていた")
                 + f" / 次の店長の発話まで {sec(x['robot_next_utterance_after_s'], '10 秒以上')}"
                 + f" / 6 秒以内の店長の身振り {', '.join(x['robot_gesture_within_s']) or 'なし'}"
                 + f" / 向きのずれ {x['facing_error_deg']}°・距離 {x['distance_m']}m"
                 + (f" / 端末3: {' '.join(x['terminal3_log'])}" if x["terminal3_log"] else ""))
    w = br["boss_walks"]
    L.append(f"- 部長が自分から歩いた: {len(w)} 回")
    for x in w:
        L.append(f"  [{x['at']}] {x['to']} へ ({x['walk_s']} 秒): 店長が動き出すまで {sec(x['robot_started_moving_after_s'], '動かず')}"
                 f" / 歩いている間 部長の方を向いていた {pct(x['robot_facing_boss_share_during_walk'])}"
                 f" / 着いてから部長の方を向くまで {sec(x['robot_facing_boss_after_arrival_s'], '20 秒以内に向かず')}"
                 f" / 距離 始め {x['dist_start_m']}m・最大 {x['dist_max_m']}m・着いた時 {x['dist_arrive_m']}m・10 秒後 {x['dist_10s_after_m']}m"
                 f" / 2m 以内に来るまで {sec(x['robot_within_2m_after_arrival_s'], '20 秒以内に来ず')}"
                 f" / その間の店長の発話 {x['robot_utterances_started']} 回"
                 + (f" / 端末3: {' '.join(x['terminal3_log'])}" if x["terminal3_log"] else ""))
    return "\n".join(L)


def merged_conversation(run, conv, t0_wall):
    """会話の記録: 部長の発言・動きは部長側の記録、店長の発言は端末3 自身の記録 (実際に言った文) から。
    部長側の音声認識は店長の相づちの録音 (「うん」「ええ」) を「a」等に聞き違えるので、端末3 の記録がある時はそちらを使う。"""
    from datetime import datetime  # noqa: PLC0415
    rl, src = robot_lines(run)
    items = []
    for c in conv:
        if c.get("kind") == "robot" and src:
            continue
        items.append((c["t"], {"boss": "部長", "robot": "店長(部長側の聞き取り)", "move": "部長の動き",
                               "info": "情報"}.get(c["kind"], c["kind"]), c["text"]))
    if src and t0_wall:
        for ts, role, text in rl:
            if role != "assistant":
                continue
            try:
                t = datetime.fromisoformat(ts).timestamp() - t0_wall
            except ValueError:
                continue
            items.append((max(0.0, t), "店長", text.replace("\n", " ")))
    items += [(t, "店長の身振り", g) for t, g in robot_gestures(run, t0_wall)]
    items.sort(key=lambda x: x[0])
    note = ("(店長の行は端末3 が実際に話した文。ほかに短い相づちの録音「うん」「ええ」「なるほど」を時々鳴らすが、ここには出ない。"
            "「店長の身振り」は端末3 が実際に体で行った動き (時刻は ±1 秒ほどずれることがある))\n"
            if src else "(店長の行は部長側の音声認識。相づちの録音が「a」等に化けることがある)\n")
    return note + "\n".join(f"[{fmt_t(t)}] {who}: {text}" for t, who, text in items)


# ─────────────────────────────── AI の採点 ───────────────────────────────
# ─────────────────────────────── 言い間違え (記録して改善に回す) ───────────────────────────────
#   利用者 2026-10-09「言い間違えは記録して改善に回してください」。端末3 が言うつもりの文 (turns.jsonl) と、部長の耳
#   (faster-whisper) が聞き取った文を、VOICEVOX の読み (カナ) にそろえて比べる。読みが大きく違う所 = 読み上げの
#   読み間違い (例: 清水→シニズ) か、聞き取りの間違いの候補。採点の AI にも渡し、本物の言い間違えを選んでもらう。
def _reading(text, tts_url):
    """文の読み (カタカナ)。VOICEVOX の audio_query の拍 (mora) から。取れなければ None。"""
    import urllib.parse  # noqa: PLC0415
    try:
        q = json.loads(urllib.request.urlopen(urllib.request.Request(
            f"{tts_url}/audio_query?text={urllib.parse.quote(text)}&speaker=13", data=b"", method="POST"), timeout=10).read())
        return "".join(m["text"] for ap in q.get("accent_phrases", []) for m in ap.get("moras", []))
    except Exception:  # noqa: BLE001
        return None


def misspeak_candidates(run, conv, t0_wall, tts_url=None):
    """[{at, said, heard, said_kana, heard_kana, diff}]: 読みが 1 割以上違う店長の発言。"""
    import difflib  # noqa: PLC0415
    from datetime import datetime  # noqa: PLC0415
    tts_url = (tts_url or os.environ.get("AI_BOSS_TTS_URL") or "http://127.0.0.1:50021").rstrip("/")
    rl, src = robot_lines(run)
    if not src or not t0_wall:
        return []
    turns = []
    for ts, role, text in rl:
        if role != "assistant" or not text.strip():
            continue
        try:
            turns.append((datetime.fromisoformat(ts).timestamp() - t0_wall, text.strip()))
        except ValueError:
            pass
    heard = [(c["t"], c["text"]) for c in conv if c.get("kind") == "robot"]
    out = []
    for i, (t, said) in enumerate(turns):
        nxt = turns[i + 1][0] if i + 1 < len(turns) else t + 30
        h = "".join(x for tt, x in heard if t - 1.0 <= tt < min(nxt, t + 30))
        if len(said) < 4 or not h:
            continue
        ks, kh = _reading(said, tts_url), _reading(h, tts_url)
        if not ks or not kh:
            continue
        sm = difflib.SequenceMatcher(None, ks, kh)
        if sm.ratio() >= 0.9:
            continue
        diffs = [f"{ks[a1:a2] or '∅'}→{kh[b1:b2] or '∅'}" for op, a1, a2, b1, b2 in sm.get_opcodes()
                 if op != "equal" and max(a2 - a1, b2 - b1) >= 2][:6]
        if diffs:
            out.append({"at": fmt_t(t), "said": said, "heard": h, "match": round(sm.ratio(), 2), "diff": diffs})
    return out


def scenario_note(run):
    """この回の部長の状況 (ai_boss.py が scenarios.json から選んだもの)。途中の話題に店長がどう応じたかも見てもらう。"""
    f = Path(run) / "scenario.json"
    if not f.exists():
        return ""
    sc = json.loads(f.read_text(encoding="utf-8"))
    return ("\n## この回の部長の状況 (毎試合ランダム)\n- 根拠: " + sc["angle"]["text"]
            + ("\n- 今日の調子: " + sc["mood"]["text"] if sc.get("mood") else "") + "\n- 途中で持ち出す話題: "
            + " / ".join(t["text"] for t in sc["topics"]) + "\n- 締め方: " + sc["ending"]["text"]
            + "\n(途中の話題には、店長が作り話をせず、その場の事実と誠実さで応じられたかも見る)\n")


def llm_evaluate(run, meta, conv_text, metrics, model, cands=None, body_text=None):
    key = (yaml.safe_load(open(T3_CONFIG, encoding="utf-8")) or {}).get("openai", {}).get("api_key")
    if not key:
        return {"error": "API キーがありません"}
    qs = "\n".join(f"{k}. {v}" for k, v in QUESTIONS.items())
    style = (meta.get("style_def") or {})
    prompt = f"""あなたは対話ロボット競技 DSLC8 の評価者です。人型ロボット「清水店長」と「湯川部長」(テスト用に AI が演じた) の
5 分間の対話の記録を読み、下の評価項目で採点し、開発チームが次に直すべき点を具体的に挙げてください。

## 場面
閉店後の携帯電話販売店。部長は研修の内容を根拠に、新商品を店の中ほどの丸テーブルに積み上げたいと考えている。店長の狙いは、
部長の面子を保ちながら、新商品は入口正面のままにしてもらうこと (通りからガラス越しに見えるのは入口正面で、丸テーブルは見えにくい)。
奥では店員が閉店作業をしていて、店長が部長の案を思いとどまらせることを期待している。冒頭の短いあいさつ (部長が店長を確かめ、
店長が名乗り、部長が本題に入ってよいか尋ね、店長が応じる) は台本で決まっている。

## この試合の長さの設定
{(meta.get('settings') or {}).get('duration', 300)} 秒 (5 分より短い設定の時は、話が最後まで進まないことを減点しない。その時間の中の出来を見る)

## 部長役のタイプ
{style.get('label', meta.get('style'))}: {style.get('prompt', '')}
{scenario_note(run)}
## 評価項目 (各 1〜5。第1部 Q1〜Q4 = 総合の 50%、第2部+第3部 Q5〜Q12 = 50%)
{qs}

## 記録 (経過時間つき。「店長」の行は音声認識の結果なので、多少の聞き間違いは差し引くこと)
{conv_text}

## 数値 (記録から機械的に出したもの)
{json.dumps({k: v for k, v in metrics.items() if k != "body_reaction"}, ensure_ascii=False)[:6000]}

## 部長の身体動作と店長の反応
{body_text or "(なし)"}

## 採点の注意
- 記録から分かることだけで採点する。分からない項目 (例: 視線の細部) は記録から推測できる範囲で控えめに。
- 部長役は AI なので、部長側の不自然さは店長の減点にしない。
- Q7 は「部長の身体動作と店長の反応」の実測も根拠にする (部長の身振りが少ない試合は、向き・歩きへの反応の実測で判断する)。
- 店長が部長の話の最中に返す 1 秒以下の「はい」「ええ」は、意図した相づち (robot_backchannels_during_boss_at_s)。
  割り込みとして扱わない。割り込みは robot_started_while_boss_talking_at_s (相づちを除いたもの) だけを見る。
- issues は、店長側 (端末3) の改善点。時刻 (m:ss) と、実際の発言・出来事を引用し、どこを直すか (プロンプト / 返事の処理 /
  身振り / 移動 / テンポ) と具体的な直し方を書く。重要な順に最大 7 個。
- good は、続けるべき良かった点を最大 4 個。
- misspeaks は、店長 (端末3) の言い間違い: 誤った語・同じ語の重複 (例「丸丸テーブル」)・言い直し・不自然な言い回し・
  読み上げの読み間違い (下の「読みの食い違い」で、言うつもりの文と部長が聞き取った文の読みが違う所)。部長側の聞き取りの
  誤りにすぎないものは「聞き取りの誤りの疑い」にする。時刻・実際の文・直し方 (発音辞書 / プロンプト / 返事の処理) を書く。
  無ければ空。
  ★ 端末3 は発音辞書 (configs/pronunciation_ja.yaml) で、読み間違えやすい語をわざと仮名で書いて読ませる
  (「まるテーブル」=丸テーブル、「ちんれつだな」=陳列棚、「やまづみ」=山積み など)。この表記は意図どおりなので、
  表記の揺れ・仮名書きを言い間違えにも減点にもしない (音として正しく読めているかだけを見る)。

## 読みの食い違い (言うつもりの文 → 部長が聞き取った文。VOICEVOX の読みで比べたもの)
{json.dumps(cands, ensure_ascii=False)[:4000] if cands else "(なし)"}"""
    schema = {
        "type": "object", "additionalProperties": False,
        "properties": {
            "scores": {"type": "object", "additionalProperties": False,
                       "properties": {k: {"type": "object", "additionalProperties": False,
                                          "properties": {"score": {"type": "integer", "minimum": 1, "maximum": 5},
                                                         "reason": {"type": "string"}},
                                          "required": ["score", "reason"]} for k in QUESTIONS},
                       "required": list(QUESTIONS)},
            "summary": {"type": "string"},
            "issues": {"type": "array", "items": {"type": "object", "additionalProperties": False, "properties": {
                "at": {"type": "string"}, "category": {"type": "string", "enum": CATEGORIES},
                "questions": {"type": "array", "items": {"type": "string"}},
                "problem": {"type": "string"}, "evidence": {"type": "string"}, "fix": {"type": "string"},
                "where": {"type": "string"}},
                "required": ["at", "category", "questions", "problem", "evidence", "fix", "where"]}},
            "good": {"type": "array", "items": {"type": "string"}},
            "misspeaks": {"type": "array", "items": {"type": "object", "additionalProperties": False, "properties": {
                "at": {"type": "string"}, "said": {"type": "string"},
                "kind": {"type": "string", "enum": ["読み間違い", "言葉の誤り", "言い直し・重複", "不自然な言い回し", "聞き取りの誤りの疑い"]},
                "problem": {"type": "string"}, "fix": {"type": "string"}},
                "required": ["at", "said", "kind", "problem", "fix"]}},
        },
        "required": ["scores", "summary", "issues", "good", "misspeaks"],
    }
    body = {"model": model, "input": prompt,
            "text": {"format": {"type": "json_schema", "name": "evaluation", "schema": schema, "strict": True}}}
    req = urllib.request.Request("https://api.openai.com/v1/responses", data=json.dumps(body).encode(),
                                 headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"})
    try:
        r = json.load(urllib.request.urlopen(req, timeout=300))
    except Exception as e:  # noqa: BLE001
        return {"error": api_error_text(e)}
    text = next((c.get("text") for o in r.get("output", []) if o.get("type") == "message"
                 for c in o.get("content", []) if c.get("type") == "output_text"), None)
    if not text:
        return {"error": "応答に本文がありません", "raw": r}
    ev = json.loads(text)
    s = {k: v["score"] for k, v in ev["scores"].items()}
    p1 = stats.mean(s[f"Q{i}"] for i in range(1, 5))
    p23 = stats.mean(s[f"Q{i}"] for i in range(5, 13))
    ev["total_5"] = round(0.5 * p1 + 0.5 * p23, 2)
    ev["total_100"] = round((ev["total_5"] - 1) / 4 * 100, 1)
    ev["part1_mean"], ev["part23_mean"] = round(p1, 2), round(p23, 2)
    ev["model"], ev["usage"] = model, r.get("usage")
    return ev


# ─────────────────────────────── まとめ ───────────────────────────────
def fmt_t(sec):
    return f"{int(sec // 60)}:{int(sec % 60):02d}"


def analyze(run, use_llm=True, model="gpt-5.5"):
    run = Path(run)
    meta = json.loads((run / "meta.json").read_text(encoding="utf-8")) if (run / "meta.json").exists() else {}
    conv = [json.loads(l) for l in (run / "conversation.jsonl").read_text(encoding="utf-8").splitlines()
            if l.strip()] if (run / "conversation.jsonl").exists() else []
    boss, total = speech_segments(run / "boss_voice.wav")
    robot, _ = speech_segments(run / "robot_voice.wav")
    # 声の時刻を会話の経過時間にそろえる (会話の 0:00 = 部長の最初の一言の直前)
    # 録音は試合フォルダを作った時 (meta の started_wall) から。会話の 0:00 は positions.csv の wall_time - elapsed_s
    t_offset, t0_wall = 0.0, None
    try:
        for r in csv.DictReader(open(run / "positions.csv", encoding="utf-8")):
            if float(r["elapsed_s"]) > 0:
                t0_wall = float(r["wall_time"]) - float(r["elapsed_s"])
                t_offset = t0_wall - float(meta["started_wall"])
                break
    except (OSError, KeyError, ValueError):
        pass
    shift = lambda segs: [(round(s - t_offset, 2), round(e - t_offset, 2)) for s, e in segs]   # noqa: E731
    tm = timing_metrics(shift(boss), shift(robot), total)
    rl, src = robot_lines(run)
    robot_texts = [t for _, role, t in rl if role == "assistant"] or [c["text"] for c in conv if c.get("kind") == "robot"]
    rep_n, rep_ex = repeats(robot_texts)
    metrics = {
        "timing": tm, "position": position_metrics(run / "positions.csv"),
        "terminal3": t3_metrics(run / "terminal3_screen.log"),
        "text": {"robot_turns": len(robot_texts), "robot_chars_median": int(stats.median([len(t) for t in robot_texts]))
                 if robot_texts else None, "near_repeat_sentences": rep_n, "near_repeat_examples": rep_ex,
                 "boss_turns": sum(1 for c in conv if c.get("kind") == "boss"),
                 "boss_moves": [c["text"] for c in conv if c.get("kind") == "move"]},
        "speech_time_offset_s": round(t_offset, 2),
    }
    usage = next(iter(sorted((run / "terminal3_experiment").glob("*/usage.json"))), None)
    if usage:
        try:
            metrics["terminal3_usage"] = json.loads(usage.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            pass
    metrics["body_reaction"] = body_reaction(run, conv, shift(robot), t0_wall)
    body_text = body_reaction_text(metrics["body_reaction"])
    (run / "metrics.json").write_text(json.dumps(metrics, ensure_ascii=False, indent=2), encoding="utf-8")
    conv_text = merged_conversation(run, conv, t0_wall)
    cands = misspeak_candidates(run, conv, t0_wall)
    (run / "misspeak_candidates.json").write_text(json.dumps(cands, ensure_ascii=False, indent=1), encoding="utf-8")
    ev = None
    if use_llm and conv:
        ev = llm_evaluate(run, meta, conv_text, metrics, model, cands, body_text)
        log_misspeaks(run, ev.get("misspeaks") if isinstance(ev, dict) else None)
        (run / "evaluation.json").write_text(json.dumps(ev, ensure_ascii=False, indent=2), encoding="utf-8")
    write_report(run, meta, metrics, ev, conv_text)
    return metrics, ev


def log_misspeaks(run, items):
    """言い間違えを試合をまたいだ記録 (improvements/misspeaks.jsonl) に足す。改善依頼書 (improve_request.py) が読む。"""
    if not items:
        return
    f = Path(run).parent.parent / "improvements" / "misspeaks.jsonl"
    f.parent.mkdir(exist_ok=True)
    done = set()
    if f.exists():
        done = {(r.get("run"), r.get("at"), r.get("said")) for r in map(json.loads, f.read_text(encoding="utf-8").splitlines()) if r}
    with open(f, "a", encoding="utf-8") as fh:
        for it in items:
            if (Path(run).name, it.get("at"), it.get("said")) not in done:
                fh.write(json.dumps({"run": Path(run).name, **it}, ensure_ascii=False) + "\n")


def write_report(run, meta, m, ev, conv_text):
    t3 = meta.get("terminal3", {})
    L = [f"# 試合レポート: {run.name}", "",
         f"- 日時: {meta.get('started', '?')}  /  部長: {(meta.get('style_def') or {}).get('label', meta.get('style'))}"
         f"  /  長さ: {meta.get('duration_s', '?')} 秒  /  終わり方: {meta.get('end_reason', '?')}",
         f"- 端末3: `{t3.get('branch')}` {str(t3.get('head', ''))[:7]}  (未コミットの変更 {len(t3.get('uncommitted', []))} 件)", ""]
    if ev and "scores" in ev:
        L += [f"## 採点 (AI による目安): **{ev['total_100']} 点** (5 段階で {ev['total_5']}。第1部 {ev['part1_mean']} / 第2・3部 {ev['part23_mean']})",
              "", ev.get("summary", ""), "", "| 項目 | 点 | 理由 |", "|---|---|---|"]
        for k in QUESTIONS:
            s = ev["scores"][k]
            L.append(f"| {k} | {s['score']} | {s['reason']} |")
        L += ["", "## 直すべき点 (重要な順)", ""]
        for i, it in enumerate(ev.get("issues", []), 1):
            L += [f"{i}. **[{it['at']}] {it['problem']}** ({it['category']} / {', '.join(it['questions'])})",
                  f"   - 根拠: {it['evidence']}", f"   - 直し方 ({it['where']}): {it['fix']}"]
        L += ["", "## 良かった点", ""] + [f"- {g}" for g in ev.get("good", [])] + [""]
        ms = ev.get("misspeaks") or []
        L += ["## 言い間違え (記録して改善に回す。全試合分は improvements/misspeaks.jsonl)", ""]
        L += [f"- [{x['at']}] ({x['kind']}) 「{x['said']}」: {x['problem']} → {x['fix']}" for x in ms] or ["- なし"]
        L += [""]
    elif ev:
        L += [f"## 採点: 失敗 ({ev.get('error')})", ""]
    tm, pos, t3m, tx = m["timing"], m.get("position", {}), m.get("terminal3", {}), m["text"]
    lat = tm["reply_latency_s"]
    L += ["## 数値", "", "| 指標 | 値 |", "|---|---|",
          f"| 返事までの時間 (部長が話し終えてから店長が話し始めるまで) | 中央値 {lat['median']} 秒 / 9割 {lat['p90']} 秒 / 最大 {lat['max']} 秒 ({lat['n']} 回) |",
          f"| いちばん長い沈黙 | {tm['longest_silence_s']} 秒 |",
          f"| 5 秒以上の沈黙 | {len(tm['silences_over_5s'])} 回 " + " ".join(f"({fmt_t(x['at_s'])} {x['len_s']}秒)" for x in tm['silences_over_5s'][:6]) + " |",
          f"| 店長の話の途中で部長が話し始めた | {len(tm['boss_started_while_robot_talking_at_s'])} 回 |",
          f"| 部長の話の途中で店長が話し始めた (相づちを除く) | {len(tm['robot_started_while_boss_talking_at_s'])} 回 |",
          f"| 部長の話の途中の店長の相づち (1 秒以下) | {len(tm.get('robot_backchannels_during_boss_at_s', []))} 回 |",
          f"| 話した時間 店長 / 部長 | {tm['robot_talk_s']} 秒 / {tm['boss_talk_s']} 秒 |",
          f"| 店長の 1 回の発話 | 中央値 {tm['robot_utterance_len_s']['median']} 秒 / 最大 {tm['robot_utterance_len_s']['max']} 秒 / 15 秒超 {tm['robot_utterance_len_s']['over_15s']} 回 |",
          f"| 店長の返事 | {tx['robot_turns']} 回、1 回の文字数の中央値 {tx['robot_chars_median']} |",
          f"| ほぼ同じ文の繰り返し | {tx['near_repeat_sentences']} 文 " + (f"(例: {tx['near_repeat_examples'][0]})" if tx['near_repeat_examples'] else "") + " |"]
    if pos:
        L += [f"| 二人の距離 | 最小 {pos['min_distance_m']} m / 中央値 {pos['median_distance_m']} m / 3m より離れていた時間 {pos['time_far_over_3m_s']} 秒 |",
              f"| 0.8m より近づいた | {len(pos['times_closer_than_0_8m_at_s'])} 回 |",
              f"| 歩いた距離 店長 / 部長 | {pos['robot_travel_m']} m / {pos['boss_travel_m']} m (部長が店長について行った時間 {pos['boss_follow_s']} 秒) |"]
        bw = pos.get("boss_walks") or []
        if bw:
            ok = [w["caught_up_s"] for w in bw if w["caught_up_s"] is not None]
            L.append(f"| 部長が自分から歩いた後、店長がついて来たか (歩き終えて 20 秒以内に 2m 以内) | {len(ok)} / {len(bw)} 回"
                     + (f"、追いつくまで中央値 {stats.median(ok)} 秒" if ok else "")
                     + " / 来なかった: " + (", ".join(fmt_t(w["at_s"]) for w in bw if w["caught_up_s"] is None) or "なし") + " |")
    if t3m.get("available"):
        L.append("| 端末3 の判断 | " + " / ".join(f"{k} {v}" for k, v in t3m.items() if isinstance(v, int)) + " |")
        if t3m.get("エラーの行"):
            L += ["", "端末3 のエラーの行:", "```"] + t3m["エラーの行"] + ["```"]
    else:
        L.append("| 端末3 の判断 | (画面の出力なし: ターミナル3 で手で起動した回) |")
    if m.get("body_reaction"):
        L += ["", "## 部長の身体動作と店長の反応 (実測)", "", body_reaction_text(m["body_reaction"])]
    L += ["", "## 会話", "", "```", conv_text, "```", "",
          "## ファイル", "", "音声 `both_L_boss_R_robot.wav` (左=部長 右=店長) / 位置 `positions.csv` / 端末3 `terminal3_screen.log` / "
          "数値 `metrics.json` / 採点 `evaluation.json`", ""]
    (run / "report.md").write_text("\n".join(L), encoding="utf-8")


def main():
    ap = argparse.ArgumentParser(description="1 試合の記録を分析する")
    ap.add_argument("run")
    ap.add_argument("--no-llm", action="store_true")
    ap.add_argument("--model", default="gpt-5.5")
    a = ap.parse_args()
    t0 = time.time()
    m, ev = analyze(a.run, not a.no_llm, a.model)
    print(f"[分析] {a.run}: 返事までの中央値 {m['timing']['reply_latency_s']['median']} 秒"
          + (f" / 採点 {ev['total_100']} 点" if ev and 'total_100' in ev else (f" / 採点失敗 {ev.get('error')}" if ev else ""))
          + f" ({time.time() - t0:.0f} 秒)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
