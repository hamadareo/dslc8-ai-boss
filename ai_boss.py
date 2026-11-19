#!/usr/bin/env python3
"""AI 部長 — 端末3 (清水店長) を試すための相手役。端末3 とは別のプロセス・別のフォルダ。

・声: OpenAI Realtime (gpt-realtime-2.1) が部長として話す。店長の声は仮想デバイス robot_to_ai_boss の
  monitor から聞き、部長の声は ai_boss_to_robot へ流す (= 端末3 のマイク ai_boss_mic)。setup_audio.sh 参照。
・動き: シミュレータの部長アバターを UDP 5572 (公式の部長操作口) で歩かせる・店長を見る・身振り。
  店長と部長の位置は sim が流している ZMQ (5560 b"gt" / 5564 b"gq") を読むだけ (端末3 の接続には触れない)。
・記録: logs/ai_boss_<日時>.txt / .jsonl に、店長・部長の発言と部長の動きを経過時間つきで残す。

  python ai_boss.py --style standard          (ロボット側のリポジトリは T3_DIR、既定 ~/dslc8/robot)
  (性格パターンは styles.json。--list-styles で一覧)
"""
import argparse
import asyncio
import base64
import json
import math
import os
import random
import socket
import struct
import subprocess
import sys
import threading
import time
from pathlib import Path

import numpy as np
import websockets
import yaml
import zmq

HERE = Path(__file__).resolve().parent
SR = 24000
LINE1 = "こんばんは。ここの清水店長だよね。"   # 冒頭の決まった台詞 (大会の台本と同じ意味の、このリポジトリの言い回し)
LINE2 = "いやいや、写真で顔は見ていたからね。さっそく本題に入ってもいいかな?"
TOPIC_OPENING = ("店長が「はい」と答えました。本題を、あなたの言葉で1〜2文で具体的に切り出してください "
                 "(新商品を中央の丸テーブルに山積みにしたい、という案と理由)。前置きや予告"
                 "(「要点を伝えるね」等) だけで終えない。歩くのは、案を言ってからでよい。")
TOPIC_PRE_WAIT_S = 1.5     # ★ 2026-10-14 先に作っている本題を、店長の「はい」の後に待つ上限 (越えたら今作る)

# 部長が歩いて行ける場所 (店の地点 P1〜P9 と同じ座標。部長は店長と重ならないよう少し離れて立つ)
PLACES = {   # 店の地点 (x, y [m])。主催者のシミュレータの店の配置に合わせた値
    "入口のすぐ内側": (0.0, 0.0, "ガラス扉のすぐ内側。外からの見え方を確かめる時"),
    "入口正面": (0.5, 1.5, "今の新商品コーナー。外の通りから見える場所"),
    "入口と丸テーブルの間": (3.0, 0.0, "店の中ほどの通路"),
    "丸テーブルの入口側": (4.0, 1.0, "あなたが推す丸テーブルのそば"),
    "丸テーブルの奥側": (6.0, 1.0, "丸テーブルの奥、右の棚寄り"),
    "丸テーブルの手前側": (6.0, -1.0, "丸テーブルの手前側"),
    "上側の棚の前": (4.0, 2.0, "奥・上側の陳列棚の前"),
    "右奥の棚の前": (7.0, 0.0, "店の右奥の棚の前"),
    "下側の壁際": (4.0, -2.0, "店の手前側の壁際"),
}

def pick_scenario(which="random", rng=random):
    """この回の状況 (scenarios.json): 根拠 1・途中の話題 2・締め方 1 を選ぶ。which="none" なら無し (従来どおり)。"""
    f = HERE / "scenarios.json"
    if which == "none" or not f.exists():
        return None
    pool = json.loads(f.read_text(encoding="utf-8"))
    n_topics = max(0, min(len(pool["topics"]), int(os.environ.get("AI_BOSS_TOPICS", 3))))
    topics = rng.sample(pool["topics"], n_topics)
    out = {"angle": rng.choice(pool["angle"]), "ending": rng.choice(pool["ending"]), "topics": [],
           "mood": rng.choice(pool.get("mood") or [{"id": "neutral", "text": "ふつうの調子。"}])}
    for t in sorted(topics, key=lambda t: t["at_s"][0]):
        out["topics"].append({**t, "at": round(rng.uniform(*t["at_s"]))})
    for i in range(1, len(out["topics"])):                     # 続けて出さない (40 秒は空ける)
        if out["topics"][i]["at"] - out["topics"][i - 1]["at"] < 40:
            out["topics"][i]["at"] = out["topics"][i - 1]["at"] + 40
    return out


def load_styles():
    """性格パターン (styles.json)。label / prompt / skip / initiative_s / questions_only_after_agree。"""
    d = json.loads((HERE / "styles.json").read_text(encoding="utf-8"))
    return {k: v for k, v in d.items() if not k.startswith("_")}


STYLES = load_styles()


import re  # noqa: E402

# 店長の相づち (端末3 の相づちの声・「はい」だけの返事)。部長はこれには返事をしない (返すとお礼の往復が続く。2026-10-06)
BACKCHANNEL = re.compile(r"^(はい|ええ|うん|なるほど|そうですね|はい、?はい|ありがとうございます)[。、!！…]*$")
QUESTION = re.compile(r"[?？]|ますか|でしょうか|ですか|いかがですか|どう(され|思|お考え)")
# 部長が帰ると言った (この後は、店長に質問された時だけ答える。人間の部長も帰り際の見送りにいちいち返さない。
#   2026-10-08 ローカル部長: 見送りと「お先に」の往復が 1 分続き、「何か新しい話?」と話を再開させた)
FAREWELL = re.compile(r"お先に|失礼します|失礼するよ|帰るよ|帰ろうかな|帰ります|それじゃ(あ)?、?また|また(次|今度)の?(機会)?に")
# 部長の耳が拾った店長の細切れの音 (相づちの録音「ええ」が「え」、言いかけの「次」等)。3 文字以下で質問でなければ返事しない
def fragment(said):
    core = re.sub(r"[\s、。!！?？…・「」]", "", said)
    return len(core) <= 3 and not QUESTION.search(said)


# ★ 2026-10-10 部長の自動の身振り (Boss.auto_gesture_*)。採点の Q7 (部長の視線・身振りへの店長の反応) が 2.9/5 前後。
#   身振りは AI が gesture の道具を選んだ時だけで、ローカルの LLM (gemma-2-9b / qwen2.5-7b) は今日の 4 試合とも 0 回、
#   OpenAI Realtime でも 1 試合 0〜3 回 = 店長が反応する体の動きがそもそも無かった。人間の部長は、うなずく・顎に手を当てて
#   考える・両手を広げて推す・帰り際に手を振る。部長自身の発言の文字から決めて、その発言の声の出だしに合わせて動かす。
GEST_NAMES = {"think": "考え込む", "agree": "うなずく", "open": "両手を広げる", "wave": "手を振る"}
# うなずく: 部長が相手の話を受け止めた・認めた
AUTO_AGREE = re.compile(r"なるほど|確かに|たしかに|いいね|いいじゃない|いい(案|考え|ね)|それで(いこう|行こう|いい)|"
                        r"(わ|分)かった|了解|納得|悪くない|そうだね|そうか|その通り|そのとおり")
# 考え込む: 返事が迷い・ためらいで始まる
AUTO_THINK_HEAD = re.compile(r"^[「『\s]*(う[ーぅ〜~]+[んむ]|ん[ーぅ〜~]+|そうだな[ぁあー〜]*|そうだねえ|どうかな|どうだろう|"
                             r"考え|ふむ|うむ|むむ|ちょっと待って)")
# 両手を広げる: 部長が自分の案 (中央の丸テーブルに山積み) を推す。場所の名前としての「丸テーブルの手前側」等
#   (歩く時の一言・案内の確認) では広げない (今日の 4 試合の部長の発言で試すと、それが半分だった)
AUTO_OPEN = re.compile(r"真ん中|店の中央|丸テーブル(?!の(入口側|奥側|手前側|方|辺り|そば|横|前))|目立たせ|山積み")
# 手を振る: 帰り際 (FAREWELL より広く。「お疲れ」「じゃあ頼むよ」も)
AUTO_WAVE = re.compile(FAREWELL.pattern + r"|お疲れ|じゃあ[、,]?\s*(頼むよ|よろしく|また)|失礼")


# 店長が案内している (人の部長なら、言われたらついて行く)
GUIDE = re.compile(r"ご案内|案内します|こちらへ|こちらにどうぞ|一緒に(見|確認|行)|行きましょう|移動します|ついてきて|ついて来て")
AGREED = re.compile(r"やってみよう|試してみよう|それでいこう|その(形|方向|案)で|頼むよ|よろしく頼|お願いね")


def log_print(msg):
    print(msg, flush=True)


# ─────────────────────────── シミュレータ (位置を読む・部長を動かす) ───────────────────────────
class Sim:
    def __init__(self, host="127.0.0.1", ctl_port=5572, gt_port=5560, guest_port=5564):
        self.addr = (host, ctl_port)
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        ctx = zmq.Context.instance()
        self.gt = ctx.socket(zmq.SUB)
        self.gt.setsockopt(zmq.SUBSCRIBE, b"gt")
        self.gt.connect(f"tcp://{host}:{gt_port}")
        self.gq = ctx.socket(zmq.SUB)
        self.gq.setsockopt(zmq.SUBSCRIBE, b"gq")
        self.gq.connect(f"tcp://{host}:{guest_port}")
        self._robot = None      # (x, y, yaw, t)
        self._boss = None
        self._stop = threading.Event()
        threading.Thread(target=self._reader, daemon=True).start()

    @staticmethod
    def _yaw(qw, qx, qy, qz):
        return math.atan2(2 * (qw * qz + qx * qy), 1 - 2 * (qy * qy + qz * qz))

    def _reader(self):
        poller = zmq.Poller()
        poller.register(self.gt, zmq.POLLIN)
        poller.register(self.gq, zmq.POLLIN)
        while not self._stop.is_set():
            for sock, _ in poller.poll(200):
                try:
                    while True:
                        m = sock.recv(zmq.NOBLOCK)
                        if m[:2] == b"gt" and len(m) >= 2 + 28:
                            x, y, _z, qw, qx, qy, qz = struct.unpack("<7f", m[2:30])
                            self._robot = (x, y, self._yaw(qw, qx, qy, qz), time.monotonic())
                        elif m[:2] == b"gq" and len(m) >= 2 + 28:
                            x, y, _z, qw, qx, qy, qz = struct.unpack("<7f", m[2:30])
                            self._boss = (x, y, self._yaw(qw, qx, qy, qz), time.monotonic())
                except zmq.Again:
                    pass

    def robot(self):
        return self._robot if self._robot and time.monotonic() - self._robot[3] < 3 else None

    def boss(self):
        return self._boss if self._boss and time.monotonic() - self._boss[3] < 3 else None

    def _send(self, **kw):
        try:
            self.sock.sendto(json.dumps(kw).encode(), self.addr)
        except OSError:
            pass

    def goto(self, x, y):
        self._send(cmd="goto", x=float(x), y=float(y))

    def look(self, x, y):
        self._send(cmd="look", x=float(x), y=float(y))

    def gesture(self, name):
        keys = {"wave": 1, "open": 2, "think": 3, "agree": 4}
        if name in keys:
            self._send(cmd="gesture", mode=name, key=keys[name])

    def stop(self):
        self._send(cmd="stop")


def _load_route_planner():
    """店の什器を避ける道の計算 (端末3 と同じ mjlab_move.plan_legs)。読めなければ None (従来どおり一直線)。"""
    src = Path(os.environ.get("AI_BOSS_REPO") or os.environ.get("T3_DIR") or str(Path.home() / "dslc8" / "robot")) / "src"
    try:
        if str(src) not in sys.path:
            sys.path.insert(0, str(src))
        from mjlab_ctrl import mjlab_move  # noqa: PLC0415
        mjlab_move.plan_legs([(0.0, 0.0), (1.0, 0.0)])
        return mjlab_move
    except Exception as e:  # noqa: BLE001
        print(f"[ai-boss] ⚠ 什器を避ける道の計算を読めません ({type(e).__name__}: {e})。部長は一直線に歩きます", flush=True)
        return None


_ROUTE = None


class Mover:
    """部長の足: 指定の場所へ歩く / 店長について行く / 店長のそばへ戻る / 立ち止まって店長を見る。"""
    # 部長の体の半径 (mujoco_base_sim.USER_R 0.30) + 余裕。sim の部長は目標へ一直線に歩くだけで、什器に当たるとそこで止まる
    #   (2026-10-10 標準 1 試合目: 丸テーブルの向こうで「ついて行く」のまま 2 分半動けず、店長とも 5.4m 離れたまま)。
    #   _goto は什器を回り込む道の最初の中継点へ向かわせ、着いたら次の中継点へ (0.2 秒ごとに引き直す)。
    BODY_R = 0.40
    FOLLOW_DIST = 1.4
    NEAR_DIST = 1.3

    def __init__(self, sim, log):
        self.sim, self.log = sim, log
        self.mode = "idle"
        self.target = None
        self._last_goto = (None, 0.0)
        self._robot_hist = []
        self._follow_quiet_since = None
        self._waiting = False      # ★ 2026-10-10 ついて行く途中、こちらへ来る店長を待っている
        self._last_look = 0.0
        # ★ 2026-10-10 歩き出し (walk_to / ついて行く / そばへ) ごとの番号。丸テーブルを避ける記録は 1 回の歩き出しに
        #   1 つの円で 1 回だけ (以前はついて行く間、店長が動くたびに目標が変わり 0.2 秒ごとに書いて、1 試合 43 行)
        self._leg = 0
        self._detour_logged = set()
        self._tick_err = {}
        self._lock = threading.Lock()
        threading.Thread(target=self._loop, daemon=True).start()

    def _via(self, x, y):
        """今の部長の位置から (x, y) へ、丸テーブル (立入禁止の円) を避けて最初に向かう点。
        円に近すぎる時はまず外へ出る。直線が円に掛かる時は円の横の点を経由する (0.2 秒ごとに引き直す)。"""
        global _ROUTE
        if _ROUTE is None:
            _ROUTE = _load_route_planner() or False
        b = self.sim.boss()
        if not _ROUTE or not b:
            return x, y
        try:
            circles = list(_ROUTE.keepouts())
        except Exception:  # noqa: BLE001
            return x, y
        for cx, cy, r in circles:
            R = r + self.BODY_R
            d = math.hypot(b[0] - cx, b[1] - cy)
            if d < R:                                   # 近すぎる: 中心と反対へ出る
                k = (R + 0.1) / max(d, 1e-3)
                return self._note_detour((cx, cy), cx + (b[0] - cx) * k, cy + (b[1] - cy) * k)
            sx, sy = x - b[0], y - b[1]
            L2 = sx * sx + sy * sy
            if L2 < 1e-6:
                continue
            t = max(0.0, min(1.0, ((cx - b[0]) * sx + (cy - b[1]) * sy) / L2))
            qx, qy = b[0] + sx * t, b[1] + sy * t        # 直線上で円の中心に一番近い点
            q = math.hypot(qx - cx, qy - cy)
            if 0.0 < t < 1.0 and q < R and math.hypot(x - cx, y - cy) >= R:
                if q < 1e-3:                              # 中心を通る: 直線の横へ
                    ux, uy = -sy / math.sqrt(L2), sx / math.sqrt(L2)
                else:
                    ux, uy = (qx - cx) / q, (qy - cy) / q
                return self._note_detour((cx, cy), cx + ux * (R + 0.2), cy + uy * (R + 0.2))
        return x, y

    def _note_detour(self, circle, vx, vy):
        """丸テーブルを避ける中継点を使った: 記録は 1 回の歩き出し (self._leg) に、その円で 1 回だけ。"""
        logged = getattr(self, "_detour_logged", None)
        if not isinstance(logged, set):
            logged = self._detour_logged = set()
        key = (getattr(self, "_leg", 0), round(circle[0], 1), round(circle[1], 1))
        if key not in logged:
            logged.add(key)
            self.log("move", f"丸テーブルを避けて ({vx:.1f},{vy:.1f}) を経由")
        return vx, vy

    def _new_leg(self):
        """歩き出し (行き先・歩き方が変わった) の印。丸テーブルを避ける記録を 1 回分あらためる。"""
        self._leg = getattr(self, "_leg", 0) + 1

    def _goto(self, x, y):
        x, y = self._via(x, y)
        (px, py), t = self._last_goto if self._last_goto[0] else ((None, None), 0.0)
        if px is None or math.hypot(x - px, y - py) > 0.25 or time.monotonic() - t > 3.0:
            self.sim.goto(x, y)
            self._last_goto = ((x, y), time.monotonic())

    def _stand_near(self, rx, ry, bx, by, dist):
        dx, dy = bx - rx, by - ry
        d = math.hypot(dx, dy) or 1.0
        return rx + dx / d * dist, ry + dy / d * dist

    def walk_to(self, place):
        if place not in PLACES:
            return f"そこへは行けません。行ける場所: {', '.join(PLACES)}"
        x, y, _ = PLACES[place]
        r = self.sim.robot()
        if r and math.hypot(r[0] - x, r[1] - y) < 1.0:     # 店長がその場所にいる: 少し離れて立つ
            b = self.sim.boss() or (x - 1, y, 0, 0)
            x, y = self._stand_near(r[0], r[1], b[0], b[1], self.NEAR_DIST)
        with self._lock:
            self.mode, self.target = "walk", (x, y)
            self._new_leg()
        self.log("move", f"{place} へ歩く ({x:.1f},{y:.1f})")
        return f"{place} へ歩き始めました"

    def follow(self):
        with self._lock:
            self.mode, self.target = "follow", None
            self._follow_quiet_since = None
            self._new_leg()
        self.log("move", "店長について行く")
        return "店長について行きます"

    def come_near(self):
        with self._lock:
            self.mode, self.target = "near", None
            self._new_leg()
        self.log("move", "店長のそばへ")
        return "店長のそばへ行きます"

    COME_WAIT_DIST = 4.0      # 店長がこちらへ歩いて来ている時、この距離より近ければ部長はその場で待つ
    # 店長がこちらへ来ていても、これより近ければ (ぶつかる) 横へよけて道をあける。以前は 1.5m だったが、店長 (sim のロボット)
    #   は話しに来ると部長の 1.3〜1.7m 手前で止まる (今日までの全試合の位置の記録) ので、話しに来た店長からも毎回よけていた
    SIDESTEP_DIST = 1.0
    COME_PATH_R = 1.5         # 店長の進む先 (直線) が部長からこれより近くを通るなら「こちらへ来ている」

    def robot_coming(self, r, b, ux, uy, vn, dist):
        """店長がこちらへ歩いて来ているか: 進む向きが部長の方 (向きの内積 > 0.5)、または進む先の直線が部長のそば
        (COME_PATH_R 以内) を通る。SIDESTEP_DIST より近い時は、道をあける (よける) 方に任せるので False。"""
        if vn <= 0.15 or not (self.SIDESTEP_DIST <= dist < self.COME_WAIT_DIST):
            return False
        dx, dy = b[0] - r[0], b[1] - r[1]
        along = dx * ux + dy * uy                      # 進む向きに沿った部長までの距離
        if along <= 0:
            return False
        if along / dist > 0.5:
            return True
        return abs(dx * uy - dy * ux) < self.COME_PATH_R   # 進む先の直線から部長までの距離

    def robot_moving(self):
        """店長が直近 3 秒で 0.15m 以上動いたか (歩いている・向き直っている)。"""
        h = self._robot_hist
        return bool(h) and math.hypot(h[-1][1] - h[0][1], h[-1][2] - h[0][2]) > 0.15

    def _loop(self):
        while True:
            time.sleep(0.2)
            self._safe_tick()

    def _safe_tick(self):
        """★ 2026-10-10 1 回分の _tick の失敗で、部長の足 (このスレッド) が試合の終わりまで止まらないようにする。
        失敗は画面 (と ai_boss の出力) にだけ出す (会話の記録には書かない。採点の AI が読む)。同じ失敗は 10 秒に 1 回。"""
        try:
            r, b = self.sim.robot(), self.sim.boss()
            if not r or not b:
                return False
            self._tick(r, b, time.monotonic())
            return True
        except Exception as e:  # noqa: BLE001
            errs = getattr(self, "_tick_err", None)
            if errs is None:
                errs = self._tick_err = {}
            key, now = f"{type(e).__name__}: {e}", time.monotonic()
            if now - errs.get(key, -1e9) >= 10.0:
                errs[key] = now
                import traceback  # noqa: PLC0415
                print(f"[ai-boss] ⚠ 部長の足の計算で失敗 (続けます): {key}\n{traceback.format_exc(limit=3)}", flush=True)
            return False

    def _tick(self, r, b, now):
        """0.2 秒ごとの 1 回分 (テストで位置を与えて呼べるように分けた)。"""
        self._robot_hist = [(t, x, y) for t, x, y in self._robot_hist if now - t < 3.0] + [(now, r[0], r[1])]
        moved = math.hypot(r[0] - self._robot_hist[0][1], r[1] - self._robot_hist[0][2])
        dist = math.hypot(r[0] - b[0], r[1] - b[1])
        h = self._robot_hist
        vx, vy = h[-1][1] - h[0][1], h[-1][2] - h[0][2]
        vn = math.hypot(vx, vy)
        ux, uy = (vx / vn, vy / vn) if vn > 0.15 else (0.0, 0.0)
        coming = self.robot_coming(r, b, ux, uy, vn, dist)
        with self._lock:
            mode, target = self.mode, self.target
            # 店長が歩き出した (3 秒で 0.3m 以上) のに部長が立っているだけ: 人と同じく、ついて行く
            #   ★ 0.6m だと、店長 (sim のロボット) は 0.15m/秒ほどで歩くので一度も当てはまらず、部長が案内に
            #   ついて行かなかった (2026-10-08 頑固: 店長 16.6m・部長 0.3m。採点の Q12 が毎回 2〜3)
            #   ★ 2026-10-10 こちらへ歩いて来る店長には、ついて行かない (立って待つ。追いかけっこになる)
            if mode == "idle" and moved > 0.3 and dist < 5.0 and not coming:
                self.mode = mode = "follow"
                self._follow_quiet_since = None
                self._new_leg()
                self.log("move", "店長が歩き出したので、ついて行く")
        if mode != "follow":
            self._waiting = False
        if mode == "walk":
            self._goto(*target)
            if math.hypot(b[0] - target[0], b[1] - target[1]) < 0.45:
                with self._lock:
                    self.mode = "idle"
        elif mode == "follow":
            to_b = ((b[0] - r[0]) / (dist or 1), (b[1] - r[1]) / (dist or 1))
            if coming:
                # ★ 2026-10-10 店長がこちらへ歩いて来ている: その場で待つ (店長の方を見る)。以前は「歩いている店長の後ろ
                #   (進む向きの反対側) につく」ので、こちらへ来る店長の後ろ = 店長の歩き始めの所へ部長が向かい、
                #   すれ違ってはまた追う追いかけっこになった (20261010_011503 の 139.8〜143.4 秒・276〜278 秒 等)
                if not self._waiting:
                    self._waiting = True
                    self.sim.stop()
                    self._last_goto = (None, 0.0)
                    self.log("move", "店長がこちらへ来るので、その場で待つ")
                if now - self._last_look > 1.0:
                    self.sim.look(r[0], r[1])
                    self._last_look = now
            elif vn > 0.15 and ux * to_b[0] + uy * to_b[1] > 0.5 and dist < self.SIDESTEP_DIST:
                # 店長がこちらへ歩いて来て SIDESTEP_DIST より近い (話しに来ただけなら手前で止まる。部長が通り道にいる): 横へよけて道をあける
                side = 1 if (-uy) * to_b[0] + ux * to_b[1] >= 0 else -1
                if not (abs(-uy * side) < 1e-6 and abs(ux * side) < 1e-6):
                    tx, ty = b[0] - uy * side * 1.1, b[1] + ux * side * 1.1
                    if not (-0.3 <= tx <= 7.5 and -2.2 <= ty <= 2.4):
                        tx, ty = b[0] + uy * side * 1.1, b[1] - ux * side * 1.1
                    self._goto(max(-0.3, min(7.5, tx)), max(-2.2, min(2.4, ty)))
            elif vn > 0.15 and dist > self.FOLLOW_DIST + 0.3 and ux * to_b[0] + uy * to_b[1] > 0.5:
                # ★ 2026-10-10 遠く (COME_WAIT_DIST 以上) からこちらへ来る店長: 後ろへ回り込まず、間の店長側へ寄る
                self._goto(*self._stand_near(r[0], r[1], b[0], b[1], self.FOLLOW_DIST))
            elif vn > 0.15 and dist > self.FOLLOW_DIST + 0.3:
                # 歩いている店長の後ろ (進む向きの反対側) につく
                self._goto(r[0] - ux * self.FOLLOW_DIST, r[1] - uy * self.FOLLOW_DIST)
            elif dist > self.FOLLOW_DIST + 0.3:
                self._goto(*self._stand_near(r[0], r[1], b[0], b[1], self.FOLLOW_DIST))
            if self._waiting and not coming:
                self._waiting = False                  # 店長が来るのをやめた・着いた: いつものついて行き方に戻る
            if moved < 0.15:
                self._follow_quiet_since = self._follow_quiet_since or now
                if now - self._follow_quiet_since > 4.0 and dist < self.FOLLOW_DIST + 0.6:
                    with self._lock:
                        self.mode = "idle"
                    self.log("move", "店長が止まったので立ち止まる")
            else:
                self._follow_quiet_since = None
        elif mode == "near":
            self._goto(*self._stand_near(r[0], r[1], b[0], b[1], self.NEAR_DIST))
            if dist < self.NEAR_DIST + 0.35:
                with self._lock:
                    self.mode = "idle"
        if self.mode == "idle" and now - self._last_look > 1.5 and dist > 0.4:
            self.sim.look(r[0], r[1])           # 立っている時は店長の方を見る
            self._last_look = now


# ─────────────────────────────────────── 会話 ───────────────────────────────────────
class Boss:
    def __init__(self, args):
        self.args = args
        self.style = args.style
        st = load_styles()[args.style]
        self.style_prompt = st["prompt"]
        self.scenario = pick_scenario(getattr(args, "scenario", "random"))
        self.knobs = {"skip": float(st.get("skip", 0.0)), "initiative_s": float(st.get("initiative_s", 14)),
                      "questions_only_after_agree": bool(st.get("questions_only_after_agree")),
                      # 部長が自分から歩く間隔 (秒)。性格に無ければ全員 AI_BOSS_AUTO_WALK_S (既定 35)。0 で歩かない
                      #   (利用者 2026-10-09「部長はもっと動き回ってください」)
                      "auto_walk_s": float(st.get("auto_walk_s", os.environ.get("AI_BOSS_AUTO_WALK_S", 35))),
                      # ★ 2026-10-10 自動の身振り (うなずく・考え込む・両手を広げる・手を振る)。AI_BOSS_AUTO_GESTURE=0 で全員止める。
                      #   性格ごとに auto_gesture (false で止める) / auto_gesture_max (1 試合の上限) / auto_gesture_gap_s を書ける
                      "auto_gesture": (os.environ.get("AI_BOSS_AUTO_GESTURE", "1").strip().lower() not in ("0", "false", "no", "off")
                                       and bool(st.get("auto_gesture", True))),
                      "auto_gesture_max": int(st.get("auto_gesture_max", os.environ.get("AI_BOSS_AUTO_GESTURE_MAX", 6))),
                      "auto_gesture_gap_s": float(st.get("auto_gesture_gap_s", os.environ.get("AI_BOSS_AUTO_GESTURE_GAP_S", 12))),
                      "auto_open_max": int(st.get("auto_open_max", os.environ.get("AI_BOSS_AUTO_OPEN_MAX", 2))),
                      "think_listen_s": float(st.get("think_listen_s", os.environ.get("AI_BOSS_THINK_LISTEN_S", 8)))}
        if args.initiative_s is not None:
            self.knobs["initiative_s"] = args.initiative_s
        ts = time.strftime("%Y%m%d_%H%M%S")
        (HERE / "logs").mkdir(exist_ok=True)
        # 記録: --run-dir があればその試合のフォルダへ (会話・Realtime の全イベント・位置)。無ければ logs/ へ
        self.run_dir = Path(args.run_dir) if args.run_dir else None
        if self.run_dir:
            self.run_dir.mkdir(parents=True, exist_ok=True)
            base = self.run_dir
            if self.scenario:
                (base / "scenario.json").write_text(json.dumps(self.scenario, ensure_ascii=False, indent=1), encoding="utf-8")
            self.txt = open(base / "conversation.txt", "w", encoding="utf-8")
            self.jsonl = open(base / "conversation.jsonl", "w", encoding="utf-8")
        else:
            self.txt = open(HERE / "logs" / f"ai_boss_{ts}_{args.style}.txt", "w", encoding="utf-8")
            self.jsonl = open(HERE / "logs" / f"ai_boss_{ts}_{args.style}.jsonl", "w", encoding="utf-8")
            base = HERE / "logs" / f"ai_boss_{ts}_{args.style}"
        self.events = open(f"{base}_realtime_events.jsonl" if not self.run_dir else base / "boss_realtime_events.jsonl",
                           "w", encoding="utf-8")
        self.positions = open(f"{base}_positions.csv" if not self.run_dir else base / "positions.csv",
                              "w", encoding="utf-8")
        self.positions.write("wall_time,elapsed_s,robot_x,robot_y,robot_yaw_deg,boss_x,boss_y,boss_yaw_deg,"
                             "boss_move,boss_speaking,robot_talking\n")
        self.t0 = None
        self.sim = Sim(args.host)
        self.mover = Mover(self.sim, self.log)
        self.step = 0                    # 冒頭: 0=最初の台詞 (LINE1) の返事待ち 1=2つ目の返事待ち 2=本題
        self.robot_voice_ts = 0.0        # 店長の声 (音量) が最後に聞こえた時刻
        self.robot_talking = False
        self.boss_audio_end = 0.0        # 部長の声が鳴り終わる見込みの時刻
        self.response_active = False
        self.resp_had_audio = False
        self.resp_had_tool = False
        self.resp_event_ts = 0.0         # 返事の頼み・返事の音などが最後に届いた時刻 (response_watchdog 用)
        self.pending = None
        self.last_activity = time.monotonic()
        self.boss_text = ""
        self.robot_text, self.robot_text_ts = "", 0.0
        self.committed_ts = 0.0
        self.agreed = False
        self.leaving = False          # 部長が帰ると言った
        self.boss_last = ""
        # 身振り (AI の道具・自動の両方): 最後の身振りの時刻、自動の回数、この返事の声の出だし
        self.last_gesture_ts = -1e9
        self.last_tool_gesture_ts = -1e9
        self.auto_gestures = {"total": 0, "open": 0, "wave": 0}
        self.last_listen_think_ts = -1e9
        self.robot_talk_start = 0.0
        self._listen_turn_done = False
        self.resp_audio_start = None
        self.topic_pending = None        # 途中の話題を入れて頼んだ返事 ({"topic", "sent", "seq"})。言ったら記録する
        # ★ 2026-10-10 返事の頼みの番号 (response.create の metadata.boss_seq / event_id "boss_req_<番号>")。届いた発言・
        #   response.done・断りがどの頼みの物かをこれで見る (以前は「最後に頼んだ話題の返事」に数えていて、見張りが下ろした
        #   前の返事が遅れて届くと、それを話題の返事と取り違えた)
        self._seq = 0
        self._await_seq = None           # 返事 (response.created → done) か断りをまだ待っている頼みの番号
        self._rid_seq = {}               # 返事の id → 頼みの番号
        self._topic_by_seq = {}          # 話題を入れた頼みの番号 → 話題
        self._exact_lines = set()        # say_exact で言っている決まった台詞 (途中の話題の返事と取り違えない)
        self._resp_exact = False
        self.player = None
        self.recorder = None
        self.ws = None

    # 記録
    def elapsed(self):
        return 0.0 if self.t0 is None else time.monotonic() - self.t0

    def log(self, kind, text):
        e = self.elapsed()
        stamp = f"{int(e // 60)}:{int(e % 60):02d}"
        label = {"robot": "店長", "boss": "部長", "move": "部長の動き", "info": "情報"}.get(kind, kind)
        line = f"[{stamp}] {label}: {text}"
        log_print(line)
        self.txt.write(line + "\n")
        self.txt.flush()
        self.jsonl.write(json.dumps({"t": round(e, 2), "kind": kind, "text": text}, ensure_ascii=False) + "\n")
        self.jsonl.flush()

    # 音声の入出力 (pulse の parec/pacat。仮想デバイスは setup_audio.sh が作る)
    def start_audio(self):
        self.player = subprocess.Popen(
            ["pacat", "--playback", "-d", self.args.boss_sink, f"--rate={SR}", "--channels=1",
             "--format=s16le", "--raw", "--latency-msec=60"], stdin=subprocess.PIPE)
        self.recorder = subprocess.Popen(
            ["parec", "-d", self.args.robot_sink + ".monitor", f"--rate={SR}", "--channels=1",
             "--format=s16le", "--raw", "--latency-msec=40"], stdout=subprocess.PIPE)

    def _play_writer(self):
        """部長の声を pacat に書く専用のスレッド。pacat は実時間でしか受け取らないので、書き込みは待たされる。
        以前は会話の処理 (asyncio) の中で直接書いていて、部長が長く話す間、店長の声の受け取りや位置の記録まで
        止まっていた (WSL の 5 分の試合で最大 13 秒)。"""
        while True:
            pcm = self._play_q.get()
            if pcm is None:
                return
            try:
                self.player.stdin.write(pcm)
                self.player.stdin.flush()
            except (BrokenPipeError, OSError):
                return

    def play(self, pcm):
        if getattr(self, "_play_q", None) is None:
            import queue  # noqa: PLC0415
            self._play_q = queue.Queue()
            threading.Thread(target=self._play_writer, daemon=True).start()
        self._play_q.put(pcm)
        now = time.monotonic()
        self.boss_audio_end = max(now, self.boss_audio_end) + len(pcm) / (SR * 2)
        # 声は別スレッドで鳴るので、ここに届いた時刻ではなく「鳴り終わる時刻」を最後の活動にする
        #   (届いた時刻にすると、長い発言の途中から沈黙を数え始めて、部長が早すぎる一言を挟んでいた)
        self.last_activity = self.boss_audio_end

    async def mic_loop(self):
        loop = asyncio.get_running_loop()
        chunk = SR * 2 // 50          # 20ms
        while True:
            data = await loop.run_in_executor(None, self.recorder.stdout.read, chunk)
            if not data:
                log_print("[ai-boss] 店長の声の入力が止まりました")
                return
            a = np.frombuffer(data, dtype=np.int16).astype(np.float32)
            if a.size and float(np.sqrt(np.mean(a * a))) > 300:
                self.robot_voice_ts = time.monotonic()
                self.last_activity = self.robot_voice_ts
            await self.send(({"type": "input_audio_buffer.append",
                                           "audio": base64.b64encode(data).decode()}))

    # Realtime
    def instructions(self):
        places = " / ".join(f"{k} ({v[2]})" for k, v in PLACES.items())
        tmpl = (HERE / "boss_prompt.txt").read_text(encoding="utf-8")
        tmpl = "\n".join(l for l in tmpl.splitlines() if not l.startswith("#"))
        out = tmpl.replace("{style}", self.style_prompt).replace("{places}", places)
        sc = self.scenario
        if sc:
            out += ("\n\n## この回の状況 (本題の研修の話に加えて)\n- " + sc["angle"]["text"] + "\n- 今日の調子: " + sc.get("mood", {}).get("text", "")
                    + "\n- 締め方: " + sc["ending"]["text"]
                    + "\n- 話の途中で、進行の指示が来たら、その話題を自分の言葉で自然に持ち出す。")
        return out

    def tools(self):
        return [
            {"type": "function", "name": "walk_to", "description": "店内の場所へ歩いて行く (話しながら呼んでよい)。",
             "parameters": {"type": "object", "properties": {"place": {"type": "string", "enum": list(PLACES)}},
                            "required": ["place"]}},
            {"type": "function", "name": "follow_store_manager",
             "description": "店長の案内について行く (店長が歩き出したら自動でもついて行く)。",
             "parameters": {"type": "object", "properties": {}, "required": []}},
            {"type": "function", "name": "come_to_store_manager", "description": "店長のそばへ戻る。",
             "parameters": {"type": "object", "properties": {}, "required": []}},
            {"type": "function", "name": "gesture", "description": "身振りを一つ。",
             "parameters": {"type": "object", "properties": {
                 "name": {"type": "string", "enum": ["think", "agree", "open", "wave"]}}, "required": ["name"]}},
        ]

    async def send(self, ev):
        """送る (audio の append 以外は記録する。append は 20ms ごとなので数えるだけ)。"""
        if ev.get("type") == "input_audio_buffer.append":
            self._appends = getattr(self, "_appends", 0) + 1
        else:
            self.record_event("send", ev)
        await self.ws.send(json.dumps(ev))

    async def connect(self):
        if self.args.engine == "local":
            # ローカル版 (LM Studio + faster-whisper + VOICEVOX)。同じイベントを返すので、以下の処理はそのまま使う
            from local_realtime import LocalRealtime  # noqa: PLC0415
            self.ws = LocalRealtime(llm_url=self.args.llm_url, llm_model=self.args.llm_model, stt_url=self.args.stt_url,
                                    tts_url=self.args.tts_url, speaker=self.args.tts_speaker, speed=self.args.tts_speed,
                                    log=log_print)
            self.args.llm_model = self.ws.llm_model          # auto の時は選んだモデルの名前を記録に残す
            await self.send(({"type": "session.update", "session": {
                "type": "realtime", "instructions": self.instructions(), "tools": self.tools(),
                "audio": {"input": {"turn_detection": {"silence_duration_ms": self.args.silence_ms,
                                                       "prefix_padding_ms": 300}}}}}))
            return
        key = self.args.api_key
        url = f"wss://api.openai.com/v1/realtime?model={self.args.model}"
        self.ws = await websockets.connect(url, additional_headers={"Authorization": f"Bearer {key}"},
                                           open_timeout=15, max_size=16 * 1024 * 1024)
        await asyncio.wait_for(self.ws.recv(), 10)
        await self.send(({"type": "session.update", "session": {
            "type": "realtime", "instructions": self.instructions(), "output_modalities": ["audio"],
            "tools": self.tools(), "tool_choice": "auto",
            "audio": {"input": {"format": {"type": "audio/pcm", "rate": SR},
                                "transcription": {"model": "gpt-4o-mini-transcribe", "language": "ja"},
                                "turn_detection": {"type": "server_vad", "threshold": 0.5,
                                                   "silence_duration_ms": self.args.silence_ms,
                                                   "prefix_padding_ms": 300,
                                                   "create_response": False, "interrupt_response": False}},
                      "output": {"voice": self.args.voice, "format": {"type": "audio/pcm", "rate": SR}}}}}))

    def _new_seq(self):
        self._seq = getattr(self, "_seq", 0) + 1
        self._await_seq = self._seq
        return self._seq

    def _seq_of(self, m):
        """届いたイベントがどの頼み (番号) の返事か。response.created / done は metadata.boss_seq、他は response_id から。
        分からなければ None (その時は以前どおり「最後の頼み」として扱う)。"""
        r = m.get("response") if isinstance(m.get("response"), dict) else {}
        rid = m.get("response_id") or r.get("id")
        bs = (r.get("metadata") or {}).get("boss_seq") if isinstance(r.get("metadata"), dict) else None
        rs = getattr(self, "_rid_seq", None)
        if rs is None:
            rs = self._rid_seq = {}
        if bs is not None:
            try:
                seq = int(bs)
            except (TypeError, ValueError):
                seq = None
            if seq is not None and rid:
                rs[rid] = seq
            return seq
        return rs.get(rid) if rid else None

    async def say_exact(self, line):
        """決まった台詞 (冒頭の 2 つ・歩き出しの一言)。
        ★ 2026-10-10 呼んだ側 (reply_when_quiet) が店長の話し出しで取り消されても、台詞は最後まで言う (shield)。
        以前は合成の途中で取り消されて response.done が出ず、response_active が約 30 秒立ったまま・冒頭の 2 つ目の台詞
        (LINE2) を言わないまま本題を待った。"""
        self._exact_lines = getattr(self, "_exact_lines", set()) | {line.strip()}   # この発言は途中の話題の返事ではない
        if hasattr(self.ws, "speak_exact"):            # ローカル版: モデルを通さずにそのまま読み上げる
            seq = self._new_seq()
            self.response_active = True
            self.resp_had_audio = self.resp_had_tool = False
            self.resp_audio_start = None
            self.resp_event_ts = time.monotonic()
            await asyncio.shield(self.ws.speak_exact(line, metadata={"boss_seq": str(seq), "exact": "1"}))
            return
        await asyncio.shield(self.create_response(
            f"次の台詞を一字一句そのまま、部長として自然な声で言ってください。ほかには何も言わず、道具も使わない:「{line}」",
            tools=False, topic=False))

    # ★ 2026-10-10 途中の話題の記録を本当のことにする。以前は頼んだ時に「(この回の話題を出す: lighting)」と書いていたので、
    #   その返事が LM Studio の固まり・断り (前の返事の最中) で出なかった時も記録には残り、採点の AI は「部長が話題を出したのに
    #   店長が無視した」と減点した (20261010_004621 の lighting / theft / rainy_day: 部長はどれも一言も言っていない)。
    #   今は、その話題を入れた返事を部長が実際に言った時 (文字が届いた時。繋ぎの一言は除く) だけ、その発言の直前に同じ書式で書く。
    #   言えなかった時は別の言い方 (「…は部長が言えなかった」) で書き、次の返事でもう一度入れる (TOPIC_RETRIES 回まで)。
    TOPIC_RETRIES = 2

    def _due_topic(self):
        """出してよくなった途中の話題 (1 回の返事に 1 つ)。冒頭・帰り際は出さない。記録はまだ書かない (_topic_voiced)。"""
        if not self.scenario or self.step < 2 or self.leaving or self.t0 is None:
            return None
        for t in self.scenario["topics"]:
            if not t.get("used") and self.elapsed() >= t["at"]:
                t["used"] = True
                return t
        return None

    def _topic_matches(self, seq):
        """届いた返事 (番号 seq) が、いま話題の返事を待っている頼み (topic_pending) の物か。番号が分からない時は以前どおり。"""
        tp = self.topic_pending
        return bool(tp) and (seq is None or tp.get("seq") is None or tp["seq"] == seq)

    def _topic_voiced(self, seq=None):
        """話題を入れた返事を部長が言った: 記録に「(この回の話題を出す: id)」(採点はこの行の後の店長の応じ方を見る)。
        ★ 2026-10-10 番号 seq の返事の物だけ数える。見張りが下ろした前の話題の頼みの返事が遅れて届いた時は、その話題を
        (まだ言っていなければ) 言ったことにする (本当に言ったので)。"""
        if self._topic_matches(seq):
            tp, self.topic_pending = self.topic_pending, None
            t = tp["topic"]
        else:
            t = getattr(self, "_topic_by_seq", {}).get(seq) if seq is not None else None
            if t is None:
                return
        if t.get("voiced"):
            return
        t["voiced"] = t["used"] = True
        self.log("info", f"(この回の話題を出す: {t['id']})")

    def _topic_failed(self, why, rearm=True):
        """話題を入れた返事が出なかった: 別の言い方で記録し、次の返事でもう一度 (TOPIC_RETRIES 回まで)。"""
        tp, self.topic_pending = self.topic_pending, None
        if not tp:
            return
        t = tp["topic"]
        if t.get("voiced"):                              # ★ 2026-10-10 前の頼みの返事 (遅れて届いた) でもう言っている
            return
        t["tries"] = t.get("tries", 0) + 1
        again = rearm and t["tries"] <= self.TOPIC_RETRIES and not self.leaving
        if again:
            t["used"] = False
        if why:
            self.log("info", f"(部長の返事が{why}ため、話題 {t['id']} は部長が言えなかった。店長には伝わっていない"
                     + ("。次の返事でもう一度)" if again else ")"))
        elif not again:
            self.log("info", f"(話題 {t['id']} は部長が言えないまま終わった。店長には伝わっていない)")

    async def create_response(self, instructions=None, tools=True, topic=True):
        if self.topic_pending and topic:
            self._topic_failed("", rearm=True)           # 前の話題の返事の結果が来ないまま次を頼む (念のため): 入れ直す
        t = self._due_topic() if topic else None
        seq = self._new_seq()
        if t:
            self.topic_pending = {"topic": t, "sent": time.monotonic(), "seq": seq}
            if getattr(self, "_topic_by_seq", None) is None:
                self._topic_by_seq = {}
            self._topic_by_seq[seq] = t
            instructions = ((instructions + "\n") if instructions else "") + \
                ("(進行の指示) 店長の直前の話に短く反応してから、自然な流れで次の話題を持ち出してください: " + t["text"])
        # ★ 2026-10-10 頼みの番号: metadata は返事 (response.created / done) に返ってくる。event_id は断りの error に返ってくる
        resp = {"metadata": {"boss_seq": str(seq)}}
        if instructions:
            resp["instructions"] = self.instructions() + "\n\n" + instructions
        if not tools:
            resp["tool_choice"] = "none"
        self.response_active = True
        self.resp_had_audio = self.resp_had_tool = False
        self.resp_audio_start = None
        self.resp_event_ts = time.monotonic()
        await self.send(({"type": "response.create", "event_id": f"boss_req_{seq}", "response": resp}))

    async def reply_when_quiet(self):
        """店長の話が終わって少し間が空いたら返事をする (TTS の文の切れ目で割り込まないように)。"""
        try:
            gap = self.args.reply_gap
            end = time.monotonic() + 10.0
            while time.monotonic() < end:
                await asyncio.sleep(0.1)
                if self.robot_talking:
                    return
                now = time.monotonic()
                if now - self.robot_voice_ts >= gap and not self.response_active and now >= self.boss_audio_end:
                    break
            if self.response_active and self.step < 2:
                # 冒頭の 2 つ目の台詞・本題は飛ばせないので、前の返事が終わる (か見張りが下ろす) まで待ってから言う
                end = time.monotonic() + self.WATCHDOG_S + 2.0
                while self.response_active and time.monotonic() < end:
                    await asyncio.sleep(0.1)
            if self.response_active:
                # ★ 2026-10-10 以前は 10 秒待っても前の返事が終わっていないまま次を頼み、LM Studio が固まった時に 2 つの
                #   頼み (131.68 と 150.68) が重なって両方 120 秒待った。前の返事がまだなら頼まない (その返事が答えになる)
                self.log("info", "(前の返事がまだ終わっていないので、新しい返事は頼まない)")
                return
            if self.step == 0:
                self.step = 1
                await self.say_exact(LINE2)
                # ★ 2026-10-14 本題を先に作っておく (ローカル版)。以前は店長の「はい」の後に本題を作り始め、約 6 秒黙った
                if hasattr(self.ws, "pregenerate_text") and getattr(self, "_topic_pre", None) is None:
                    self._topic_pre = asyncio.ensure_future(self.ws.pregenerate_text(TOPIC_OPENING))
                return
            if self.step == 1:
                text, pre = "", getattr(self, "_topic_pre", None)
                if pre is not None:
                    try:                                   # 待つ間に取り消されても step は 1 のまま (次の返事で本題)
                        text = await asyncio.wait_for(asyncio.shield(pre), timeout=TOPIC_PRE_WAIT_S)
                    except asyncio.TimeoutError:
                        self.log("info", "(先に作っている本題が間に合わないので、今作る)")
                    except asyncio.CancelledError:
                        raise
                    except Exception as e:  # noqa: BLE001
                        self.log("info", f"(先に作った本題が使えない: {e})")
                    if not pre.done():
                        pre.cancel()
                    self._topic_pre = None
                self.step = 2
                if text:
                    await self.say_exact(text)
                else:
                    await self.create_response(TOPIC_OPENING)
                return
            # 店長の言葉 (文字起こし) を待つ (返事を作る前に、相づちだけか・質問かを見る)
            end = time.monotonic() + 2.0
            while self.robot_text_ts < self.committed_ts and time.monotonic() < end:
                await asyncio.sleep(0.1)
            said = self.robot_text if self.robot_text_ts >= self.committed_ts else ""
            if said and (BACKCHANNEL.match(said) or fragment(said)):
                return                                   # 店長の相づち・細切れの音: 返事はしない
            if self.leaving and not QUESTION.search(said):
                self.log("info", "(部長は帰るところなので、見送りには返事をしない)")
                return
            if self.agreed and self.knobs.get("questions_only_after_agree") and not QUESTION.search(said):
                self.log("info", "(納得した後なので、質問でなければ黙って聞いている)")
                return
            if random.random() < self.knobs["skip"]:
                self.log("info", "(部長は黙って考えている)")
                return
            await self.create_response()
        except asyncio.CancelledError:
            pass

    WANDER_LINES = ["ちょっとこっちも見てみようか。", "ついでにこっちも見ておこうかな。", "ちょっと歩きながら話そうか。",
                    "こっち側からはどう見えるかな。", "あっちの棚の方も見てみるよ。"]
    # 行き先の名前を入れた言い方 ({p} = 場所)。店長が案内・説明しやすいように
    WANDER_PLACE_LINES = ["ちょっと{p}の方も見てみようか。", "{p}からはどう見えるのかな。", "{p}の辺りも確認しておきたいな。",
                          "ついでに{p}も見ておこう。", "{p}まで行ってみるよ。"]

    WANDER_QUIET_S = 3.0          # 歩き出すのは、二人とも (店長の声・部長の声・返事の生成) これだけ黙った後
    WANDER_QUIET_AFTER_Q_S = 8.0  # 部長が質問して店長がまだ答えていない時は長めに待つ (店長の返事は数秒かかる)
    WANDER_MAX_WAIT_S = 45.0
    WANDER_RETRY_S = 10.0

    def wander_quiet_ok(self, now=None):
        """自分から歩き出してよいほど静かか (二人とも話していない・返事を作っていない・返事を頼む直前でもない)。"""
        now = time.monotonic() if now is None else now
        if self.response_active or self.robot_talking or now < self.boss_audio_end:
            return False
        if self.pending is not None and not self.pending.done():      # 店長の話の後、返事を頼もうとしている
            return False
        last_robot = max(self.robot_voice_ts, self.committed_ts, self.robot_text_ts)
        need = self.WANDER_QUIET_S
        if self.boss_audio_end > last_robot and QUESTION.search(self.boss_last or ""):
            need = self.WANDER_QUIET_AFTER_Q_S
        return now - max(last_robot, self.boss_audio_end, self.resp_event_ts) >= need

    async def _wait_wander_quiet(self):
        end = time.monotonic() + self.WANDER_MAX_WAIT_S
        while time.monotonic() < end:
            if self.wander_quiet_ok():
                return True
            await asyncio.sleep(0.25)
        return False

    async def wander_loop(self):
        """店長がちゃんとついて来るかのテスト (styles.json の auto_walk_s): 冒頭の後、だいたい auto_walk_s 秒ごとに、
        今いる所から 2m 以上離れた場所へ自分から歩く (AI の判断に任せると、ほとんど歩かない)。
        話している最中は避け、歩き出す時は短く一言 (店長にも分かるように)。"""
        every = self.knobs["auto_walk_s"]
        await asyncio.sleep(max(25.0, every))
        last = None
        while True:
            # ★ 2026-10-10 以前は 30 秒待っても話が続いていれば、そのまま歩き出して一言を言った (20261010_004621 の 2:11・4:12:
            #   店長が話している最中・話し終えた直後に「ついでにこっちも見ておこうかな」)。二人とも WANDER_QUIET_S 秒以上
            #   黙っている時だけ歩き出す。WANDER_MAX_WAIT_S 秒待っても静かにならなければ、この回は見送って少し後にまた待つ
            if not await self._wait_wander_quiet():
                self.record_event("info", {"type": "wander_postponed", "elapsed": round(self.elapsed(), 1)})
                log_print("[ai-boss] (ついて来るかのテスト: 話が続いているので見送り)")
                await asyncio.sleep(self.WANDER_RETRY_S)
                continue
            b = self.sim.boss()
            if b and self.mover.mode in ("idle", "near") and not self.leaving:
                far = [k for k, (x, y, _) in PLACES.items() if k != last and math.hypot(x - b[0], y - b[1]) > 2.0]
                if far:
                    last = random.choice(far)
                    self.log("info", f"(ついて来るかのテスト: 部長が自分から {last} へ歩く)")
                    self.mover.walk_to(last)
                    line = (random.choice(self.WANDER_PLACE_LINES).format(p=last) if random.random() < 0.6
                            else random.choice(self.WANDER_LINES))
                    await self.say_exact(line)
            await asyncio.sleep(every * random.uniform(0.8, 1.2))

    # ─── 身振り ───
    def do_gesture(self, g, auto=False, why=""):
        """部長の身振りを一つ (sim へ送り、会話の記録に「部長の動き: 身振り: …」を残す)。AI の道具と自動の身振りの共通の口。
        記録の文は道具の時と同じ (analyze_run.py が「身振り」で始まる move を数える)。自動かどうかは events の方にだけ残す。"""
        self.sim.gesture(g)
        # 記録にも残す (採点で「部長の身振りに店長が反応したか (Q7)」を見られるように。2026-10-08 記録が無いと言われた)
        self.log("move", "身振り: " + GEST_NAMES.get(g, g))
        now = time.monotonic()
        self.last_gesture_ts = now
        if auto:
            self.auto_gestures["total"] += 1
            self.auto_gestures[g] = self.auto_gestures.get(g, 0) + 1
            self.record_event("info", {"type": "auto_gesture", "name": g, "why": why})
        else:
            self.last_tool_gesture_ts = now

    def _auto_gesture_ok(self, g, plan=False):
        """自動の身振りをしてよいか。歩いている間・前の身振りから auto_gesture_gap_s 秒以内・上限に達した・
        AI が直前に道具で身振りをした時はしない。帰り際の手を振るのは 1 回だけ、上限の外 (間は 4 秒でよい)。
        plan=True (発言が届いた時の下見) は、すぐ変わること (歩いている・間) を見ない (振る時にもう一度見る)。"""
        k = self.knobs
        if not k.get("auto_gesture") or self.t0 is None or self.elapsed() >= self.args.duration:
            return False
        now = time.monotonic()
        if not plan:
            if self.mover.mode in ("walk", "follow", "near"):    # 歩いている (ついて行く・そばへ戻るを含む) 間は振らない
                return False
            if now - self.last_tool_gesture_ts < 6.0:              # AI が道具で身振りをしたばかり: 重ねない
                return False
        if g == "wave":
            return self.auto_gestures.get("wave", 0) < 1 and (plan or now - self.last_gesture_ts >= 4.0)
        if self.leaving:                                       # 帰ると言った後は手を振る以外しない
            return False
        if self.auto_gestures["total"] - self.auto_gestures.get("wave", 0) >= k["auto_gesture_max"]:
            return False
        if g == "open" and self.auto_gestures.get("open", 0) >= k["auto_open_max"]:
            return False
        return plan or now - self.last_gesture_ts >= k["auto_gesture_gap_s"]

    def _pick_auto_gesture(self, text):
        """部長自身の発言から、合う身振りを一つ (無ければ None)。帰り際 > 迷い出し > 受け止め (冒頭) > 自分の案を推す > 受け止め。"""
        t = (text or "").strip()
        if not t:
            return None
        head = t[:12]
        if AUTO_WAVE.search(t):
            return "wave"
        if AUTO_THINK_HEAD.search(t):
            return "think"
        if AUTO_AGREE.search(head):
            return "agree"
        # 自分の案を推す: 納得した後・店長の案に乗った発言 (「それでいこう」等) では広げない
        if AUTO_OPEN.search(t) and not self.agreed and not AGREED.search(t) and \
                self.auto_gestures.get("open", 0) < self.knobs["auto_open_max"]:
            return "open"
        if AUTO_AGREE.search(t):
            return "agree"
        return None

    def auto_gesture_from_reply(self, text):
        """部長の発言 (output_audio_transcript.done) が届いた時: 合う身振りを、その発言の声の出だし (+0.3 秒) に合わせて振る。
        帰り際の手を振るのは、言い終わる 2 秒前ごろ (「じゃあ頼むよ」と言いながら)。"""
        if not self.knobs.get("auto_gesture"):
            return None
        g = self._pick_auto_gesture(text)
        if not g or not self._auto_gesture_ok(g, plan=True):
            return None
        if self.resp_had_tool and time.monotonic() - self.last_tool_gesture_ts < 15.0:
            return None                                        # この返事で AI がもう身振りをした
        now = time.monotonic()
        start = self.resp_audio_start if self.resp_audio_start is not None else now
        end = max(self.boss_audio_end, now)
        when = max(now, start + 0.3)
        if g == "wave":
            when = max(when, end - 2.0)
        until = end if end > when else when + 1.5            # 声がもう鳴り終わっている: すぐ (少しだけ待つ)
        if g != "wave":
            until = min(until, when + 3.0)                   # 出だしから 3 秒過ぎたら、もう言葉と合わないのでやめる
        return asyncio.ensure_future(self._auto_gesture_at(g, when, until, f"発言: {text[:30]}"))

    async def _auto_gesture_at(self, g, when, until, why):
        """when まで待って振る。その時に歩いている・間が足りない時は、発言の終わり (until) まで待ってみる。"""
        try:
            await asyncio.sleep(max(0.0, when - time.monotonic()))
            while True:
                if self._auto_gesture_ok(g):
                    log_print(f"[ai-boss] (自動の身振り: {g} — {why})")
                    self.do_gesture(g, auto=True, why=why)
                    return True
                if time.monotonic() >= until:
                    return False
                await asyncio.sleep(0.3)
        except asyncio.CancelledError:
            return False

    async def auto_gesture_loop(self):
        """店長が長く説明している (1 回の発話が think_listen_s 秒以上続いている) 間、時々 (1 回の発話に半分の確率・45 秒に
        1 回まで) 顎に手を当てて考え込む。人間の部長も、長い説明は考えながら聞く。"""
        while True:
            await asyncio.sleep(0.5)
            if not self.robot_talking:
                self._listen_turn_done = False
                continue
            now = time.monotonic()
            if (self._listen_turn_done or now - self.robot_talk_start < self.knobs["think_listen_s"]
                    or now - self.robot_voice_ts > 1.0 or now < self.boss_audio_end or self.response_active
                    or now - self.last_listen_think_ts < 45.0):
                continue
            self._listen_turn_done = True                      # この発話では一度だけ判定する
            if random.random() >= 0.5 or not self._auto_gesture_ok("think"):
                continue
            self.last_listen_think_ts = now
            log_print("[ai-boss] (自動の身振り: think — 店長の長い説明を聞きながら)")
            self.do_gesture("think", auto=True, why="店長の長い説明を聞きながら")

    async def initiative_loop(self):
        """二人とも長く黙っていたら、部長から一言 (人間の部長も沈黙が続けば何か言う)。"""
        while True:
            await asyncio.sleep(0.5)
            if self.step < 2 or self.response_active or self.robot_talking:
                continue
            now = time.monotonic()
            need = self.knobs["initiative_s"]
            if QUESTION.search(self.boss_last or ""):
                need = max(need, 20.0)      # 部長が質問した後は、店長が答えるのを長めに待つ
            if self.mover.robot_moving():
                self._robot_moved_ts = now   # 店長が歩いている・向き直っている間は待つ (返事を作っている最中のことが多い)
            quiet_since = max(self.last_activity, self.boss_audio_end, self.robot_voice_ts,
                              getattr(self, "_robot_moved_ts", 0.0))
            if now < self.boss_audio_end or now - quiet_since < need or self.leaving:
                continue
            self.log("info", f"({self.knobs['initiative_s']:.0f} 秒ほど沈黙が続いたので部長から一言)")
            await self.create_response("しばらく二人とも黙っています。部長として自然に一言どうぞ (話を進める・質問する・感想を言う、など。短く)。")

    # ★ 2026-10-10 LM Studio が固まった時、response.done が 120 秒来ず response_active が立ったままで、沈黙で一言
    #   (initiative_loop) も途中の話題も出ず約 100 秒黙った。返事の頼み・音・文字が WATCHDOG_S 秒届かなければ下ろす。
    #   既定はローカル版の生成の締め切り (AI_BOSS_LLM_TIMEOUT_S、既定 20 秒) + 合成の余裕 (AI_BOSS_TTS_MARGIN_S、既定 12 秒)。
    #   ローカル版は返事の始め (response.created) と生成の終わり (response.local_progress) にも知らせるので、
    #   見張りが数えるのは「生成だけ」「合成だけ」の長さ (以前は生成 + 合成の合計が 30 秒を越えると、見張りが話題を
    #   「言えなかった」と書いた後に、その返事が鳴った)
    WATCHDOG_S = float(os.environ.get("AI_BOSS_RESPONSE_WATCHDOG_S")
                       or float(os.environ.get("AI_BOSS_LLM_TIMEOUT_S", "20")) + float(os.environ.get("AI_BOSS_TTS_MARGIN_S", "12")))

    async def response_watchdog(self):
        while True:
            await asyncio.sleep(1.0)
            if not self.response_active:
                continue
            now = time.monotonic()
            quiet = now - max(self.resp_event_ts, self.boss_audio_end)
            if quiet >= self.WATCHDOG_S:
                self.log("info", f"(部長の返事が {quiet:.0f} 秒届かないので、返事待ちをやめる)")
                self.response_active = False
                self._await_seq = None
                if self.topic_pending:
                    self._topic_failed(f"{quiet:.0f} 秒届かなかった")
                self.last_activity = max(self.last_activity, now)

    def record_event(self, direction, m):
        """Realtime とのやりとりを全部残す (音声の中身は wav に録っているので、ここでは長さだけ)。"""
        e = dict(m)
        for k in ("delta", "audio"):
            if isinstance(e.get(k), str) and len(e[k]) > 200:
                e[k] = f"<base64 {len(e[k])} 文字>"
        if direction == "send" and e.get("type") == "session.update":
            e = json.loads(json.dumps(e))
        self.events.write(json.dumps({"wall": round(time.time(), 3), "elapsed": round(self.elapsed(), 3),
                                      "dir": direction, "event": e}, ensure_ascii=False) + "\n")

    async def position_loop(self):
        """店長と部長の位置・向きを 1 秒に 5 回記録する。"""
        while True:
            r, b = self.sim.robot(), self.sim.boss()
            now = time.monotonic()
            f = lambda v: "" if v is None else f"{v:.3f}"   # noqa: E731
            self.positions.write(",".join([
                f"{time.time():.3f}", f"{self.elapsed():.2f}",
                f(r[0] if r else None), f(r[1] if r else None), f(math.degrees(r[2]) if r else None),
                f(b[0] if b else None), f(b[1] if b else None), f(math.degrees(b[2]) if b else None),
                self.mover.mode, str(int(now < self.boss_audio_end)), str(int(self.robot_talking))]) + "\n")
            self.positions.flush()
            self.events.flush()
            await asyncio.sleep(0.2)

    async def status_loop(self):
        """ターミナル4 (watch_boss.sh) 用: 今の部長の様子を 0.5 秒ごとに logs/ai_boss_status.json へ。"""
        path = HERE / "logs" / "ai_boss_status.json"
        while True:
            r, b = self.sim.robot(), self.sim.boss()
            now = time.monotonic()
            st = {"elapsed": round(self.elapsed(), 1), "duration": self.args.duration, "style": self.style,
                  "speaking": now < self.boss_audio_end, "robot_talking": self.robot_talking,
                  "thinking": self.response_active and now >= self.boss_audio_end,
                  "move": self.mover.mode, "target": self.mover.target,
                  "robot": [round(r[0], 2), round(r[1], 2)] if r else None,
                  "boss": [round(b[0], 2), round(b[1], 2)] if b else None,
                  "dist": round(math.hypot(r[0] - b[0], r[1] - b[1]), 2) if r and b else None,
                  "opening_step": self.step, "log": self.txt.name, "updated": time.time(), "running": True}
            tmp = path.with_suffix(".tmp")
            tmp.write_text(json.dumps(st, ensure_ascii=False), encoding="utf-8")
            tmp.replace(path)
            await asyncio.sleep(0.5)

    async def recv_loop(self):
        async for raw in self.ws:
            m = json.loads(raw)
            self.record_event("recv", m)
            tp = m.get("type", "")
            if tp.startswith("response."):
                self.resp_event_ts = time.monotonic()
            if tp == "input_audio_buffer.speech_started":
                if not self.robot_talking:
                    self.robot_talk_start = time.monotonic()     # 店長の 1 回の発話の始まり (auto_gesture_loop 用)
                self.robot_talking = True
                if self.pending:
                    self.pending.cancel()
            elif tp == "input_audio_buffer.committed":
                self.robot_talking = False
                if time.monotonic() < self.boss_audio_end - 0.3:
                    continue      # 部長が話している最中の店長の相づち等: 返事はしない (部長は話を続ける)
                if self.t0 is not None:
                    self.committed_ts = time.monotonic()
                    self.pending = asyncio.ensure_future(self.reply_when_quiet())
            elif tp == "conversation.item.input_audio_transcription.completed":
                t = (m.get("transcript") or "").strip()
                if t:
                    self.log("robot", t)
                    self.robot_text, self.robot_text_ts = t, time.monotonic()
                    if GUIDE.search(t) and self.mover.mode == "idle":     # 「ご案内します」「こちらへ」: ついて行く
                        self.mover.follow()
            elif tp == "response.output_audio.delta":
                if self.resp_audio_start is None:              # この返事の声が鳴り始める時刻 (前の声の後に続けて鳴る)
                    self.resp_audio_start = max(time.monotonic(), self.boss_audio_end)
                self.resp_had_audio = True
                self.play(base64.b64decode(m["delta"]))
            elif tp == "response.created":
                # ★ 2026-10-10 返事が始まった (Realtime もローカル版も): 頼みの番号と返事の id を結ぶ。この返事の声の出だし等を新しく
                self._seq_of(m)
                self.response_active = True
                self.resp_had_audio = self.resp_had_tool = False
                self.resp_audio_start = None
            elif tp == "response.output_audio_transcript.done":
                t = (m.get("transcript") or "").strip()
                if t:
                    exact = t in self._exact_lines
                    self._exact_lines.discard(t)
                    self._resp_exact = exact
                    if not exact and not m.get("local_fallback"):
                        self._topic_voiced(self._seq_of(m))    # ★ 2026-10-10 話題は言った時に記録 (発言の直前の行。その頼みの返事だけ)
                    self.log("boss", t)
                    self.boss_last = t
                    if AGREED.search(t):
                        self.agreed = True
                    if FAREWELL.search(t):
                        self.leaving = True
                    self.auto_gesture_from_reply(t)            # ★ 2026-10-10 発言に合わせた自動の身振り
            elif tp == "response.function_call_arguments.done":
                self.resp_had_tool = True
                await self.run_tool(m.get("name"), m.get("arguments") or "{}", m.get("call_id"))
            elif tp == "response.done":
                seq = self._seq_of(m)
                aw = getattr(self, "_await_seq", None)
                if seq is not None and aw is not None and seq < aw:
                    # ★ 2026-10-10 前の頼みの返事 (見張りが下ろした後に届いた等) が終わった。後の頼み (決まった台詞の順番待ち等)
                    #   はまだなので、返事待ちは下ろさない。話題・道具だけの一言添えも、この返事のことではない
                    self.last_activity = max(self.last_activity, time.monotonic())
                    if self._topic_matches(seq) and self.topic_pending.get("seq") == seq:
                        self._topic_failed("", rearm=True)
                    continue
                self._await_seq = None
                self.response_active = False
                self.last_activity = max(self.last_activity, time.monotonic())
                was_exact, self._resp_exact = self._resp_exact, False
                was_exact = was_exact or ((m.get("response") or {}).get("metadata") or {}).get("exact") == "1"
                tool_only = self.resp_had_tool and not self.resp_had_audio
                if self._topic_matches(seq) and not was_exact:
                    st = ((m.get("response") or {}).get("status") or "completed")
                    if tool_only:                        # 道具だけで黙った: 次の一言にその話題を入れ直す (失敗とは書かない)
                        self._topic_failed("", rearm=True)
                    else:
                        self._topic_failed("繋ぎの一言だけだった" if self.resp_had_audio else
                                           f"作れなかった ({st})" if st != "completed" else "空だった")
                if tool_only:
                    await self.create_response()      # 道具だけで黙った: 一言添える
            elif tp == "error":
                err = m.get("error") or {}
                if err.get("code") != "response_cancel_not_active":
                    log_print(f"[ai-boss] ERR: {err}")
                eid = str(err.get("event_id") or "")
                rseq = int(eid[len("boss_req_"):]) if eid.startswith("boss_req_") and eid[9:].isdigit() else None
                if err.get("code") == "conversation_already_has_active_response":
                    # ★ 2026-10-10 話題を入れた頼みが断られた (前の返事の最中): その話題は出ていない。どの頼みかは event_id で見る
                    #   (無ければ以前どおり、3 秒以内に頼んだ話題の頼み)。返事待ちは前の返事の response.done が下ろす
                    if self.topic_pending and (self.topic_pending.get("seq") == rseq if rseq is not None
                                               else time.monotonic() - self.topic_pending["sent"] < 3.0):
                        self._topic_failed("前の返事の最中で断られた")
                    if rseq is None or rseq == getattr(self, "_await_seq", None):
                        self._await_seq = None
                else:
                    self.response_active = False
                    self._await_seq = None

    async def run_tool(self, name, args, call_id):
        try:
            a = json.loads(args)
        except json.JSONDecodeError:
            a = {}
        if name == "walk_to":
            out = self.mover.walk_to(a.get("place", ""))
        elif name == "follow_store_manager":
            out = self.mover.follow()
        elif name == "come_to_store_manager":
            out = self.mover.come_near()
        elif name == "gesture":
            self.do_gesture(a.get("name", ""))
            out = "ok"
        else:
            out = "unknown"
        await self.send(({"type": "conversation.item.create", "item": {
            "type": "function_call_output", "call_id": call_id, "output": out}}))

    async def run(self):
        for _ in range(50):
            if self.sim.robot() and self.sim.boss():
                break
            await asyncio.sleep(0.2)
        else:
            raise SystemExit("[ai-boss] シミュレータの位置情報が届きません (ZMQ 5560/5564)。sim は動いていますか")
        r, b = self.sim.robot(), self.sim.boss()
        model = (f"{self.args.llm_model} (ローカル)  声=VOICEVOX {self.args.tts_speaker}" if self.args.engine == "local"
                 else f"{self.args.model}  声={self.args.voice}")
        log_print(f"[ai-boss] 店長=({r[0]:.2f},{r[1]:.2f})  部長=({b[0]:.2f},{b[1]:.2f})  タイプ={self.style}  モデル={model}")
        self.start_audio()
        await self.connect()
        log_print("[ai-boss] " + ("ローカル版 (LM Studio + faster-whisper + VOICEVOX) で始めます"
                                  if self.args.engine == "local" else "Realtime に接続しました"))
        tasks = [asyncio.ensure_future(self.recv_loop()), asyncio.ensure_future(self.mic_loop()),
                 asyncio.ensure_future(self.status_loop()), asyncio.ensure_future(self.position_loop()),
                 asyncio.ensure_future(self.response_watchdog())]
        if math.hypot(r[0] - b[0], r[1] - b[1]) > 2.2:       # 離れていれば、まず店長の前まで歩く
            self.mover.come_near()
            for _ in range(150):
                await asyncio.sleep(0.2)
                if self.mover.mode == "idle":
                    break
        await asyncio.sleep(self.args.start_delay)
        self.t0 = time.monotonic()
        self.log("info", f"開始 (タイプ {self.style}、{self.args.duration:.0f} 秒)")
        if self.scenario:
            sc = self.scenario
            self.log("info", f"この回の状況: 根拠={sc['angle']['id']} / 調子={sc.get('mood', {}).get('id')} / 話題="
                     + "・".join(f"{t['id']}({t['at']}秒〜)" for t in sc["topics"])
                     + f" / 締め方={sc['ending']['id']}")
        await self.say_exact(LINE1)
        tasks.append(asyncio.ensure_future(self.initiative_loop()))
        if self.knobs["auto_walk_s"] > 0:
            tasks.append(asyncio.ensure_future(self.wander_loop()))
        if self.knobs["auto_gesture"]:
            tasks.append(asyncio.ensure_future(self.auto_gesture_loop()))
        # 会話の記録 (採点の AI が読む) には書かない。画面と events だけ
        log_print("[ai-boss] 部長の自動の身振り: " + (f"あり ({self.knobs['auto_gesture_gap_s']:.0f} 秒以上あけて最大 "
                                                  f"{self.knobs['auto_gesture_max']} 回)" if self.knobs["auto_gesture"] else "なし"))
        self.record_event("info", {"type": "auto_gesture_config",
                                   **{k: v for k, v in self.knobs.items() if k.startswith(("auto_gesture", "auto_open", "think_"))}})
        try:
            await asyncio.wait_for(asyncio.gather(*tasks), timeout=self.args.duration)
        except asyncio.TimeoutError:
            pass
        self.log("info", "終了 (時間)")
        self.sim.stop()
        for t in tasks:
            t.cancel()
        for p in (self.player, self.recorder):
            try:
                p.kill()
            except Exception:  # noqa: BLE001
                pass
        await self.ws.close()
        try:
            p = HERE / "logs" / "ai_boss_status.json"
            st = json.loads(p.read_text(encoding="utf-8"))
            st["running"] = False
            p.write_text(json.dumps(st, ensure_ascii=False), encoding="utf-8")
        except Exception:  # noqa: BLE001
            pass
        self.record_event("info", {"type": "summary", "audio_appends_sent": getattr(self, "_appends", 0),
                                   "auto_gestures": dict(self.auto_gestures),
                                   **({"engine": "local", "local_stats": self.ws.stats, "llm_model": self.ws.llm_model}
                                      if self.args.engine == "local" else {})})
        for fh in (self.events, self.positions, self.txt, self.jsonl):
            try:
                fh.close()
            except Exception:  # noqa: BLE001
                pass
        log_print(f"[ai-boss] 記録: {self.txt.name}")


def load_key(config):
    for p in (config, Path(config).with_name("config.local.yaml")):
        try:
            k = (yaml.safe_load(open(p, encoding="utf-8")) or {}).get("openai", {}).get("api_key")
            if k:
                return k
        except OSError:
            continue
    return os.environ.get("OPENAI_API_KEY", "")


def main():
    ap = argparse.ArgumentParser(description="AI 部長 (端末3 のテスト相手。端末3 とは別のプロセス)")
    ap.add_argument("--style", default="standard", choices=list(STYLES))
    ap.add_argument("--list-styles", action="store_true", help="タイプの説明を出して終わる")
    ap.add_argument("--duration", type=float, default=300.0, help="最初の一言からの秒数 (既定 300 = 5 分)")
    ap.add_argument("--model", default="gpt-realtime-2.1")
    # ★ 2026-10-09: 既定が openai だったので、ローカル版の判定に漏れた自作PC で、部長が黙って OpenAI Realtime のまま
    #   14 試合回り、API の残高が予想より早く尽きた。どちらで動かすかは必ず明示させる (未指定なら始めない)。
    ap.add_argument("--engine", choices=["openai", "local"], default=os.environ.get("AI_BOSS_ENGINE") or None,
                    help="openai = Realtime (API 代がかかる) / local = LM Studio + faster-whisper + VOICEVOX (API 代なし)。"
                         "必須 (--engine か AI_BOSS_ENGINE で指定)")
    ap.add_argument("--llm-url", default=os.environ.get("AI_BOSS_LLM_URL", "http://127.0.0.1:1234/v1"))
    ap.add_argument("--llm-model", default=os.environ.get("AI_BOSS_LLM_MODEL", "auto"),
                    help="LM Studio のモデル名。auto = 読み込み済みのモデルを自動で選ぶ (既定)")
    ap.add_argument("--stt-url", default=os.environ.get("AI_BOSS_STT_URL", "http://127.0.0.1:8771"))
    ap.add_argument("--tts-url", default=os.environ.get("AI_BOSS_TTS_URL", "http://127.0.0.1:50021"))
    ap.add_argument("--tts-speaker", type=int, default=int(os.environ.get("AI_BOSS_TTS_SPEAKER", "13")),
                    help="VOICEVOX の話者 ID (既定 13 = 青山龍星 ノーマル。53 = 麒ヶ島宗麟、11 = 玄野武宏)")
    ap.add_argument("--tts-speed", type=float, default=float(os.environ.get("AI_BOSS_TTS_SPEED", "1.1")))
    ap.add_argument("--voice", default="ash", help="部長の声 (Realtime の声。既定 ash)")
    ap.add_argument("--host", default="127.0.0.1", help="sim の PC")
    ap.add_argument("--start-delay", type=float, default=2.0, help="店長の前に着いてから最初の一言までの秒数")
    ap.add_argument("--reply-gap", type=float, default=0.9, help="店長が話し終えてから部長が返事を始めるまでの最短の間 [秒]")
    ap.add_argument("--silence-ms", type=int, default=900, help="店長の話の区切りとみなす無音 [ms]")
    ap.add_argument("--initiative-s", type=float, default=None, help="二人とも黙った時に部長から話すまでの秒数 (タイプの既定を上書き)")
    ap.add_argument("--config", default=str(Path(os.environ.get("T3_DIR") or Path.home() / "dslc8/robot") / "configs/config.yaml"),
                    help="API キーを読む config.yaml (読むだけ)")
    ap.add_argument("--boss-sink", default="ai_boss_to_robot")
    ap.add_argument("--robot-sink", default="robot_to_ai_boss")
    ap.add_argument("--seed", type=int, default=None)
    ap.add_argument("--scenario", default=os.environ.get("AI_BOSS_SCENARIO", "random"), choices=["random", "none"],
                    help="この回の状況 (scenarios.json) をランダムに選ぶ / 使わない")
    ap.add_argument("--run-dir", default=None, help="この試合の記録フォルダ (操作画面が指定する)")
    args = ap.parse_args()
    if args.list_styles:
        for k, v in STYLES.items():
            print(f"{k} ({v['label']}): {v['prompt']}\n")
        return 0
    if args.seed is not None:
        random.seed(args.seed)
    if not args.engine:
        print("[ai-boss] 部長の動かし方が決まっていません。--engine local (API 代なし) か --engine openai "
              "(Realtime、API 代がかかる) を指定してください (環境変数 AI_BOSS_ENGINE でも可)", file=sys.stderr)
        return 2
    log_print(f"[ai-boss] 部長の動かし方: {'ローカル版 (API 代なし)' if args.engine == 'local' else 'OpenAI Realtime (API 代がかかる)'}")
    args.api_key = load_key(args.config)
    if not args.api_key and args.engine != "local":
        raise SystemExit("[ai-boss] API キーがありません (--config か OPENAI_API_KEY)")
    asyncio.run(Boss(args).run())
    return 0


if __name__ == "__main__":
    sys.exit(main())
