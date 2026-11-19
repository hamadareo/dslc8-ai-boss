#!/usr/bin/env python3
"""ターミナル4 (テスト専用): AI 部長の操作画面。GPUサーバー で動かし、ブラウザから使う (terminal4.sh が起動する)。

  ・部長の性格パターン (styles.json) を選んで開始 / 停止
  ・5 分タイマー (AI 部長の回は自動で開始。人が部長役の時も手動で使える)
  ・バックスペース = シミュレータのシステムリセット (ビューアで Backspace を押すのと同じ信号を送る)
  ・部長の様子 (声・動き・位置) と会話をその場で表示

音声: AI 部長の回の間だけ、PipeWire の既定の入出力を仮想デバイスにする (端末3 の声 ↔ AI 部長)。
回が終われば既定をヘッドセットに戻す。端末3 のコード・起動方法は変えない。
"""
import argparse
import csv
import hashlib
import json
import re
import shutil
import wave
import os
import signal
import socket
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
LOGS = HERE / "logs"
PY = os.environ.get("AI_BOSS_PY") or str(Path.home() / "dslc8/robot/.venv/bin/python")


def practice_mode():
    """★ 2026-10-13 計画 1: 練習モード (AI_BOSS_PRACTICE=1)。記録は runs_practice/、採点 (OpenAI) はしない、この画面が起動する端末3 は
    VOICE_BRAIN=local (端末3 のローカルの頭・耳・声。料金ゼロ)。本物の試合の記録・料金の集計には一切書かない。"""
    return os.environ.get("AI_BOSS_PRACTICE", "").strip().lower() in ("1", "on", "true")


RUNS = HERE / (os.environ.get("AI_BOSS_RUNS_DIR") or ("runs_practice" if practice_mode() else "runs"))
IMPROVE = HERE / "improvements"
T3_DIR = Path(os.environ.get("T3_DIR") or Path.home() / "dslc8/robot")
T3_MOTION_CHECK = ("namaste", "arms_open", "hand_on_chest", "chin_stroke_ponder", "sweep_palm_display")


def t3_missing_motions(t3_dir=None):
    """端末3 の置き場に無い身振りの動作データの名前 (★ 2026-10-13: GPUサーバー の sparse clone に data/ が無く、10/12 の 2 試合で身振り 16 回が全部失敗)。"""
    t3 = Path(t3_dir or T3_DIR)
    if not (t3 / "src" / "mjlab_ctrl" / "live_dialogue.py").exists():
        return []                                  # 端末3 の置き場でない (手元テストの偽の置き場など) なら見ない
    d = t3 / "data" / "motions"
    return [n for n in T3_MOTION_CHECK if not (d / n / "sample_1.npz").exists()]
TESTER_PY = str(HERE / ".venv/bin/python") if (HERE / ".venv/bin/python").exists() else None   # 録画用 (mujoco・ffmpeg)
VIDEO_VIEWS = ["ego", "boss", "overview", "follow"]
VOICES = ["ash", "echo", "ballad", "verse", "sage", "cedar", "alloy", "coral", "marin", "shimmer"]
os.environ.setdefault("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}")

# ★ 2026-10-10 試合ごとに端末3 に渡す環境変数 (run_series.py の --t3-env / --ab。例: VOICE_LULL_PLAYFUL=0 と既定の A/B)。
#   シェルは通さず Popen の env に足すだけ。★ 2026-10-10 (レビュー) 名前は下の T3_ENV_ALLOW (A/B で比べてよいと分かっている
#   端末3 の設定) だけにし、値も名前ごとに確かめる。以前は接頭辞 (VOICE_ / MJLAB_ 等) だけで決めていて、モデル
#   (VOICE_REALTIME_MODEL 等)・料金が増える物・送り先 (MJLAB_HOST / IFACE / DOMAIN_ID / BIND)・音声の機器・出力先まで渡せた。
#   また re.match + 「$」は最後の改行も通していた (今は fullmatch)。run_series.py もこの clean_t3_env を使う
T3_ENV_KEY = re.compile(r"[A-Z][A-Z0-9_]{0,63}")
T3_AB_SERIES = re.compile(r"[A-Za-z0-9_\-]{1,40}")
FEATURES = ["t3_env", "matchstop_no_analysis", "run_state"] + (["practice"] if practice_mode() else [])   # run_series.py が操作画面の版を確かめる
# 0/1 の切り替え (端末3 の src/mjlab_ctrl/live_dialogue.py・voice_dialogue.py が os.environ から読む物のうち、会話・動きの
#   ふるまいだけを変える物)。入れていない物: モデル (VOICE_REALTIME_MODEL / VOICE_TRANSCRIBE_MODEL / VOICE_TTS_HEDGE_MODEL)、
#   料金が増える物 (VOICE_TTS_HEDGE_S / VOICE_TTS_STREAM = 読み上げを 2 つのモデルに頼む、VOICE_SPECULATIVE_TTS、
#   VOICE_BREVITY = 返事を短くする指示、VOICE_PRONUNCIATION_IN_PROMPT)、音声の機器・つなぎ (VOICE_AUDIO_BACKEND /
#   VOICE_MIC_DEVICE / VOICE_SPEAKER_DEVICE / VOICE_PIPEWIRE_* / VOICE_NOISE_REDUCTION / VOICE_VAD_THRESHOLD)、重い処理
#   (VOICE_PERSON_YOLO)、調べ物用 (VOICE_DEBUG_AVOID)、場所の名前 (VOICE_START_WAYPOINT)、VOICE_ 以外の全部
_T3_ONOFF = ("0", "1")
T3_ENV_ALLOW = {
    **{k: {"choices": _T3_ONOFF} for k in (
        "VOICE_ACTIONS_WITH_AUDIO", "VOICE_AGREE_DETAIL_OK", "VOICE_ANNOUNCE_EXTRA", "VOICE_ARRIVAL_FOLLOWUP",
        "VOICE_BACKCHANNEL", "VOICE_BACKCHANNEL_BLEED_GUARD", "VOICE_BACKCHANNEL_EXTRA", "VOICE_BACKCHANNEL_GESTURE",
        "VOICE_BACKCHANNEL_RESUME", "VOICE_BARGE_IN", "VOICE_BLOCKED_RETARGET", "VOICE_DROP_INVENTED_PAST",
        "VOICE_FOLLOW_WALKAWAY", "VOICE_GARBAGE_FILTER", "VOICE_GESTURE_EXPIRE", "VOICE_GESTURE_POINT_AT", "VOICE_GO_AHEAD",
        "VOICE_GUARD_V2", "VOICE_INITIATIVE", "VOICE_INITIATIVE_DROP_HELD", "VOICE_LOCAL_GESTURES", "VOICE_LULL_HUMOR",
        "VOICE_PROACTIVE_GUIDE", "VOICE_REFUSAL_ANYWHERE", "VOICE_SELF_ECHO", "VOICE_SIM_BLUE_FALLBACK",
        "VOICE_STRIP_PREAMBLE", "VOICE_THINK_FILLER", "VOICE_TRACK_GUEST", "VOICE_TRIM_SILENCE", "VOICE_WALK_LEAD_V2",
        "VOICE_WALK_LOOKBACK", "VOICE_WALK_PREEMPT", "VOICE_WRAPUP_ACTIVE",
        "VOICE_BOSS_PLACE_NOTE", "VOICE_GUEST_CLIP_FIX", "VOICE_SPATIAL_V2",        # (10/10 に端末3 に足された切り替え)
        "VOICE_BC_QUESTION_ANSWER", "VOICE_BC_RESETS_INITIATIVE",                   # (10/10 batch26 の切り替え)
        "VOICE_ANNOUNCE_COMMIT", "VOICE_PLAYFUL_ACK_KEEPS", "VOICE_THINK_ASK_OPEN",  # (10/10 batch29 の切り替え)
        "VOICE_PLAYFUL_LATEST_ONLY", "VOICE_PLAYFUL_REAL_AGREEMENT", "VOICE_PLAYFUL_BRIDGE",
        "VOICE_SETTLED_ENDINGS", "VOICE_AIZUCHI_EE",
        "VOICE_PLAYFUL_WINDOW", "VOICE_PLAYFUL_AT_CLOSING",                        # (10/10 batch31 の切り替え)
        "VOICE_FAST_WALK", "VOICE_CLAIM_REPEAT", "VOICE_CLAIM_REPEAT_DROP",          # (10/10 夜: 速く歩く・繰り返し・部長の様子・
        "VOICE_BOSS_CUES", "VOICE_BOSS_GESTURE_VISION", "VOICE_CUE_GESTURE",        #  公式の対話の状態)。VOICE_COLLISION_REACT は
        "VOICE_WALKAWAY_ACK", "VOICE_SESSION_GATE", "VOICE_SESSION_STOP_WALK",      #  部長の本当の位置に由来するので入れない
        "VOICE_REPLY_OPENERS", "VOICE_FACE_ON_SPEECH", "VOICE_CUE_INSTANT",          # (10/13 計画 2 の切り替え。追いかけ 2 つは既定が切)
        "VOICE_CHASE", "VOICE_CHASE_WALKING", "VOICE_LOST_MOTION", "VOICE_BOSS_PLACE_HINT")},
    "VOICE_LULL_PLAYFUL": {"choices": ("0", "1", "drink", "dance", "high_five", "photo")},   # 0 = なし / お誘いの種類
    # 数の設定 (範囲は端末3 のコードが受け付ける範囲の中。料金にかかわる物は狭める)
    "VOICE_OPENING_SILENCE_S": {"min": 3, "max": 30},
    "VOICE_NO_GOTO_AFTER_S": {"min": 0, "max": 600},            # 0 = 無効
    "VOICE_UNFINISHED_HOLD_S": {"min": 0, "max": 3},
    "VOICE_ARRIVAL_EARLY_S": {"min": 0, "max": 5},
    "VOICE_PLAYFUL_MAX_ATTEMPTS": {"min": 1, "max": 3},
    "VOICE_PAUSE_CUE_S": {"min": 2, "max": 10},                 # 店長の質問の後の部長の沈黙を「迷い」とみる秒数
    "VOICE_KEEPOUT_DRIFT_M": {"min": 0.05, "max": 0.6},         # 丸テーブルの円の外に空ける余分 (0.05 = 前のまま)         # 遊び心のお願いを頼む回数の上限 (流すのは 1 回だけ)             # 着く何秒前に到着後の説明を頼むか (0 = 着いてから)
    "VOICE_PLAYFUL_MIN_ELAPSED_S": {"min": 0, "max": 290},
    "VOICE_WRAPUP_S": {"list": 2, "min": 30, "max": 600},       # 「225,270」= 締めの一言の秒数 1〜2 個
    "VOICE_TTS_SPEED": {"min": 0.8, "max": 1.6},                # 読み上げの速さ (端末3 は 0.7〜1.6)
    "VOICE_VAD_SILENCE_MS": {"min": 500, "max": 1500, "int": True},   # 発話の終わりとみなす無音 (端末3 は 300〜3000)
    # 1 回の返事の文字数の上限 (長いほど OpenAI の読み上げ・返事の料金が増えるので 200 まで。0 = 切り詰めなし も不可)
    "VOICE_MAX_REPLY_CHARS": {"min": 20, "max": 200, "int": True},
}
_T3_NUM = re.compile(r"-?\d{1,6}(?:\.\d{1,4})?")

# ★ 2026-10-10 (レビュー) 試合の見張り。部長が最初の一言の前に終わる (LM Studio に届かない・llm_pick.py が無い 等) と、
#   以前は端末3 が OpenAI に接続したまま動き続け、タイマーも始まらず試合が終わらなかった
#   (run_series.py は 9 分待って何も止めずに終わった)。今は部長が早く終わったら端末3 も止め、採点しない。
#   また、端末3 を起動してから FIRST_LINE_S 秒たっても部長が最初の一言を言わなければ、全部止める
#   (部長が頭のモデルを読み込み中と書いていれば、その分 (WARMUP_ALLOW_S) だけ長く待つ)
BOSS_FAILED_MARK = "[local] ⚠ 部長の失敗:"          # local_realtime.py の LocalRealtime.BOSS_FAILED_MARK と同じ文字
BOSS_WARMUP_MARK = "試合の前に読み込ませます"          # local_realtime.py の _warm_up の行 (頭のモデルの読み込みを待っている)
FIRST_LINE_S = float(os.environ.get("AI_BOSS_FIRST_LINE_S", "90"))
WARMUP_ALLOW_S = (float(os.environ.get("AI_BOSS_LLM_WARMUP_S", "120"))
                  + float(os.environ.get("AI_BOSS_LLM_WARMUP_EXTRA_S", "60")) + 15.0)
END_GRACE_S = 15.0       # 部長がタイマーの終わりのこの秒数以内に自分で終わったら、時間どおりの終わり (採点する)
# ★ 2026-10-10 「部長だけ停止」(/api/stop) は名前どおり部長だけを止め、この画面が起動した端末3 は残す (部長を始め直す・人が
#   部長役で続ける時のため)。ただ端末3 は OpenAI の Realtime に接続したまま (料金がかかる) で、以前は「試合を止める」を押すまで
#   いつまでも動き続けた。今は、部長も動かず・タイマーも止まっているまま T3_IDLE_STOP_S 秒たったら、端末3 を止めて試合を締める
#   (自動で締めた試合は採点しない = OpenAI を使わない。採点するなら試合を開いて「分析し直す」)。その間は画面に赤い帯と残り秒数
#   (/api/status の t3_idle_stop)。部長を始める (部長だけ開始)・タイマーを再開すると取り消し。0 = 部長を止めたらすぐ止める
T3_IDLE_STOP_S = max(0.0, float(os.environ.get("AI_BOSS_T3_IDLE_STOP_S", "60")))


def _t3_env_value(k, v):
    """T3_ENV_ALLOW の決まりで値を確かめる。だめなら ValueError (日本語の理由)。"""
    spec = T3_ENV_ALLOW[k]
    if "choices" in spec:
        if v not in spec["choices"]:
            raise ValueError(f"{k} の値 {v!r} は使えません ({' / '.join(spec['choices'])} のどれか)")
        return v
    parts = v.split(",") if spec.get("list") else [v]
    if not parts or len(parts) > spec.get("list", 1) or not all(_T3_NUM.fullmatch(p) for p in parts):
        raise ValueError(f"{k} の値 {v!r} は使えません (数{'をカンマ区切りで ' + str(spec['list']) + ' 個まで' if spec.get('list') else ''})")
    for p in parts:
        x = float(p)
        if spec.get("int") and "." in p:
            raise ValueError(f"{k} の値 {v!r} は整数で")
        if not spec["min"] <= x <= spec["max"]:
            raise ValueError(f"{k} の値 {v!r} は {spec['min']}〜{spec['max']} の範囲で")
    return v


def clean_t3_env(d):
    """端末3 に渡す環境変数 {名前: 値} を確かめて返す (空なら {})。だめなら ValueError (日本語の理由)。
    ★ 2026-10-10 名前は T3_ENV_ALLOW にある物だけ、値も名前ごとの決まりで確かめる (最後の改行なども通さない)。"""
    if d in (None, "", {}):
        return {}
    if not isinstance(d, dict) or len(d) > 16:
        raise ValueError("端末3 の環境変数は {名前: 値} の形で 16 個まで")
    out = {}
    for k, v in d.items():
        k = str(k)
        if isinstance(v, bool) or not isinstance(v, (str, int, float)):
            raise ValueError(f"{k} の値は文字か数字で")
        v = str(v)
        if not T3_ENV_KEY.fullmatch(k):
            raise ValueError(f"名前 {k!r} に使えない文字があります (大文字・数字・_ だけ)")
        if k not in T3_ENV_ALLOW:
            raise ValueError(f"{k} は渡せません。A/B で端末3 に渡せるのは、ふるまいだけを変えると分かっている設定 "
                             f"(web_panel.py の T3_ENV_ALLOW) だけです。モデル・料金・送り先・音声の機器・出力先にかかわる物は"
                             f"不可。使える名前: {', '.join(sorted(T3_ENV_ALLOW))}")
        out[k] = _t3_env_value(k, v)
    return out


def clean_match_cfg(cfg):
    """試合の設定の t3_env (端末3 に渡す環境変数) と ab ({series, arm: A/B, override}) を確かめた設定。だめなら ValueError。"""
    cfg = dict(cfg or {})
    env = clean_t3_env(cfg.get("t3_env"))
    if env:
        cfg["t3_env"] = env
    else:
        cfg.pop("t3_env", None)
    ab = cfg.get("ab")
    if ab:
        if not isinstance(ab, dict) or ab.get("arm") not in ("A", "B") or not T3_AB_SERIES.fullmatch(str(ab.get("series") or "")):
            raise ValueError("ab は {series: 英数字と - _ (40 字まで), arm: A か B, override: {名前: 値}} の形で")
        cfg["ab"] = {"series": str(ab["series"]), "arm": ab["arm"], "override": clean_t3_env(ab.get("override"))}
    else:
        cfg.pop("ab", None)
    return cfg


def sh(*cmd, timeout=5):
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout).stdout.strip()
    except Exception:  # noqa: BLE001
        return ""


def x_display_env():
    """録画の描画に使う画面 (DISPLAY) と、その認証 (XAUTHORITY)。この PC で自分の画面を探す
    (GPUサーバー = :1 + gdm/Xauthority、Ubuntu の Wayland = :0 + .mutter-Xwaylandauth.*)。AI_BOSS_DISPLAY で指定も可。"""
    import glob  # noqa: PLC0415
    uid = os.getuid()
    disp = os.environ.get("AI_BOSS_DISPLAY") or (os.environ.get("DISPLAY") if os.environ.get("WSL_DISTRO_NAME") else None)
    if not disp:
        mine = [p for p in sorted(glob.glob("/tmp/.X11-unix/X*")) if os.stat(p).st_uid == uid]
        disp = ":" + (mine[0] if mine else "/tmp/.X11-unix/X1").rsplit("X", 1)[1]
    auth = os.environ.get("AI_BOSS_XAUTHORITY") or next(
        (p for p in [f"/run/user/{uid}/gdm/Xauthority", *sorted(glob.glob(f"/run/user/{uid}/.mutter-Xwaylandauth.*")),
                     os.path.expanduser("~/.Xauthority")] if os.path.exists(p)), "")
    env = {"DISPLAY": disp, "XAUTHORITY": auth}
    if os.path.exists("/dev/dxg"):
        # WSL: Mesa の d3d12 は 1 枚ごとの待ちが大きい (影なしでも 0.15 秒)。CPU 描画 (llvmpipe) の方が速い (0.035 秒)。
        #   シミュレータの計算を邪魔しないよう、使うコア数は抑える
        env.update(GALLIUM_DRIVER=os.environ.get("AI_BOSS_GALLIUM", "llvmpipe"), LP_NUM_THREADS="4")
    return env


class SysMon:
    """GPU・CPU の使用率・温度・メモリを 2 秒ごとに測る (画面の上の表示と、試合中は runs/<回>/sys.csv に残す)。"""
    FIELDS = ["t", "gpu_util", "gpu_mem_used_mb", "gpu_mem_total_mb", "gpu_temp", "gpu_power_w",
              "cpu_util", "cpu_temp", "ram_used_mb", "ram_total_mb"]

    def __init__(self, panel):
        self.panel, self.last, self._prev = panel, {}, None
        threading.Thread(target=self._loop, daemon=True).start()

    def _gpu(self):
        out = sh("nvidia-smi", "--query-gpu=name,utilization.gpu,memory.used,memory.total,temperature.gpu,power.draw",
                 "--format=csv,noheader,nounits")
        if not out:
            return {}
        v = [x.strip() for x in out.splitlines()[0].split(",")]
        num = lambda x: float(x) if x.replace(".", "", 1).isdigit() else None  # noqa: E731
        return {"gpu_name": v[0], "gpu_util": num(v[1]), "gpu_mem_used_mb": num(v[2]), "gpu_mem_total_mb": num(v[3]),
                "gpu_temp": num(v[4]), "gpu_power_w": num(v[5]) if len(v) > 5 else None}

    def _gpu_procs(self):
        out = sh("nvidia-smi", "--query-compute-apps=pid,used_memory", "--format=csv,noheader,nounits")
        g = sh("nvidia-smi")   # 画面描画 (G) の分は query-compute-apps に出ないので表から読む
        rows = {}
        for line in g.splitlines():
            parts = line.strip("| ").split()
            if len(parts) >= 7 and parts[0].isdigit() and parts[3].isdigit() and parts[-1].endswith("MiB"):
                rows[int(parts[3])] = float(parts[-1][:-3])
        for line in out.splitlines():
            a = [x.strip() for x in line.split(",")]
            if len(a) == 2 and a[0].isdigit():
                rows[int(a[0])] = float(a[1])
        res = []
        for pid, mb in sorted(rows.items(), key=lambda kv: -kv[1]):
            if mb < 100:
                continue
            cmd = sh("ps", "-o", "user=,args=", "-p", str(pid))
            user, _, args = cmd.partition(" ")
            name = next((k for k in ("ego_camera", "llama-server", "stt_server", "mjlab_sim", "voice_dialogue")
                         if k in args), Path(args.split()[0]).name if args else str(pid))
            res.append({"pid": pid, "mb": mb, "user": user.strip(), "name": name})
        return res

    def _cpu(self):
        d = {}
        try:
            f = [int(x) for x in open("/proc/stat").readline().split()[1:]]
            idle, total = f[3] + f[4], sum(f)
            if self._prev:
                dt = total - self._prev[1]
                d["cpu_util"] = round(100 * (1 - (idle - self._prev[0]) / dt), 1) if dt else None
            self._prev = (idle, total)
            m = dict(l.split(":", 1) for l in open("/proc/meminfo"))
            tot = int(m["MemTotal"].split()[0]) / 1024
            d["ram_total_mb"], d["ram_used_mb"] = round(tot), round(tot - int(m["MemAvailable"].split()[0]) / 1024)
            d["cpu_cores"] = os.cpu_count()
        except Exception:  # noqa: BLE001
            pass
        temps = []
        for h in Path("/sys/class/hwmon").glob("hwmon*"):
            try:
                if (h / "name").read_text().strip() in ("coretemp", "k10temp", "zenpower"):
                    temps += [int(t.read_text()) / 1000 for t in h.glob("temp*_input")]
            except Exception:  # noqa: BLE001
                pass
        if temps:
            d["cpu_temp"] = max(temps)
        return d

    def _loop(self):
        n = 0
        while True:
            try:
                d = {"t": round(time.time(), 1), "me": os.environ.get("USER", ""), **self._gpu(), **self._cpu()}   # me: 他の利用者の GPU の使用を見分ける
                if n % 5 == 0 or "gpu_procs" not in self.last:
                    d["gpu_procs"] = self._gpu_procs()
                else:
                    d["gpu_procs"] = self.last.get("gpu_procs", [])
                self.last = d
                run = self.panel.run
                if run and "gpu_util" in d:
                    f = Path(run["dir"]) / "sys.csv"
                    new = not f.exists()
                    with open(f, "a", encoding="utf-8", newline="") as fh:
                        w = csv.DictWriter(fh, fieldnames=self.FIELDS, extrasaction="ignore")
                        if new:
                            w.writeheader()
                        w.writerow(d)
            except Exception as e:  # noqa: BLE001
                self.last = {"error": str(e)}
            n += 1
            time.sleep(2)


def load_styles():
    d = json.loads((HERE / "styles.json").read_text(encoding="utf-8"))
    return {k: v for k, v in d.items() if not k.startswith("_")}


class Panel:
    # ★ 2026-10-10 試合ごとの状態 (/api/run/<試合> の state)。running → closing (記録を締めている) → analyzing → done / failed、
    #   または skipped (採点しない: 止めた・部長の失敗 等)。run_series.py はこれで採点の終わりを待つ
    #   (以前は end_run が run を消してから analyzing を立てるまでの間に「待ち」を抜け、採点前に「採点できませんでした」で止まった)
    _state_lock = threading.Lock()
    STATE_KEEP = 200

    def __init__(self, sim_host):
        self.sim_host = sim_host
        self.lock = threading.Lock()
        self.proc = None
        self.session = None            # {"style", "log_hint", "started"}
        self.saved_defaults = None     # 回の前の既定 (sink, source)
        self.timer = {"duration": 300.0, "start": None, "acc": 0.0, "auto": False, "done": False}
        self.message = ""
        self.t3_proc = None            # この画面から起動した端末3 (voice_dialogue.py)
        self.t3_log = None
        self.t3_launch = None          # ★ 2026-10-10 最後に起動した端末3: {"run": 試合の名前, "env": 渡した環境変数, "at": 時刻}
        self.pending_boss = None       # 端末3 の準備ができたら始める部長の設定
        self.timer_pending = False     # 端末3 の準備ができたらタイマーを始める
        self.starting = False          # スタート直後 (リセットの後、端末3・部長を始めるまで)
        self.run = None                # 今の試合の記録 {"dir", "started", "recorders", ...}
        self.analyzing = None          # 分析中の試合 (★ 2026-10-10 記録を締めている間も。_set_state が決める)
        self.run_states = {}           # ★ 2026-10-10 試合の名前 → {"state", "at", "why", ...}
        self.t3_idle = None            # ★ 2026-10-10 部長を止めた後の端末3 の止め忘れの数え: {"run", "since", "deadline", "total_s"}
        self.improving = None          # 改善依頼書を作っている最中なら開始時刻
        sh("bash", str(HERE / "setup_audio.sh"), "up")
        try:     # 店長・部長の位置 (画面の見取り図用。sim の ZMQ を読むだけ)
            sys.path.insert(0, str(HERE))
            import ai_boss  # noqa: PLC0415
            self.sim = ai_boss.Sim(sim_host)
        except Exception:  # noqa: BLE001
            self.sim = None
        threading.Thread(target=self._watch, daemon=True).start()
        self.sysmon = SysMon(self)

    # ── 音声のつなぎ替え ───────────────────────────────────────────────
    def _to_ai_boss(self):
        sink, src = sh("pactl", "get-default-sink"), sh("pactl", "get-default-source")
        if "ai_boss" not in sink + src and "robot_to_ai_boss" not in sink:
            self.saved_defaults = (sink, src)
        sh("pactl", "set-default-sink", "robot_to_ai_boss")
        sh("pactl", "set-default-source", "ai_boss_mic")

    def _to_headset(self):
        sink, src = self.saved_defaults or (None, None)
        if not sink:
            # ★ 2026-10-10 もう AI 部長につないでいなければ何もしない (2 回目の呼び出しで、最初の alsa の機器に替えない)
            if "ai_boss" not in sh("pactl", "get-default-sink") + sh("pactl", "get-default-source"):
                self.saved_defaults = None
                return
            sink = next((l.split()[1] for l in sh("pactl", "list", "short", "sinks").splitlines()
                         if "alsa_output" in l), None)
            src = next((l.split()[1] for l in sh("pactl", "list", "short", "sources").splitlines()
                        if "alsa_input" in l and "monitor" not in l), None)
        if sink:
            sh("pactl", "set-default-sink", sink)
        if src:
            sh("pactl", "set-default-source", src)
        self.saved_defaults = None

    # ── 端末3 の状態 ──────────────────────────────────────────────────
    @staticmethod
    def t3_state():
        pids = sh("pgrep", "-f", "src/mjlab_ctrl/voice_dialogue.py").split()
        if not pids:
            return "未起動", False
        for p in pids:
            if sh("pgrep", "-P", p, "pw-record") or sh("pgrep", "-P", p, "arecord"):
                return "準備OK (マイクを開いています)", True
        return "起動中 (まだ話しかけられません)", False

    # ── 試合の記録 (runs/<日時>_<性格>/ に全部残す) ──────────────────────────────
    def event(self, kind, **kw):
        """操作画面での出来事を、今の試合の panel_events.jsonl へ (試合の外ならパネル全体のログへ)。"""
        rec = {"wall": round(time.time(), 3), "time": time.strftime("%H:%M:%S"), "kind": kind, **kw}
        path = (self.run["dir"] / "panel_events.jsonl") if self.run else (LOGS / "panel_events.jsonl")
        LOGS.mkdir(exist_ok=True)
        with open(path, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")

    @staticmethod
    def _md5(path):
        try:
            return hashlib.md5(Path(path).read_bytes()).hexdigest()
        except OSError:
            return None

    # ── ★ 2026-10-10 試合ごとの状態 ─────────────────────────────────────
    def _set_state(self, name, state, **kw):
        """試合 name の状態を変える。analyzing (画面・run_series.py が見る「分析中」) は、記録を締めている・料金を数えている・
        分析している試合のうち最後の物。run を消す前に closing にするので、試合の終わりから採点の終わりまで切れ目が無い。"""
        with self._state_lock:
            st = self.__dict__.setdefault("run_states", {})
            st[name] = {**(st.get(name) or {}), "state": state, "at": round(time.time(), 1), **kw}
            busy = [n for n, s in st.items() if s["state"] in ("closing", "costing", "analyzing")]
            self.analyzing = busy[-1] if busy else None
            for old in list(st)[:-self.STATE_KEEP]:
                if st[old]["state"] not in ("closing", "costing", "analyzing", "running"):
                    del st[old]

    def run_state(self, name):
        """/api/run/<試合> の state。この画面で動かした試合はその状態、それ以外 (画面を起動し直す前の試合) は記録のファイルから。"""
        s = (self.__dict__.get("run_states") or {}).get(name)
        if s:
            return dict(s)
        d = RUNS / name
        if (d / "report.md").exists():
            return {"state": "done"}
        try:
            meta = json.loads((d / "meta.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            meta = {}
        an = meta.get("analysis") or {}
        if an.get("skipped"):
            return {"state": "skipped", "why": an.get("why"), "boss_failed": an.get("boss_failed")}
        return {"state": "ended" if meta.get("ended_wall") else "unknown"}

    def begin_run(self, cfg):
        """試合の記録フォルダを作り、設定・端末3 の版・音声の録音を始める。"""
        if self.run:
            self.end_run("次の試合の開始")
        styles = load_styles()
        style = cfg.get("style") or "standard"
        d = RUNS / f"{time.strftime('%Y%m%d_%H%M%S')}_{style}"
        d.mkdir(parents=True, exist_ok=True)
        git = lambda *a: sh("git", "-C", str(T3_DIR), *a)   # noqa: E731
        meta = {
            "started_wall": time.time(), "started": time.strftime("%Y-%m-%d %H:%M:%S"),
            "settings": cfg, "style": style, "style_def": styles.get(style),
            "boss_model": (f"local:{os.environ.get('AI_BOSS_LLM_MODEL', 'auto')}+voicevox"
                           if os.environ.get("AI_BOSS_ENGINE") == "local" else "gpt-realtime-2.1"), "host": socket.gethostname(),
            "practice": practice_mode(),
            "terminal3": {"dir": str(T3_DIR), "branch": git("branch", "--show-current"),
                          "brain": "local" if practice_mode() else "openai",
                          "head": git("rev-parse", "HEAD"), "head_log": git("log", "-1", "--format=%h %ci %s"),
                          "uncommitted": git("status", "--short").splitlines(),
                          "md5": {f: self._md5(T3_DIR / f) for f in (
                              "src/mjlab_ctrl/live_dialogue.py", "src/mjlab_ctrl/voice_dialogue.py",
                              "configs/prompt_dslc8.txt", "configs/pronunciation_ja.yaml", "configs/config.yaml")},
                          "realtime_model_setting": next((l.split(":", 1)[1].strip().strip('"') for l in
                              (T3_DIR / "configs/config.yaml").read_text(encoding="utf-8").splitlines()
                              if l.strip().startswith("realtime_model:")), None)},
            "tester_md5": {f: self._md5(HERE / f) for f in ("ai_boss.py", "boss_prompt.txt", "styles.json", "web_panel.py")},
            "notes": "ターミナル1 (sim) の画面の出力はこの記録に含まない (位置は positions.csv)。config.yaml は API キーを含むので複製しない。",
        }
        # ★ 2026-10-10 端末3 に渡す環境変数 (A/B)。env_default = この操作画面の環境での値 (None = 未設定 = 端末3 のコードの既定)。
        #   実際に渡せたか (この試合のために端末3 を起動したか) は end_run が terminal3.launch に書く
        env, ab = dict(cfg.get("t3_env") or {}), cfg.get("ab")
        meta["terminal3"]["env_overrides"] = env
        keys = sorted(set(env) | set((ab or {}).get("override") or {}))
        if keys:
            meta["terminal3"]["env_default"] = {k: os.environ.get(k) for k in keys}
        if ab:
            meta["ab"] = ab
        (d / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
        for f in ("styles.json", "boss_prompt.txt"):
            shutil.copy2(HERE / f, d / f"snapshot_{f}")
        # 録音: 部長の声 (端末3 のマイクに入る音) と 店長の声 (端末3 のスピーカーから出る音) を別々に、切れ目なく
        rec = {}
        for name, src in (("boss_voice", "ai_boss_to_robot.monitor"), ("robot_voice", "robot_to_ai_boss.monitor")):
            f = open(d / f"{name}.raw", "wb")
            rec[name] = (subprocess.Popen(["parec", "-d", src, "--rate=24000", "--channels=1", "--format=s16le",
                                           "--raw", "--latency-msec=50"], stdout=f, start_new_session=True), f)
        video = None
        views = [v for v in (cfg.get("video_views") if cfg.get("video_views") is not None else VIDEO_VIEWS) if v in VIDEO_VIEWS]
        if TESTER_PY and views:          # 録画 (いろいろな視点)。画面 (:1) で描画するので DISPLAY を渡す
            env = dict(os.environ, **x_display_env())
            vlog = open(d / "video_recorder.log", "w", encoding="utf-8")
            video = subprocess.Popen([TESTER_PY, "-u", str(HERE / "video_recorder.py"), "--out", str(d),
                                      "--views", ",".join(views), "--fps", "10"], stdout=vlog, stderr=subprocess.STDOUT,
                                     env=env, start_new_session=True)
        self.run = {"dir": d, "started": time.time(), "recorders": rec, "meta": meta, "video": video}
        self._set_state(d.name, "running")
        self.event("run_start", settings=cfg)
        return d

    _end_lock = threading.Lock()

    def end_run(self, why):
        """録音を止めて wav に、端末3 の記録を複製し、一覧 (runs/index.csv) に 1 行足す。
        ★ 2026-10-10 run を消す前に、この試合の状態を closing (= 画面の「分析中」) にする (run_series.py が採点の前に待ちを
        抜けない)。採点しない試合 (止めた・部長の失敗・部長が一言も話していない) も、端末3 の料金は数える (api_cost.py)。"""
        with self._end_lock:
            run = self.run
            if not run:
                return
            self._set_state(run["dir"].name, "closing", why=why)
            self.run = None
        try:
            self._close_run(run, why)
        except Exception as e:  # noqa: BLE001  # 締めの途中の失敗でも、状態は「失敗」にして残す (closing のままにしない)
            try:
                self._event_to(run["dir"], "error", where="end_run", error=repr(e)[:300])
            except Exception:  # noqa: BLE001
                pass
            self._set_state(run["dir"].name, "failed", why=f"記録を締める途中で失敗しました: {e}"[:200])

    def _close_run(self, run, why):
        d = run["dir"]
        v = run.get("video")
        if v and v.poll() is None:          # 録画を止める (各視点の動画を閉じるまで待つ)
            try:
                os.killpg(v.pid, signal.SIGINT)
                v.wait(timeout=40)
            except Exception:  # noqa: BLE001
                try:
                    os.killpg(v.pid, signal.SIGKILL)
                except OSError:
                    pass
        for name, (p, f) in run["recorders"].items():
            try:
                os.killpg(p.pid, signal.SIGTERM)
                p.wait(timeout=3)
            except Exception:  # noqa: BLE001
                pass
            f.close()
        pcm = {}
        for name in run["recorders"]:
            raw = d / f"{name}.raw"
            data = raw.read_bytes() if raw.exists() else b""
            pcm[name] = data
            with wave.open(str(d / f"{name}.wav"), "wb") as w:
                w.setnchannels(1); w.setsampwidth(2); w.setframerate(24000); w.writeframes(data)
            raw.unlink(missing_ok=True)
        try:   # 聞きやすい版: 左 = 部長 / 右 = 店長
            import numpy as np  # noqa: PLC0415
            a = np.frombuffer(pcm.get("boss_voice", b""), dtype="<i2")
            b = np.frombuffer(pcm.get("robot_voice", b""), dtype="<i2")
            n = max(len(a), len(b))
            st = np.zeros((n, 2), dtype="<i2")
            st[:len(a), 0] = a
            st[:len(b), 1] = b
            with wave.open(str(d / "both_L_boss_R_robot.wav"), "wb") as w:
                w.setnchannels(2); w.setsampwidth(2); w.setframerate(24000); w.writeframes(st.tobytes())
        except Exception as e:  # noqa: BLE001
            self.event("error", where="stereo", error=str(e))
        # 端末3 が作った記録 (experiments/<日付>/<host>/<時刻>_voice) のうち、この試合の間にできたもの
        copied = []
        exp = T3_DIR / "experiments"
        if exp.exists():
            for sub in exp.glob("*/*/*_voice*"):
                try:
                    if sub.is_dir() and sub.stat().st_mtime >= run["started"] - 5:
                        dst = d / "terminal3_experiment" / sub.name
                        shutil.copytree(sub, dst, dirs_exist_ok=True)
                        copied.append(str(sub))
                except OSError:
                    pass
        # 端末3 の画面の出力 (この画面から起動した時は試合フォルダに直接書いている)
        if self.t3_log and self.t3_log.exists() and self.t3_log.parent != d and self.t3_log.stat().st_mtime >= run["started"]:
            shutil.copy2(self.t3_log, d / "terminal3_screen.log")
        # 部長側の画面の出力
        out = getattr(self, "boss_out_path", None)
        if out and Path(out).exists() and Path(out).parent != d:
            shutil.copy2(out, d / "boss_stdout.log")
        meta = run["meta"]
        # ★ 2026-10-10 この試合のために、この画面が端末3 を起動したか (= 環境変数 (A/B) を渡せたか)
        la = self.t3_launch or {}
        by_panel = la.get("run") == d.name
        meta["terminal3"]["launch"] = {"by_panel_for_this_run": by_panel, "env_applied": la.get("env") if by_panel else None}
        # ★ 2026-10-10 採点 (OpenAI) するか: しないのは、止めた試合 (analyze=false)・部長の失敗 (_abort_match)・部長が一言も
        #   話していない試合 (中身が無い)・部長の失敗の印が最後に出た試合
        skip = None
        if practice_mode():
            skip = "練習 (採点しない)"              # ★ 2026-10-13 練習モード: 必ず採点しない (OpenAI を使わない)
        elif run.get("no_analysis"):
            skip = run.get("failed") or run.get("skip_note") or why
        elif not self._boss_spoke(run):
            skip = "部長が一言も話さないまま終わった試合なので、採点しません"
        else:
            bf = self._boss_failed_line(d)
            if bf:
                run["failed"] = skip = f"部長の頭 (LLM) の失敗: {bf}"
        if skip:
            meta["analysis"] = {"skipped": True, "why": skip, "boss_failed": bool(run.get("failed"))}
        meta.update({"ended_wall": time.time(), "ended": time.strftime("%Y-%m-%d %H:%M:%S"), "end_reason": why,
                     "duration_s": round(time.time() - run["started"], 1), "terminal3_experiment_copied": copied,
                     "files": sorted(p.name for p in d.iterdir())})
        (d / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
        self._event_to(d, "run_end", reason=why)
        conv = (d / "conversation.jsonl")
        turns = [json.loads(l) for l in conv.read_text(encoding="utf-8").splitlines()] if conv.exists() else []
        idx = RUNS / "index.csv"
        new = not idx.exists()
        with open(idx, "a", encoding="utf-8", newline="") as f:
            w = csv.writer(f)
            if new:
                w.writerow(["run", "started", "style", "duration_s", "end_reason", "boss_turns", "robot_turns",
                            "boss_moves", "t3_branch", "t3_head", "t3_uncommitted_files"])
            w.writerow([d.name, meta["started"], meta["style"], meta["duration_s"], why,
                        sum(1 for t in turns if t.get("kind") == "boss"), sum(1 for t in turns if t.get("kind") == "robot"),
                        sum(1 for t in turns if t.get("kind") == "move"), meta["terminal3"]["branch"],
                        meta["terminal3"]["head"][:7], len(meta["terminal3"]["uncommitted"])])
        self.last_run_dir = str(d)
        if skip:                           # ★ 2026-10-10 採点 (OpenAI) しない。端末3 の料金は数える
            self._event_to(d, "analysis_skipped", reason=skip, boss_failed=bool(run.get("failed")))
            if practice_mode():
                self.metrics_async(d, skip)        # 実測 (OpenAI なし) だけ作る。料金の集計 (api_costs.jsonl) にも書かない
            else:
                self.cost_async(d, skip, bool(run.get("failed")))
            return
        self.analyze_async(d)

    def _boss_spoke(self, run):
        """★ 2026-10-10 この試合で部長が最初の一言を言ったか (見張りが見た / 会話の記録に部長の発言がある)。"""
        if run.get("first_line_at"):
            return True
        try:
            return '"kind": "boss"' in (run["dir"] / "conversation.jsonl").read_text(encoding="utf-8", errors="replace")
        except OSError:
            return False

    @staticmethod
    def _boss_failed_line(d):
        """★ 2026-10-10 部長の記録 (boss_stdout.log) の「部長の失敗」の行 (local_realtime.py が出す)。無ければ None。"""
        try:
            txt = (Path(d) / "boss_stdout.log").read_text(encoding="utf-8", errors="replace")
        except OSError:
            return None
        i = txt.find(BOSS_FAILED_MARK)
        return txt[i + len(BOSS_FAILED_MARK):].split("\n", 1)[0].strip()[:200] if i >= 0 else None

    def metrics_async(self, d, why):
        """★ 2026-10-13 最終レビュー #3: 練習モードの試合は採点しないが、実測 (metrics.json、analyze_run.py --metrics-only、OpenAI なし) は裏で作る
        (practice_gate.py が読む。以前は手で作る必要があり、忘れると試合が数えられなかった)。終われば状態は skipped。"""
        self._set_state(d.name, "analyzing", why=why, boss_failed=False)

        def _go():
            try:
                with open(d / "analysis_metrics.log", "a", encoding="utf-8") as f:
                    f.write(f"[操作画面] 練習: 採点はせず実測だけ作ります ({why})\n")
                    f.flush()
                    subprocess.run([PY, str(HERE / "analyze_run.py"), str(d), "--metrics-only"], stdout=f, stderr=subprocess.STDOUT, timeout=300)
            except Exception as e:  # noqa: BLE001
                self._event_to(d, "error", where="metrics", error=str(e)[:300])
            finally:
                self._set_state(d.name, "skipped", why=why, boss_failed=False)
        threading.Thread(target=_go, daemon=True).start()

    def cost_async(self, d, why, boss_failed=False):
        """★ 2026-10-10 採点しない試合も、試合ごとの料金 (見積もり。端末3 の分) を数える (api_cost.py は手元の記録を読むだけで、
        OpenAI には問い合わせない)。以前は analyze=false の試合の端末3 の料金が記録に残らなかった。終われば状態は skipped。"""
        self._set_state(d.name, "costing", why=why, boss_failed=boss_failed)

        def _go():
            try:
                with open(d / "analysis.log", "a", encoding="utf-8") as f:
                    f.write(f"[操作画面] この試合は採点しません: {why}\n")
                    f.flush()
                    subprocess.run([PY, str(HERE / "api_cost.py"), str(d)], stdout=f, stderr=subprocess.STDOUT, timeout=120)
            except Exception as e:  # noqa: BLE001
                self._event_to(d, "error", where="cost", error=str(e)[:300])
            finally:
                self._set_state(d.name, "skipped", why=why, boss_failed=boss_failed)
        threading.Thread(target=_go, daemon=True).start()

    def improve_async(self, mode):
        """「分析して改善に回す」: improve_request.py を裏で動かす (分析していない試合は先に分析)。
        ★ 2026-10-10 improve_request.py は手で動かすと、OpenAI に送る前に見積もり (トークン数・料金) を出して確かめる
        (--yes か y/N)。このボタンは利用者がはっきり頼んだ物なので --yes を付ける (見積もりは improvements/last_run.log に残る)。
        標準入力は渡さない (渡すと、improve_request.py の版によってはターミナル4 の端末で y/N を待って止まり得る)。"""
        if self.improving:
            return False, "改善依頼書を作っている最中です"
        args = [PY, str(HERE / "improve_request.py")] + (["--all"] if mode == "all" else [])
        # ★ 2026-10-10 採点しないと決めた試合 (止めた・部長の失敗) は、改善依頼のついでにも採点しない
        #   (improve_request.py は採点の無い試合を先に採点する = OpenAI の料金)。その時は試合を名指しで渡す
        #   ★ 2026-10-10 記録中・締め中・分析中の試合も渡さない (この画面の分析と同時に improve_request.py が採点すると 2 回分の料金)
        skipped = self.unscored_skipped_runs() | self.busy_runs()
        if skipped:
            all_runs = sorted(d.name for d in RUNS.glob("*/") if (d / "meta.json").exists())
            try:
                done = set() if mode == "all" else set(json.loads((IMPROVE / "handoffs.json").read_text(encoding="utf-8"))
                                                       .get("runs", []))
            except (OSError, ValueError):
                done = set()
            runs = [r for r in all_runs if r not in done and r not in skipped]
            if not runs:
                return False, "改善に回す試合がありません (採点しない試合・記録中や分析中の試合は除きました)"
            args = [PY, str(HERE / "improve_request.py"), "--runs", *runs]
        args.append("--yes")                 # ★ 2026-10-10 ボタン = 利用者の確かめ済み (見積もりは last_run.log に出る)
        def _go():
            self.improving = time.time()
            self.event("improve_start", mode=mode)
            IMPROVE.mkdir(exist_ok=True)
            try:
                with open(IMPROVE / "last_run.log", "w", encoding="utf-8") as f:
                    r = subprocess.run(args, stdout=f, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, timeout=1800)
                txt = (IMPROVE / "last_run.log").read_text(encoding="utf-8")
                self.message = ("改善依頼書ができました (「改善依頼」タブ)" if r.returncode == 0 else
                                "改善依頼書: " + (txt.strip().splitlines() or ["失敗しました"])[-1])
            except Exception as e:  # noqa: BLE001
                self.message = f"改善依頼書の作成に失敗: {e}"
            finally:
                self.improving = None
        threading.Thread(target=_go, daemon=True).start()
        self.message = "結果を分析して改善依頼書を作っています (数分かかります)"
        return True, self.message

    @staticmethod
    def unscored_skipped_runs():
        """★ 2026-10-10 採点しないと決めた (meta.json の analysis.skipped)、まだ採点されていない試合の名前。"""
        out = set()
        for d in RUNS.glob("*/"):
            try:
                if not (json.loads((d / "meta.json").read_text(encoding="utf-8")).get("analysis") or {}).get("skipped"):
                    continue
            except (OSError, ValueError):
                continue
            try:
                scored = "total_100" in (d / "evaluation.json").read_text(encoding="utf-8")
            except OSError:
                scored = False
            if not scored:
                out.add(d.name)
        return out

    def busy_runs(self):
        """★ 2026-10-10 記録中・締め中・料金を数え中・分析中の試合の名前 (改善依頼に回さない。終われば回せる)。"""
        with self._state_lock:
            st = dict(self.__dict__.get("run_states") or {})
        out = {n for n, s in st.items() if s.get("state") in ("running", "closing", "costing", "analyzing")}
        run = self.run
        if run is not None:
            out.add(run["dir"].name)
        return out

    def analyze_async(self, d):
        """試合が終わったら、裏で分析・採点 (analyze_run.py) と全試合のまとめ (compare_runs.py) を作る。
        ★ 2026-10-10 状態 analyzing は、裏の仕事を始める前にここで立てる (以前は裏の仕事の中で立てていて、立つまでの間に
        run_series.py の待ちが抜けた)。終われば done (report.md ができた) か failed。"""
        self._set_state(d.name, "analyzing")

        def _go():
            ok = False
            try:
                with open(d / "analysis.log", "w", encoding="utf-8") as f:
                    if TESTER_PY and any(d.glob("*.video.mp4")):
                        subprocess.run([TESTER_PY, str(HERE / "finalize_videos.py"), str(d)], stdout=f,
                                       stderr=subprocess.STDOUT, timeout=900)
                    r = subprocess.run([PY, str(HERE / "analyze_run.py"), str(d)], stdout=f, stderr=subprocess.STDOUT,
                                       timeout=900)
                    ok = r.returncode == 0
                    subprocess.run([PY, str(HERE / "compare_runs.py")], stdout=f, stderr=subprocess.STDOUT, timeout=120)
                    # 試合ごとの OpenAI の料金 (見積もり) と残高 (api_cost.py)。予想外なら画面と run_series が知らせる
                    subprocess.run([PY, str(HERE / "api_cost.py"), str(d)], stdout=f, stderr=subprocess.STDOUT, timeout=120)
            except Exception as e:  # noqa: BLE001
                self.event("error", where="analyze", error=str(e))
            finally:
                done = ok and (d / "report.md").exists()
                self._set_state(d.name, "done" if done else "failed",
                                **({} if done else {"why": "分析・採点に失敗しました (analysis.log を見てください)"}))
        threading.Thread(target=_go, daemon=True).start()

    @staticmethod
    def _event_to(d, kind, **kw):
        with open(d / "panel_events.jsonl", "a", encoding="utf-8") as f:
            f.write(json.dumps({"wall": round(time.time(), 3), "time": time.strftime("%H:%M:%S"), "kind": kind, **kw},
                               ensure_ascii=False) + "\n")

    # ── 端末3 (プログラム) の起動 / 停止 ───────────────────────────────────
    def launch_t3(self, extra_env=None):
        """端末3 をいつもどおり起動する (コード・起動方法は本番と同じ。音声は既定 = ふだんはヘッドセット)。
        ★ 2026-10-10 extra_env: この試合だけ端末3 に渡す環境変数 (clean_t3_env で確かめた物。A/B 用)。"""
        if sh("pgrep", "-f", "src/mjlab_ctrl/voice_dialogue.py"):
            return False
        extra_env = clean_t3_env(extra_env)
        (T3_DIR / "logs").mkdir(exist_ok=True)
        self.t3_log = (self.run["dir"] / "terminal3_screen.log") if self.run else \
            T3_DIR / "logs" / f"voice_panel_{time.strftime('%Y%m%d_%H%M%S')}.log"
        out = open(self.t3_log, "w", encoding="utf-8")
        self.event("t3_launch", log=str(self.t3_log), **({"env": extra_env} if extra_env else {}))
        env = dict(os.environ)
        if not shutil.which("pw-record"):
            # PipeWire の無い PC (WSL の Ubuntu = PulseAudio): 端末3 の ALSA 版の録音・再生を「pulse」経由で使う
            #   (端末3 の既存の設定 VOICE_AUDIO_BACKEND=alsa。既定の入出力の切り替えにもそのまま従う)
            env.update(VOICE_AUDIO_BACKEND="alsa", VOICE_MIC_DEVICE="pulse", VOICE_SPEAKER_DEVICE="pulse")
        if practice_mode():
            env["VOICE_BRAIN"] = "local"            # ★ 2026-10-13 練習モード: 端末3 はローカルの頭・耳・声 (OpenAI を使わない)
        else:
            env.pop("VOICE_BRAIN", None)            # ★ 最終レビュー #4: 本物の画面は親のシェルの VOICE_BRAIN を引き継がない (既定 = OpenAI)
        env.update(extra_env)
        self.t3_proc = subprocess.Popen([str(T3_DIR / ".venv/bin/python"), "-u", "src/mjlab_ctrl/voice_dialogue.py"], env=env,
                                        cwd=str(T3_DIR), stdout=out, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                        start_new_session=True)
        self.t3_launch = {"run": self.run["dir"].name if self.run else None, "env": extra_env, "at": time.time()}
        return True

    def _t3_ours(self):
        """★ 2026-10-10 今の試合のために、この画面が起動した端末3 が動いているか (= 試合の環境変数 (A/B) を渡した端末3)。"""
        la = self.t3_launch or {}
        return bool(self.t3_proc and self.t3_proc.poll() is None and self.run and la.get("run") == self.run["dir"].name)

    def stop_t3(self):
        p = self.t3_proc
        if p and p.poll() is None:
            self.event("t3_stop")
            for sig, wait in ((signal.SIGINT, 6), (signal.SIGTERM, 3), (signal.SIGKILL, 1)):
                try:
                    os.killpg(p.pid, sig)
                    p.wait(timeout=wait)
                    break
                except (OSError, subprocess.TimeoutExpired):
                    continue
        self.t3_proc = None

    # ── 回の開始 / 停止 ────────────────────────────────────────────────
    def boss_preflight(self):
        """★ 2026-10-10 (レビュー) 端末3 を起動する前に、ローカル版の部長の部品を確かめる ((ok, 理由))。部長の頭 (LLM の
        サーバー) に届くか・指定の頭のモデル (AI_BOSS_LLM_MODEL) があるか・耳 (文字起こし)・声 (VOICEVOX) に届くか・
        local_realtime.py / llm_pick.py が置いてあるか。だめなら端末3 を起動しない (以前は端末3 を起動してから部長が
        終わり、端末3 が OpenAI に接続したまま残った)。OpenAI 版の部長はここでは確かめない (API は使わない)。"""
        if os.environ.get("AI_BOSS_ENGINE") != "local":
            return True, ""
        for f in ("local_realtime.py", "llm_pick.py"):
            if not (HERE / f).exists():
                return False, f"{f} がありません ({HERE} に置いてください)"
        try:
            if str(HERE) not in sys.path:
                sys.path.insert(0, str(HERE))
            import llm_pick  # noqa: PLC0415
        except Exception as e:  # noqa: BLE001
            return False, f"llm_pick.py を読み込めません: {e}"
        url = os.environ.get("AI_BOSS_LLM_URL") or "http://127.0.0.1:1234/v1"
        want = os.environ.get("AI_BOSS_LLM_MODEL") or "auto"
        try:
            rows, _ = llm_pick.server_models(url, timeout=3)
        except Exception as e:  # noqa: BLE001
            return False, f"部長の頭 (LLM のサーバー {url}) に届きません ({str(e)[:120]})"
        if want != "auto":
            hit, why = llm_pick.find(rows, want)
            if hit is None:
                return False, f"部長の頭のモデル AI_BOSS_LLM_MODEL={want} がありません ({why[:200]})"
        elif not llm_pick.rank(rows)[0]:
            return False, f"部長の頭のサーバー ({url}) に使える LLM がありません"
        import urllib.error  # noqa: PLC0415
        import urllib.request  # noqa: PLC0415
        for name, u in (("耳 (文字起こし)", (os.environ.get("AI_BOSS_STT_URL") or "http://127.0.0.1:8771").rstrip("/") + "/health"),
                        ("声 (VOICEVOX)", (os.environ.get("AI_BOSS_TTS_URL") or "http://127.0.0.1:50021").rstrip("/") + "/version")):
            try:
                urllib.request.urlopen(u, timeout=3).read(256)
            except urllib.error.HTTPError:
                pass                                   # 返事はある (curl と同じく、届いたことにする)
            except Exception as e:  # noqa: BLE001
                return False, f"部長の{name} ({u}) に届きません ({str(e)[:100]})"
        return True, ""

    def start(self, cfg):
        with self.lock:
            if self.proc and self.proc.poll() is None:
                return False, "すでに部長が動いています"
            # ★ 2026-10-10 試合を締めている最中 (部長の失敗・部長を止めた後の端末3 の自動停止) は始めない
            #   (以前は、止まりかけの端末3 で部長が始まり、締めた試合の外で部長だけが動き続け得た)
            if self.run is not None and self.run.get("aborting"):
                return False, "試合を締めているところです。終わってから始めてください"
            try:                                   # ★ 2026-10-10 端末3 に渡す環境変数 (A/B) を確かめる
                cfg = clean_match_cfg(cfg)
            except ValueError as e:
                return False, f"端末3 の環境変数: {e}"
            # ★ 2026-10-10 性格は端末3 を起動する前に確かめる (以前は端末3 の準備ができてから断り、端末3 が残った)
            styles = load_styles()
            style = cfg.get("style") or "standard"
            if style not in styles:
                return False, f"未知の性格パターン: {style}"
            state, ready = self.t3_state()
            if (cfg.get("t3_env") or cfg.get("ab")) and state != "未起動" and not self._t3_ours():
                # 動いている端末3 には環境変数を渡せない (A/B の腕が混ざる)。この画面がこの試合のために起動した端末3 なら渡してある
                return False, "端末3 がすでに動いているので、端末3 の環境変数 (A/B) を渡せません。端末3 を止めてから始めてください"
            ok, why = self.boss_preflight()        # ★ 2026-10-10 部長の頭・耳・声 (端末3 を起動する前に)
            if not ok:
                return False, f"⚠ 部長の準備ができていません: {why}。端末3 は起動しません (この試合は始めません)"
            if not ready:
                missing = t3_missing_motions()     # ★ 2026-10-13 身振りの動作データが無い端末3 で試合を始めない
                if missing:
                    return False, (f"⚠ 端末3 ({T3_DIR}) に身振りの動作データ data/motions/<名前>/sample_1.npz がありません ({', '.join(missing)})。"
                                   "お辞儀を含む全ての身振りが失敗します (GPUサーバー の 10/12 の 2 試合)。sparse clone なら `git sparse-checkout add /data/`。"
                                   "この試合は始めません")
                if not self.run:
                    self.begin_run(dict(cfg))
                self.launch_t3(cfg.get("t3_env"))
                self.pending_boss = dict(cfg)
                self.message = "端末3 (プログラム) を起動しています。準備ができたら部長が始まります"
                return True, self.message
            dur = max(30.0, min(900.0, float(cfg.get("duration") or 300)))
            args = [PY, "-u", str(HERE / "ai_boss.py"), "--style", style, "--duration", str(dur),
                    "--host", self.sim_host]
            if cfg.get("voice") in VOICES:
                args += ["--voice", cfg["voice"]]
            for k, flag in (("reply_gap", "--reply-gap"), ("initiative_s", "--initiative-s")):
                if cfg.get(k) not in (None, ""):
                    args += [flag, str(float(cfg[k]))]
            if self.timer["start"]:
                left = max(30.0, self.timer["duration"] - self._timer_elapsed())
                args[args.index("--duration") + 1] = str(left)
            if not self.run:
                self.begin_run(dict(cfg, style=style))
            args += ["--run-dir", str(self.run["dir"])]
            self._to_ai_boss()
            LOGS.mkdir(exist_ok=True)
            self.boss_out_path = self.run["dir"] / "boss_stdout.log"
            out = open(self.boss_out_path, "w", encoding="utf-8")
            self.event("boss_start", args=args[2:])
            try:
                self.proc = subprocess.Popen(args, stdout=out, stderr=subprocess.STDOUT, start_new_session=True)
            except OSError as e:                    # ★ 2026-10-10 起動できない (Python が無い等): 音声を戻して断る
                out.close()
                self._to_headset()
                return False, f"部長 (ai_boss.py) を起動できません: {e}"
            self.run["boss_started"] = time.time()      # ★ 2026-10-10 見張り (_guard_run) の起点 (手で起動した端末3 の時)
            self.run.pop("boss_stopped_at", None)       # ★ 2026-10-10 部長を始め直した: 端末3 の止め忘れの数えをやめる
            self.session = {"style": style, "label": styles[style]["label"], "started": time.time(),
                            "duration": dur}
            if self.timer["start"]:     # タイマー (試合) が動いている: 残り時間で部長も終わる
                self.timer["auto"] = False
            else:
                self.timer = {"duration": dur, "start": None, "acc": 0.0, "auto": True, "done": False}
            self.message = f"部長 ({styles[style]['label']}) を開始しました。店長の前まで歩いてから話し始めます"
            return True, self.message

    def _kill_boss(self):
        """部長 (ai_boss.py) を止める (Ctrl-C と同じ → 5 秒で終わらなければ強制)。"""
        p = self.proc
        if p and p.poll() is None:
            try:
                os.killpg(p.pid, signal.SIGINT)
            except OSError:
                pass
            try:
                p.wait(timeout=5)
            except subprocess.TimeoutExpired:
                try:
                    os.killpg(p.pid, signal.SIGKILL)
                except OSError:
                    pass
        self.proc = None

    def stop(self, why="停止しました", headset=True):
        """部長を止める。★ 2026-10-10 headset=False: 音声をヘッドセットに戻すのは呼んだ側 (端末3 を止めてから戻す)。
        ★ 2026-10-10 この画面が起動した端末3 が動いていれば試合は締めない (部長を始め直せる) が、試合に印 (boss_stopped_at) を
        付け、端末3 の止め忘れの見張り (_t3_idle_check) が数え始める (部長もタイマーも止まったまま T3_IDLE_STOP_S 秒で端末3 を
        止めて締める)。時間切れ・端末3 の停止・画面を閉じる時は、呼んだ側がこの後すぐ端末3 を止めるので数えは消える。"""
        with self.lock:
            self._kill_boss()
            if headset:
                self._to_headset()
            self._timer_pause()
            self.message = why
            self.event("boss_stop", reason=why)
            if not (self.t3_proc and self.t3_proc.poll() is None):
                self.end_run(why)
            elif self.run is not None:
                self.run["boss_stopped_at"] = time.time()
            return True, why

    def t3_idle_note(self):
        """★ 2026-10-10 部長を止めた後も、この画面が起動した端末3 が動いている時の知らせ (「部長だけ停止」の返事・画面の通知に足す)。
        当てはまらなければ ""。"""
        run, p3 = self.run, self.t3_proc
        if run is None or not run.get("boss_stopped_at") or p3 is None or p3.poll() is not None:
            return ""
        when = (f"{T3_IDLE_STOP_S:.0f} 秒のうちに部長を始める (部長だけ開始)・タイマーを再開する のどちらも無ければ"
                if T3_IDLE_STOP_S > 0 else "すぐに")
        return (f"。⚠ この画面が起動した端末3 は OpenAI に接続したまま動いています。{when}、端末3 も止めて試合を締めます"
                " (自動で締めた時は採点しません)")

    def _t3_idle_check(self):
        """★ 2026-10-10 「部長だけ停止」の後の端末3 の止め忘れの見張り (0.3 秒ごと)。部長を止めた試合 (run の boss_stopped_at) で、
        この画面が起動した端末3 が動いていて、部長も (始める待ちも)・タイマーも動いていない間を数え、T3_IDLE_STOP_S 秒たったら
        _t3_idle_stop。部長を始めた・タイマーを再開した・端末3 が止まった・試合が終わった時は数えを消す (タイマーを再開した後に
        また一時停止すれば、そこから数え直す)。"""
        run, p3, cur = self.run, self.t3_proc, self.__dict__.get("t3_idle")
        idle = bool(run is not None and run.get("boss_stopped_at") and not run.get("aborting")
                    and p3 is not None and p3.poll() is None
                    and not (self.proc is not None and self.proc.poll() is None)
                    and not self.pending_boss and not self.starting and not self.timer_pending and not self.timer["start"])
        if not idle:
            if cur is not None:
                self.t3_idle = None
                if run is not None and run["dir"].name == cur.get("run"):
                    self.event("t3_idle_cancel", left_s=round(max(0.0, cur["deadline"] - time.time()), 1))
            return
        now = time.time()
        if cur is None or cur.get("run") != run["dir"].name:
            cur = self.t3_idle = {"run": run["dir"].name, "since": now, "deadline": now + T3_IDLE_STOP_S,
                                  "total_s": T3_IDLE_STOP_S}
            self.event("t3_idle_countdown", seconds=T3_IDLE_STOP_S)
        if now >= cur["deadline"]:
            self._t3_idle_stop(cur)

    def t3_idle_status(self):
        """★ 2026-10-10 /api/status の t3_idle_stop: {"left_s": 残り秒, "total_s": 全体の秒, "run": 試合} (数えていなければ None)。"""
        cur, run, p3 = self.__dict__.get("t3_idle"), self.run, self.t3_proc
        if not cur or run is None or run["dir"].name != cur.get("run") or p3 is None or p3.poll() is not None:
            return None
        left = round(max(0.0, cur["deadline"] - time.time()), 1)
        return {"left_s": left, "total_s": cur.get("total_s"), "run": cur["run"],
                "warning": f"⚠ 部長は止まっていますが、この画面が起動した端末3 は OpenAI に接続したまま動いています。あと {left:.0f} 秒で"
                           "端末3 を止めて試合を締めます (採点しません)。「部長だけ開始」かタイマーの再開で取り消し"}

    def _t3_idle_stop(self, cur):
        """★ 2026-10-10 部長を止めた後 T3_IDLE_STOP_S 秒、次の部長もタイマーの再開も無かった: この画面が起動した端末3 を止めて
        (OpenAI の接続を切る)、試合を締める。自動で締めた試合なので採点しない (料金は数える。採点するなら試合を開いて
        「分析し直す」)。端末3 を止めてから音声をヘッドセットに戻す。"""
        secs = float(cur.get("total_s") or 0.0)
        why = ((f"部長を止めた後 {secs:.0f} 秒、次の部長もタイマーの再開も無かったので" if secs > 0 else "部長を止めたので")
               + "、この画面が起動した端末3 (OpenAI に接続中) を止めました")
        with self.lock:      # 「部長だけ開始」(start も self.lock の中) と重なった時は、どちらか一方だけ
            run = self.run
            if run is None or run.get("aborting") or (self.proc is not None and self.proc.poll() is None) \
                    or self.pending_boss or self.timer["start"]:
                return
            run.update(no_analysis=True, aborting=True)      # aborting の間、start は断る
        run.setdefault("skip_note", why + "。自動で締めた試合なので採点しません (採点するなら試合を開いて「分析し直す」)")
        self.t3_idle = None
        self.event("t3_idle_stop", seconds=secs)
        self.pending_boss = None
        self.timer_pending = False
        self.stop_t3()
        with self.lock:
            self._to_headset()          # (部長を止めた時に戻してある。AI 部長につないだままなら戻す)
            self.timer = {"duration": self.timer["duration"], "start": None, "acc": 0.0, "auto": False, "done": False}
        self.message = f"⚠ {why}。試合を締めました (採点しません)"
        print(f"[ターミナル4] {self.message}", flush=True)
        self.end_run(f"部長を止めた後、端末3 を止めた ({secs:.0f} 秒)")

    def _abort_match(self, why):
        """★ 2026-10-10 (レビュー) 試合を止めて、採点 (OpenAI) をしない: 部長・この画面が起動した端末3・タイマー。
        端末3 を止めてから音声をヘッドセットに戻す (逆だと、止まるまでの間、端末3 がヘッドセットのマイクを聞いて返事をし得る)。
        手で起動した端末3 は止められないので、画面と端末4 の画面で知らせる (OpenAI に接続したまま)。理由は記録に残す。"""
        run = self.run
        if run is not None:
            if run.get("aborting"):
                return
            run.update(aborting=True, no_analysis=True, failed=why)
        self.pending_boss = None
        self.timer_pending = False
        self.event("match_abort", reason=why)
        with self.lock:
            self._kill_boss()
        ours = self.t3_proc is not None and self.t3_proc.poll() is None
        self.stop_t3()
        manual = not ours and self.t3_state()[0] != "未起動"
        with self.lock:
            self._to_headset()          # AI 部長につないでいた時だけ戻す (つないでいなければ何もしない)
            self.timer = {"duration": self.timer["duration"], "start": None, "acc": 0.0, "auto": False, "done": False}
        self.message = (f"⚠ 試合を止めました (採点しません): {why}" + ("。端末3 (プログラム) も止めました" if ours else "")
                        + ("。⚠ 端末3 は手で起動した物なので止めていません。ターミナル3 で Ctrl-C してください"
                           " (OpenAI に接続したままです)" if manual else ""))
        self.event("match_abort_done", t3_stopped=ours, t3_manual_left_running=manual)
        print(f"[ターミナル4] {self.message}", flush=True)
        self.end_run(f"試合を止めた ({why[:100]})")

    def _on_boss_exit(self):
        """★ 2026-10-10 (レビュー) 部長 (ai_boss.py) が自分で終わった。タイマーの終わりの END_GRACE_S 秒以内なら時間どおり
        (時間切れと同じ: 端末3 も止めて採点)。それより早ければ (最初の一言の前・途中) 部長の失敗: 端末3 も止め、採点しない。
        以前は、この画面が起動した端末3 が動いていると何もせず、タイマーも始まっていないので、端末3 が OpenAI に接続したまま
        試合が終わらなかった (LM Studio に届かない・llm_pick.py が無い時)。"""
        with self.lock:
            p = self.proc
            if p is None or p.poll() is None:
                return
            self.proc = None
            rc = p.returncode
            t = self.timer
            el = self._timer_elapsed()
            began = bool(t["start"]) or t["acc"] > 0
            normal = began and el >= t["duration"] - END_GRACE_S
            self._timer_pause()
            run = self.run
            self.event("boss_exit", rc=rc, elapsed=round(el, 1), began=began, normal=normal)
        if run is None:
            with self.lock:
                self._to_headset()
            self.message = "部長の回が終わりました (音声はヘッドセットに戻しました)"
            return
        if normal:
            m, sec = divmod(int(round(t["duration"])), 60)
            t["done"] = True
            self.event("time_up", duration=t["duration"], by="boss_exit")
            stopped = self.t3_proc is not None and self.t3_proc.poll() is None
            self.stop_t3()
            with self.lock:
                self._to_headset()
            self.message = f"{m}分{sec:02d}秒経過: 部長の回が終わりました" + ("・端末3 (プログラム) も止めました" if stopped else "")
            self.end_run(f"{m}分{sec:02d}秒経過")
            return
        spoke = began or self._boss_spoke(run)
        why = ((f"部長 (ai_boss.py) が途中 ({el:.0f} 秒) で終わりました" if spoke else
                "部長 (ai_boss.py) が最初の一言の前に終わりました") + f" (終了コード {rc})")
        tail = self._boss_error_tail(run["dir"])
        self._abort_match(why + (f": {tail}" if tail else ""))

    @staticmethod
    def _boss_error_tail(d):
        """部長の記録 (boss_stdout.log) の最後の行 (例外の 1 行・終わった理由)。"""
        try:
            lines = [l.strip() for l in (Path(d) / "boss_stdout.log").read_text(encoding="utf-8", errors="replace").splitlines()
                     if l.strip()]
        except OSError:
            return ""
        return lines[-1][:200] if lines else ""

    @staticmethod
    def _read_cached(run, key, path):
        """試合のファイルを読む (大きさ・時刻が変わった時だけ読み直す。見張りが 0.3 秒ごとに見るため)。"""
        try:
            s = path.stat()
        except OSError:
            return ""
        sig = (s.st_size, s.st_mtime)
        c = run.get(key)
        if c and c[0] == sig:
            return c[1]
        try:
            txt = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            txt = ""
        run[key] = (sig, txt)
        return txt

    def _first_line_seen(self, run, st):
        """部長が最初の一言 (冒頭の決まった台詞) を言ったか: この試合の部長の様子 (ai_boss_status.json) の elapsed > 0
        (= 部長が数え始めた。タイマーの自動の開始と同じ) か、会話の記録に部長の発言がある。"""
        try:
            if st and st.get("running") and float(st.get("elapsed") or 0) > 0 \
                    and time.time() - float(st.get("updated") or 0) < 5 and Path(str(st.get("log") or "")).parent == run["dir"]:
                return True
        except (TypeError, ValueError):
            pass
        return '"kind": "boss"' in self._read_cached(run, "_conv", run["dir"] / "conversation.jsonl")

    def _guard_run(self, st):
        """★ 2026-10-10 (レビュー) 試合の見張り (0.3 秒ごと): ①部長の最初の一言を見たら覚える ②部長の失敗の印
        (local_realtime.py の BOSS_FAILED_MARK = 繋ぎの一言が続いた等) ③この試合のために起動した端末3 が終わった
        ④端末3 の起動 (手で起動した端末3 なら部長の起動・試合の始め) から FIRST_LINE_S 秒 (部長が頭のモデルを読み込み中なら
        + WARMUP_ALLOW_S) たっても最初の一言が無い → どれも _abort_match (止めて採点しない)。"""
        run = self.run
        if run is None or run.get("aborting"):
            return
        now, d = time.time(), run["dir"]
        if not run.get("first_line_at") and self._first_line_seen(run, st):
            run["first_line_at"] = now
            self.event("boss_first_line", after_run_start_s=round(now - run["started"], 1))
        boss_log = self._read_cached(run, "_boss_log", d / "boss_stdout.log")
        i = boss_log.find(BOSS_FAILED_MARK)
        if i >= 0:
            return self._abort_match("部長の頭 (LLM) の失敗: "
                                     + boss_log[i + len(BOSS_FAILED_MARK):].split("\n", 1)[0].strip()[:160])
        la = self.t3_launch or {}
        ours = la.get("run") == d.name
        p3 = self.t3_proc
        if ours and p3 is not None and p3.poll() is not None:
            return self._abort_match(f"端末3 (プログラム) が終わりました (終了コード {p3.returncode}"
                                     + (")" if run.get("first_line_at") else "。部長の最初の一言の前)"))
        if not run.get("first_line_at"):
            ref = la.get("at") if ours else (run.get("boss_started") or run["started"])
            limit = FIRST_LINE_S + (WARMUP_ALLOW_S if BOSS_WARMUP_MARK in boss_log else 0.0)
            if now - float(ref or run["started"]) > limit:
                return self._abort_match(f"部長が {limit:.0f} 秒たっても最初の一言を言いません ("
                                         + ("端末3 の起動から" if ours else "試合の始めから") + ")")

    def match_stop(self, analyze=True, reason=""):
        """試合を止める: 部長・(この画面から起動した) 端末3・タイマー。analyze=False ならその試合は採点しない (料金は数える)。
        ★ 2026-10-10 端末3 を止めてから音声をヘッドセットに戻す。タイマーは最初からにする (以前は一時停止のままで、次の
        「試合スタート」が新しい試合ではなく、前のタイマーの続き (部長なし) になった)。"""
        note = f" ({reason})" if reason else ""
        if not analyze and self.run is not None:
            self.run["no_analysis"] = True
        self.event("match_stop", **({"reason": reason} if reason else {}), **({"analyze": False} if not analyze else {}))
        self.pending_boss = None
        self.timer_pending = False
        was_boss = self.proc is not None
        with self.lock:
            self._kill_boss()
            if was_boss:
                self.event("boss_stop", reason="試合を止めました" + note)
        self.stop_t3()
        with self.lock:
            self._to_headset()          # AI 部長につないでいた時だけ戻す (つないでいなければ何もしない)
            self.timer = {"duration": self.timer["duration"], "start": None, "acc": 0.0, "auto": False, "done": False}
        self.end_run("試合を止めました" + note)
        self.message = "試合を止めました (音声はヘッドセットに戻しました)"
        return True, self.message

    RESET_SETTLE_S = 6.0    # リセット後、ロボットが立て直して初期位置へ寄せ直す (sim は 2 秒後に rehome) まで待つ

    def reset_sim(self):
        """シミュレータのシステムリセット (ビューアの Backspace と同じ信号を部長の操作口へ)。"""
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.sendto(json.dumps({"cmd": "key", "code": 259}).encode(), (self.sim_host, 5572))

    def backspace(self):
        if self.proc and self.proc.poll() is None:
            self.stop("回を止めてからシミュレータをリセットしました")
        self.event("backspace_reset")
        self.reset_sim()
        self.message = ("バックスペースを送りました (シミュレータのシステムリセット: ロボットと部長が初期位置へ)。"
                        "端末3 は会話の続きのままなので、新しい試合は端末3 を起動し直してください"
                        + self.t3_idle_note())       # ★ 2026-10-10 部長を止めて、この画面の端末3 が残る時の知らせ
        return True, self.message

    # ── タイマー ──────────────────────────────────────────────────────
    def _timer_elapsed(self):
        t = self.timer
        return t["acc"] + (time.monotonic() - t["start"] if t["start"] else 0.0)

    def _timer_pause(self):
        t = self.timer
        if t["start"]:
            t["acc"] += time.monotonic() - t["start"]
            t["start"] = None

    def timer_cmd(self, action, duration=None, boss=None):
        t = self.timer
        if duration:
            t["duration"] = max(10.0, float(duration))
        boss_running = self.proc is not None and self.proc.poll() is None
        if action == "start" and self.starting:
            return False, "スタートの準備中です"
        if action == "start" and t["done"]:          # 前の試合が終わった後のスタートは、最初から
            t.update(start=None, acc=0.0, done=False)
        if action == "start" and boss is not None and not boss_running and not t["start"] and not t["acc"]:
            # スタート = 試合開始: 端末3 (無ければ起動) + 選んだ性格の AI 部長。部長の最初の台詞から数え、時間で全部止める
            try:                                   # ★ 2026-10-10 端末3 に渡す環境変数 (A/B)。試合の記録を作る前に確かめる
                cfg = clean_match_cfg(boss)
            except ValueError as e:
                return False, f"端末3 の環境変数: {e}"
            if (cfg.get("t3_env") or cfg.get("ab")) and self.t3_state()[0] != "未起動":
                return False, "端末3 がすでに動いているので、端末3 の環境変数 (A/B) を渡せません。端末3 を止めてから始めてください"
            if (cfg.get("style") or "standard") not in load_styles():
                return False, f"未知の性格パターン: {cfg.get('style')}"
            ok, why = self.boss_preflight()        # ★ 2026-10-10 部長の頭・耳・声に届かなければ、試合の記録も作らない
            if not ok:
                return False, f"⚠ 部長の準備ができていません: {why}。試合を始めません"
            cfg["duration"] = t["duration"]
            # 試合の始めに位置をリセット (Backspace と同じ: ロボットと部長が初期位置へ)。端末3 が動いていなければ、
            #   リセットの後に起動する (起動時の立ち上げがリセット後の位置から始まるように)
            self.begin_run(dict(cfg))
            self.event("timer_start_match", duration=t["duration"])
            self.event("position_reset")
            self.reset_sim()
            self.starting = True

            def _later():
                time.sleep(self.RESET_SETTLE_S)
                self.starting = False
                try:
                    ok, msg = self.start(cfg)
                except Exception as e:  # noqa: BLE001
                    ok, msg = False, f"部長を始める途中で失敗しました: {e}"
                if not ok:
                    self.message = msg
                    # ★ 2026-10-10 始められなかった試合の記録は、採点しないで締める (以前は記録が開いたまま残った)
                    if self.run is not None and not (self.proc is not None and self.proc.poll() is None):
                        self._abort_match(msg)
            threading.Thread(target=_later, daemon=True).start()
            self.message = f"位置をリセットしました。{self.RESET_SETTLE_S:.0f} 秒ほど待ってから端末3 と部長を始めます"
            return True, self.message
        if action == "start" and not t["start"]:
            t["done"] = False
            _, ready = self.t3_state()
            if not ready:          # スタートでプログラム (端末3) を起動し、準備ができた時から数える
                self.launch_t3()
                self.timer_pending = True
                self.message = "端末3 (プログラム) を起動しています。「音声対話を開始しました」になったらタイマーが始まります"
                return True, self.message
            t["start"] = time.monotonic()
        elif action == "pause":
            self._timer_pause()
            self.event("timer_pause", elapsed=round(self._timer_elapsed(), 1))
        elif action == "reset":
            self.timer_pending = False
            self.timer = {"duration": t["duration"], "start": None, "acc": 0.0, "auto": False, "done": False}
        return True, "ok"

    # ── 見張り: 部長が話し始めたらタイマー開始・時間切れで終了・部長が終わればヘッドセットへ ──
    def _boss_status(self):
        try:
            return json.loads((LOGS / "ai_boss_status.json").read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            return None

    def _watch(self):
        while True:
            time.sleep(0.3)
            try:
                self._watch_once()
            except Exception as e:  # noqa: BLE001  # ★ 2026-10-10 見張りは止めない (以前は例外 1 つで見張りのスレッドが終わった)
                try:
                    self.event("error", where="watch", error=repr(e)[:300])
                except Exception:  # noqa: BLE001
                    pass
                time.sleep(1.0)

    def _watch_once(self):
        t = self.timer
        st = self._boss_status()
        running = self.proc is not None and self.proc.poll() is None
        if running and t["auto"] and not t["start"] and st and st.get("running") and st.get("elapsed", 0) > 0 \
                and time.time() - st.get("updated", 0) < 3:
            t["start"] = time.monotonic() - float(st["elapsed"])     # 部長の最初の台詞から数える
        _, ready = self.t3_state() if (self.timer_pending or self.pending_boss) else (None, False)
        if self.timer_pending and ready:
            self.timer_pending = False
            t["start"] = time.monotonic()
            self.message = "端末3 の準備ができました。タイマーを開始しました (話しかけてください)"
        if self.pending_boss and ready:
            cfg, self.pending_boss = self.pending_boss, None
            time.sleep(2.0)
            ok, msg = self.start(cfg)
            # ★ 2026-10-10 端末3 の準備の後に部長を始められなかった: 端末3 を残さず、採点しないで締める
            if not ok and self.run is not None and not (self.proc is not None and self.proc.poll() is None):
                self._abort_match(f"部長を始められませんでした: {msg}")
        if t["start"] and self._timer_elapsed() >= t["duration"] and not t["done"]:
            t["done"] = True
            self._timer_pause()
            m, sec = divmod(int(round(t["duration"])), 60)
            if running:     # ★ 2026-10-10 音声をヘッドセットに戻すのは端末3 を止めてから (止まるまでヘッドセットを聞かせない)
                self.stop(f"{m}分{sec:02d}秒経過: 部長を止めました", headset=False)
            self.event("time_up", duration=t["duration"])
            if self.t3_proc is not None:
                self.stop_t3()
                self.message = f"{m}分{sec:02d}秒経過: 端末3 (プログラム) を止めました" + ("・部長も止めました" if running else "")
            elif not running:
                self.message = "タイマー: 時間になりました"
            if running:
                with self.lock:
                    self._to_headset()
            self.end_run(f"{m}分{sec:02d}秒経過")
        if self.proc is not None and self.proc.poll() is not None:     # 部長が自分で終わった
            self._on_boss_exit()
        self._guard_run(st)
        self._t3_idle_check()          # ★ 2026-10-10 「部長だけ停止」の後の端末3 の止め忘れ

    def status(self):
        st = self._boss_status()
        log_lines = []
        if st and st.get("log") and Path(st["log"]).exists():
            log_lines = Path(st["log"]).read_text(encoding="utf-8").splitlines()[-200:]
        t3, ready = self.t3_state()
        running = self.proc is not None and self.proc.poll() is None
        el = self._timer_elapsed()
        t3_lines = []
        if self.t3_log and self.t3_log.exists():
            skip = ("[VISION]", "[AUDIO]", "[TTS]", "[RT]", "[VOICE]", "[CLOCK]", "multicast", "[MOVE]")
            t3_lines = [l for l in self.t3_log.read_text(encoding="utf-8", errors="replace").splitlines()
                        if l.strip() and not any(k in l for k in skip)][-60:]
        if self.timer_pending:
            t3 += " — 準備ができたらタイマー開始"
        if self.pending_boss:
            t3 += " — 準備ができたら部長が始まります"
        pos = {}
        if self.sim is not None:
            import math as _m  # noqa: PLC0415
            for k, v in (("robot", self.sim.robot()), ("boss", self.sim.boss())):
                if v:
                    pos[k] = [round(v[0], 2), round(v[1], 2), round(_m.degrees(v[2]), 1)]
        return {"boss_engine": os.environ.get("AI_BOSS_ENGINE") or "unset", "features": FEATURES,
                "save_note": ("練習 (採点しない): " if practice_mode() else "") + (os.environ.get("AI_BOSS_SAVE_NOTE") or f"GPUサーバー の {RUNS}/"), "pos": pos, "improving": bool(self.improving), "analyzing": self.analyzing, "run_dir": str(self.run["dir"]) if self.run else None, "last_run_dir": getattr(self, "last_run_dir", None),
                "running": running, "session": self.session, "message": self.message,
                "t3": t3, "t3_ready": ready, "t3_by_panel": self.t3_proc is not None and self.t3_proc.poll() is None,
                "t3_lines": t3_lines,
                # ★ 2026-10-10 部長を止めた後の端末3 の止め忘れ: 数えていれば {"left_s", "total_s", "run"} (画面の赤い帯)
                "t3_idle_stop": self.t3_idle_status(), "t3_idle_stop_s": T3_IDLE_STOP_S,
                "audio": {"sink": sh("pactl", "get-default-sink"), "source": sh("pactl", "get-default-source")},
                "timer": {"elapsed": el, "duration": self.timer["duration"], "running": bool(self.timer["start"]),
                          "done": self.timer["done"]},
                "boss": st if (st and running) else None, "log": log_lines}

    def shutdown(self):
        run = self.run
        if run is not None:      # ★ 2026-10-10 途中で閉じた試合は採点しない (画面の「分析し直す」で採点できる)。料金は数える
            run["no_analysis"] = True
            run.setdefault("skip_note", "操作画面を閉じたので採点しません")
        self.stop("パネルを閉じました", headset=False)
        self.stop_t3()
        with self.lock:
            self._to_headset()
        self.end_run("パネルを閉じました")
        if run is not None:      # 料金の記録 (裏の仕事) が終わるのを少し待つ (この後プロセスが終わるので)
            end = time.time() + 20
            while time.time() < end and (self.run_states.get(run["dir"].name) or {}).get("state") in ("closing", "costing"):
                time.sleep(0.2)
        sh("bash", str(HERE / "setup_audio.sh"), "down")


def make_handler(panel):
    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        # ★ HTTP/1.1 で接続を使い回す (2026-10-09: 1.0 だと 0.5 秒ごとの問い合わせのたびに新しい接続になり、自作PC (Windows の
        #   ssh) 越しの転送が追いつかず、Mac のブラウザの通信が固まった)。そのため返事には必ず長さを付ける
        protocol_version = "HTTP/1.1"

        def _send(self, code, body, ctype="application/json; charset=utf-8"):
            data = body if isinstance(body, bytes) else json.dumps(body, ensure_ascii=False).encode()
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)

        def _send_file(self, f, ctype):
            """動画・音声の途中から再生 (Range) にも応える。"""
            size = f.stat().st_size
            rng = self.headers.get("Range")
            start, end = 0, size - 1
            if rng and rng.startswith("bytes="):
                a, _, b = rng[6:].split(",")[0].partition("-")
                if a:
                    start = int(a)
                    end = int(b) if b else size - 1
                else:
                    start = max(0, size - int(b))
                end = min(end, size - 1)
                self.send_response(206)
                self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
            else:
                self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Length", str(end - start + 1))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            with open(f, "rb") as fh:
                fh.seek(start)
                left = end - start + 1
                try:
                    while left > 0:
                        chunk = fh.read(min(1 << 20, left))
                        if not chunk:
                            break
                        self.wfile.write(chunk)
                        left -= len(chunk)
                except (BrokenPipeError, ConnectionResetError):
                    pass

        def do_GET(self):
            from urllib.parse import unquote  # noqa: PLC0415
            self.path = unquote(self.path.split("?", 1)[0])
            if self.path in ("/", "/index.html"):
                self._send(200, (HERE / "panel.html").read_bytes(), "text/html; charset=utf-8")
            elif self.path == "/api/status":
                self._send(200, panel.status())
            elif self.path == "/api/sys":
                self._send(200, panel.sysmon.last)
            elif self.path == "/api/cost":
                import api_cost  # noqa: PLC0415
                self._send(200, api_cost.status())
            elif self.path == "/api/runs":
                rows = []
                if (RUNS / "summary.csv").exists():
                    rows = list(csv.DictReader(open(RUNS / "summary.csv", encoding="utf-8")))
                done = {r["run"] for r in rows}
                for d in sorted(RUNS.glob("*/")):           # まだまとめに入っていない (分析中) 試合も出す
                    if d.name not in done and (d / "meta.json").exists():
                        rows.append({"run": d.name, "style_label": "", "total_100": ""})
                rows.sort(key=lambda r: r["run"], reverse=True)
                summary = (RUNS / "summary.md").read_text(encoding="utf-8") if (RUNS / "summary.md").exists() else ""
                self._send(200, {"runs": rows, "summary_md": summary, "analyzing": panel.analyzing})
            elif self.path == "/api/improvements":
                h = json.loads((IMPROVE / "handoffs.json").read_text(encoding="utf-8")) if (IMPROVE / "handoffs.json").exists() else {"runs": [], "requests": []}
                reqs = list(reversed(h.get("requests", [])))
                latest = (IMPROVE / reqs[0]["file"]).read_text(encoding="utf-8") if reqs and (IMPROVE / reqs[0]["file"]).exists() else ""
                all_runs = sorted(d.name for d in RUNS.glob("*/") if (d / "meta.json").exists())
                # ★ 2026-10-10 採点しない試合・記録中や分析中の試合は改善に回さない
                skipped = panel.unscored_skipped_runs() | panel.busy_runs()
                self._send(200, {"requests": reqs, "latest_md": latest, "improving": bool(panel.improving),
                                 "pending_runs": [r for r in all_runs if r not in set(h.get("runs", [])) and r not in skipped]})
            elif self.path.startswith("/improvements/"):
                f = (IMPROVE / self.path[len("/improvements/"):]).resolve()
                if IMPROVE.resolve() not in f.parents or not f.is_file():
                    return self._send(404, {"error": "not found"})
                self._send(200, f.read_bytes(), "text/markdown; charset=utf-8" if f.suffix == ".md" else "application/json")
            elif self.path.startswith("/api/run/"):
                name = self.path.split("/", 3)[3]
                d = (RUNS / name).resolve()
                if RUNS.resolve() not in d.parents or not d.is_dir():
                    return self._send(404, {"error": "not found"})
                rep = (d / "report.md").read_text(encoding="utf-8") if (d / "report.md").exists() else None
                # ★ 2026-10-10 state: この試合の状態 (running / closing / costing / analyzing / done / failed / skipped)
                self._send(200, {"run": name, "report_md": rep, "files": sorted(p.name for p in d.iterdir()),
                                 "analyzing": panel.analyzing == name, "state": panel.run_state(name)})
            elif self.path.startswith("/runs/"):
                f = (RUNS / self.path[len("/runs/"):]).resolve()
                if RUNS.resolve() not in f.parents or not f.is_file():
                    return self._send(404, {"error": "not found"})
                ctype = {".wav": "audio/wav", ".mp4": "video/mp4", ".md": "text/markdown; charset=utf-8",
                         ".json": "application/json", ".csv": "text/csv; charset=utf-8"}.get(f.suffix, "text/plain; charset=utf-8")
                self._send_file(f, ctype)
            elif self.path == "/api/styles":
                self._send(200, {"styles": {k: {"label": v["label"], "prompt": v["prompt"]}
                                            for k, v in load_styles().items()}, "voices": VOICES,
                                 "video_views": VIDEO_VIEWS if TESTER_PY else []})
            else:
                self._send(404, {"error": "not found"})

        def _csrf_reject(self):
            """★ 2026-10-10 (レビュー) よそのページからの操作 (CSRF) を断る。断る理由 (日本語) か None。
            本文は JSON (Content-Type: application/json。ブラウザはよそのページからこれを送る前に OPTIONS で確かめ、この画面は
            答えないので送られない) に限り、Origin が付いていれば localhost / 127.0.0.1 (この画面・Mac の ssh の転送) で、
            Host と同じ時だけ受ける。run_series.py・curl は Origin を付けない。"""
            ctype = (self.headers.get("Content-Type") or "").split(";", 1)[0].strip().lower()
            if ctype != "application/json":
                return "POST は Content-Type: application/json で送ってください (curl なら -H 'Content-Type: application/json')"
            origin = self.headers.get("Origin")
            if origin is None:
                return None
            from urllib.parse import urlsplit  # noqa: PLC0415
            try:
                u = urlsplit(origin.strip())
                host = (u.hostname or "").lower()
            except ValueError:
                u, host = None, ""
            if u is None or u.scheme not in ("http", "https") or host not in ("localhost", "127.0.0.1", "::1"):
                return f"よそのページ ({origin[:80]}) からの操作は受け付けません"
            hh = (self.headers.get("Host") or "").strip().lower()
            if hh and u.netloc.lower() != hh:
                return f"よそのページ ({origin[:80]}) からの操作は受け付けません (Host {hh[:60]} と違います)"
            return None

        def do_POST(self):
            from urllib.parse import unquote  # noqa: PLC0415
            self.path = unquote(self.path.split("?", 1)[0])
            n = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(n) if n > 0 else b""      # 断る時も本文は読み切る (接続を使い回すため)
            bad = self._csrf_reject()
            if bad:
                return self._send(403, {"ok": False, "message": bad})
            try:
                body = json.loads(raw or b"{}")
            except (json.JSONDecodeError, UnicodeDecodeError):
                body = {}
            if not isinstance(body, dict):
                body = {}
            if self.path == "/api/start":
                ok, msg = panel.start(body)
            elif self.path == "/api/stop":            # 「部長だけ停止」(この画面が起動した端末3 は残す。T3_IDLE_STOP_S で止まる)
                ok, msg = panel.stop()
                note = panel.t3_idle_note()         # ★ 2026-10-10 端末3 が OpenAI に接続したまま残る時は、そう知らせる
                if note:
                    msg = panel.message = msg + note
            elif self.path == "/api/backspace":
                ok, msg = panel.backspace()
            elif self.path == "/api/t3stop":
                was_boss = panel.proc is not None
                if was_boss:      # ★ 2026-10-10 音声をヘッドセットに戻すのは端末3 を止めてから
                    panel.stop("端末3 を止めるため、部長も止めました", headset=False)
                by_panel = panel.t3_proc is not None
                panel.stop_t3()
                if was_boss:
                    with panel.lock:
                        panel._to_headset()
                panel.timer_pending = False
                panel._timer_pause()
                panel.end_run("端末3 を停止")
                ok, msg = (True, "端末3 (プログラム) を止めました") if by_panel else \
                    (False, "この画面から起動した端末3 ではないので止めません (ターミナル3 で Ctrl-C してください)")
            elif self.path == "/api/matchstop":      # 試合を止める: 部長・(この画面から起動した) 端末3・タイマー
                # ★ 2026-10-10 {"analyze": false, "reason": "…"}: この試合は分析・採点 (OpenAI) しない (run_series.py が部長の
                #   モデル・動かし方の違いで止める時)。理由は終わった理由 (end_reason) に添える
                reason = " ".join(str(body.get("reason") or "").split())[:80]
                ok, msg = panel.match_stop(analyze=body.get("analyze") is not False, reason=reason)
            elif self.path == "/api/improve":
                ok, msg = panel.improve_async(body.get("mode", "new"))
            elif self.path.startswith("/api/analyze/"):
                d = (RUNS / self.path.split("/", 3)[3]).resolve()
                if RUNS.resolve() not in d.parents or not d.is_dir():
                    return self._send(404, {"error": "not found"})
                panel.analyze_async(d)
                ok, msg = True, f"{d.name} を分析し直しています (1 分ほど)"
            elif self.path == "/api/timer":
                ok, msg = panel.timer_cmd(body.get("action"), body.get("duration"), body.get("boss"))
            elif self.path == "/api/balance":
                import api_cost  # noqa: PLC0415
                try:
                    st = api_cost.set_balance(float(body.get("usd")))
                    ok, msg = True, f"残高 ${st['balance_usd']:.2f} を記録しました ({st['set_time']})。以後の試合の料金を引いていきます"
                except (TypeError, ValueError):
                    ok, msg = False, "残高は数字 (ドル) で入れてください"
            else:
                return self._send(404, {"error": "not found"})
            self._send(200 if ok else 409, {"ok": ok, "message": msg})
    return H


def main():
    ap = argparse.ArgumentParser(description="AI 部長の操作画面 (ターミナル4)")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--bind", default="127.0.0.1", help="既定は GPUサーバー の中だけ (Mac からは ssh の転送で開く)")
    ap.add_argument("--sim-host", default="127.0.0.1")
    a = ap.parse_args()
    panel = Panel(a.sim_host)
    srv = ThreadingHTTPServer((a.bind, a.port), make_handler(panel))

    def bye(*_):
        threading.Thread(target=srv.shutdown, daemon=True).start()
    for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
        signal.signal(sig, bye)
    print(f"[ターミナル4] 操作画面: http://localhost:{a.port}/   (Ctrl-C で終了。終了時は音声をヘッドセットに戻します)", flush=True)
    try:
        srv.serve_forever()
    finally:
        panel.shutdown()
        print("[ターミナル4] 終了しました (音声はヘッドセット、仮想デバイスは外しました)", flush=True)


if __name__ == "__main__":
    sys.exit(main())
