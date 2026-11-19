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
RUNS = HERE / "runs"
IMPROVE = HERE / "improvements"
T3_DIR = Path(os.environ.get("T3_DIR") or Path.home() / "dslc8/robot")
TESTER_PY = str(HERE / ".venv/bin/python") if (HERE / ".venv/bin/python").exists() else None   # 録画用 (mujoco・ffmpeg)
VIDEO_VIEWS = ["ego", "boss", "overview", "follow"]
VOICES = ["ash", "echo", "ballad", "verse", "sage", "cedar", "alloy", "coral", "marin", "shimmer"]
os.environ.setdefault("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}")

# ★ 2026-10-10 試合ごとに端末3 に渡す環境変数 (run_series.py の --t3-env / --ab。例: VOICE_LULL_PLAYFUL=0 と既定の A/B)。
#   シェルは通さず Popen の env に足すだけだが、名前と値の文字を限る (名前 = 大文字・数字・_ で端末3 の設定の接頭辞、
#   値 = 英数字と . , : / + - _ だけ)。音声のつなぎ (仮想デバイス) にかかわる物は変えさせない (run_series.py も同じ決まり)
T3_ENV_KEY = re.compile(r"^[A-Z][A-Z0-9_]{0,63}$")
T3_ENV_VAL = re.compile(r"^[A-Za-z0-9_.,:/+\-]{0,128}$")
T3_ENV_PREFIXES = ("VOICE_", "LIVE_", "MJLAB_", "TOUR_", "DSLC8_", "REC_")
T3_ENV_DENY = ("VOICE_AUDIO_BACKEND", "VOICE_MIC_DEVICE", "VOICE_SPEAKER_DEVICE", "VOICE_PIPEWIRE_")
T3_AB_SERIES = re.compile(r"^[A-Za-z0-9_\-]{1,40}$")
FEATURES = ["t3_env", "matchstop_no_analysis"]      # run_series.py が操作画面の版を確かめる (古い画面は t3_env を黙って捨てる)


def clean_t3_env(d):
    """端末3 に渡す環境変数 {名前: 値} を確かめて返す (空なら {})。だめなら ValueError (日本語の理由)。"""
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
        if not T3_ENV_KEY.match(k):
            raise ValueError(f"名前 {k!r} に使えない文字があります (大文字・数字・_ だけ)")
        if not k.startswith(T3_ENV_PREFIXES) or k.startswith(T3_ENV_DENY):
            raise ValueError(f"{k} は渡せません (渡せるのは {' '.join(T3_ENV_PREFIXES)} で始まる端末3 の設定。音声のつなぎは除く)")
        if not T3_ENV_VAL.match(v):
            raise ValueError(f"{k} の値 {v!r} に使えない文字があります (英数字と . , : / + - _ だけ、128 字まで)")
        out[k] = v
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
        if not isinstance(ab, dict) or ab.get("arm") not in ("A", "B") or not T3_AB_SERIES.match(str(ab.get("series") or "")):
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
                d = {"t": round(time.time(), 1), **self._gpu(), **self._cpu()}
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
        self.analyzing = None          # 分析中の試合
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
            "terminal3": {"dir": str(T3_DIR), "branch": git("branch", "--show-current"),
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
        self.event("run_start", settings=cfg)
        return d

    def end_run(self, why):
        """録音を止めて wav に、端末3 の記録を複製し、一覧 (runs/index.csv) に 1 行足す。"""
        run, self.run = self.run, None
        if not run:
            return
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
        if run.get("no_analysis"):         # ★ 2026-10-10 run_series.py が部長のモデル等の違いで止めた試合: 採点 (OpenAI) しない
            self._event_to(d, "analysis_skipped", reason=why)
            return
        self.analyze_async(d)

    def improve_async(self, mode):
        """「分析して改善に回す」: improve_request.py を裏で動かす (分析していない試合は先に分析)。"""
        if self.improving:
            return False, "改善依頼書を作っている最中です"
        args = [PY, str(HERE / "improve_request.py")] + (["--all"] if mode == "all" else [])
        def _go():
            self.improving = time.time()
            self.event("improve_start", mode=mode)
            IMPROVE.mkdir(exist_ok=True)
            try:
                with open(IMPROVE / "last_run.log", "w", encoding="utf-8") as f:
                    r = subprocess.run(args, stdout=f, stderr=subprocess.STDOUT, timeout=1800)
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

    def analyze_async(self, d):
        """試合が終わったら、裏で分析・採点 (analyze_run.py) と全試合のまとめ (compare_runs.py) を作る。"""
        def _go():
            self.analyzing = d.name
            try:
                with open(d / "analysis.log", "w", encoding="utf-8") as f:
                    if TESTER_PY and any(d.glob("*.video.mp4")):
                        subprocess.run([TESTER_PY, str(HERE / "finalize_videos.py"), str(d)], stdout=f,
                                       stderr=subprocess.STDOUT, timeout=900)
                    subprocess.run([PY, str(HERE / "analyze_run.py"), str(d)], stdout=f, stderr=subprocess.STDOUT,
                                   timeout=900)
                    subprocess.run([PY, str(HERE / "compare_runs.py")], stdout=f, stderr=subprocess.STDOUT, timeout=120)
                    # 試合ごとの OpenAI の料金 (見積もり) と残高 (api_cost.py)。予想外なら画面と run_series が知らせる
                    subprocess.run([PY, str(HERE / "api_cost.py"), str(d)], stdout=f, stderr=subprocess.STDOUT, timeout=120)
            except Exception as e:  # noqa: BLE001
                self.event("error", where="analyze", error=str(e))
            finally:
                self.analyzing = None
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
    def start(self, cfg):
        with self.lock:
            if self.proc and self.proc.poll() is None:
                return False, "すでに部長が動いています"
            try:                                   # ★ 2026-10-10 端末3 に渡す環境変数 (A/B) を確かめる
                cfg = clean_match_cfg(cfg)
            except ValueError as e:
                return False, f"端末3 の環境変数: {e}"
            state, ready = self.t3_state()
            if (cfg.get("t3_env") or cfg.get("ab")) and state != "未起動" and not self._t3_ours():
                # 動いている端末3 には環境変数を渡せない (A/B の腕が混ざる)。この画面がこの試合のために起動した端末3 なら渡してある
                return False, "端末3 がすでに動いているので、端末3 の環境変数 (A/B) を渡せません。端末3 を止めてから始めてください"
            if not ready:
                if not self.run:
                    self.begin_run(dict(cfg))
                self.launch_t3(cfg.get("t3_env"))
                self.pending_boss = dict(cfg)
                self.message = "端末3 (プログラム) を起動しています。準備ができたら部長が始まります"
                return True, self.message
            styles = load_styles()
            style = cfg.get("style") or "standard"
            if style not in styles:
                return False, f"未知の性格パターン: {style}"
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
            self.proc = subprocess.Popen(args, stdout=out, stderr=subprocess.STDOUT, start_new_session=True)
            self.session = {"style": style, "label": styles[style]["label"], "started": time.time(),
                            "duration": dur}
            if self.timer["start"]:     # タイマー (試合) が動いている: 残り時間で部長も終わる
                self.timer["auto"] = False
            else:
                self.timer = {"duration": dur, "start": None, "acc": 0.0, "auto": True, "done": False}
            self.message = f"部長 ({styles[style]['label']}) を開始しました。店長の前まで歩いてから話し始めます"
            return True, self.message

    def stop(self, why="停止しました"):
        with self.lock:
            p = self.proc
            if p and p.poll() is None:
                try:
                    os.killpg(p.pid, signal.SIGINT)
                except OSError:
                    pass
                try:
                    p.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    os.killpg(p.pid, signal.SIGKILL)
            self.proc = None
            self._to_headset()
            self._timer_pause()
            self.message = why
            self.event("boss_stop", reason=why)
            if not (self.t3_proc and self.t3_proc.poll() is None):
                self.end_run(why)
            return True, why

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
                        "端末3 は会話の続きのままなので、新しい試合は端末3 を起動し直してください")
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
                ok, msg = self.start(cfg)
                if not ok:
                    self.message = msg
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
                self.start(cfg)
            if t["start"] and self._timer_elapsed() >= t["duration"] and not t["done"]:
                t["done"] = True
                self._timer_pause()
                m, sec = divmod(int(round(t["duration"])), 60)
                if running:
                    self.stop(f"{m}分{sec:02d}秒経過: 部長を止めました")
                self.event("time_up", duration=t["duration"])
                if self.t3_proc is not None:
                    self.stop_t3()
                    self.message = f"{m}分{sec:02d}秒経過: 端末3 (プログラム) を止めました" + ("・部長も止めました" if running else "")
                elif not running:
                    self.message = "タイマー: 時間になりました"
                self.end_run(f"{m}分{sec:02d}秒経過")
            if self.proc is not None and self.proc.poll() is not None:     # 部長が自分で終わった
                with self.lock:
                    self.proc = None
                    self._to_headset()
                    self._timer_pause()
                    self.message = "部長の回が終わりました (音声はヘッドセットに戻しました)"
                    self.event("boss_exit")
                if not (self.t3_proc and self.t3_proc.poll() is None) and not self.timer["start"]:
                    self.end_run("部長の回が終わりました")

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
                "save_note": os.environ.get("AI_BOSS_SAVE_NOTE") or f"GPUサーバー の {RUNS}/", "pos": pos, "improving": bool(self.improving), "analyzing": self.analyzing, "run_dir": str(self.run["dir"]) if self.run else None, "last_run_dir": getattr(self, "last_run_dir", None),
                "running": running, "session": self.session, "message": self.message,
                "t3": t3, "t3_ready": ready, "t3_by_panel": self.t3_proc is not None and self.t3_proc.poll() is None,
                "t3_lines": t3_lines,
                "audio": {"sink": sh("pactl", "get-default-sink"), "source": sh("pactl", "get-default-source")},
                "timer": {"elapsed": el, "duration": self.timer["duration"], "running": bool(self.timer["start"]),
                          "done": self.timer["done"]},
                "boss": st if (st and running) else None, "log": log_lines}

    def shutdown(self):
        self.stop("パネルを閉じました")
        self.stop_t3()
        self.end_run("パネルを閉じました")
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
                self._send(200, {"requests": reqs, "latest_md": latest, "improving": bool(panel.improving),
                                 "pending_runs": [r for r in all_runs if r not in set(h.get("runs", []))]})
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
                self._send(200, {"run": name, "report_md": rep, "files": sorted(p.name for p in d.iterdir()),
                                 "analyzing": panel.analyzing == name})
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

        def do_POST(self):
            from urllib.parse import unquote  # noqa: PLC0415
            self.path = unquote(self.path.split("?", 1)[0])
            n = int(self.headers.get("Content-Length") or 0)
            try:
                body = json.loads(self.rfile.read(n) or b"{}")
            except json.JSONDecodeError:
                body = {}
            if self.path == "/api/start":
                ok, msg = panel.start(body)
            elif self.path == "/api/stop":
                ok, msg = panel.stop()
            elif self.path == "/api/backspace":
                ok, msg = panel.backspace()
            elif self.path == "/api/t3stop":
                if panel.proc:
                    panel.stop("端末3 を止めるため、部長も止めました")
                by_panel = panel.t3_proc is not None
                panel.stop_t3()
                panel.timer_pending = False
                panel._timer_pause()
                panel.end_run("端末3 を停止")
                ok, msg = (True, "端末3 (プログラム) を止めました") if by_panel else \
                    (False, "この画面から起動した端末3 ではないので止めません (ターミナル3 で Ctrl-C してください)")
            elif self.path == "/api/matchstop":      # 試合を止める: 部長・(この画面から起動した) 端末3・タイマー
                # ★ 2026-10-10 {"analyze": false, "reason": "…"}: この試合は分析・採点 (OpenAI) しない (run_series.py が部長の
                #   モデル・動かし方の違いで止める時)。理由は終わった理由 (end_reason) に添える
                reason = " ".join(str(body.get("reason") or "").split())[:80]
                note = f" ({reason})" if reason else ""
                if body.get("analyze") is False and panel.run:
                    panel.run["no_analysis"] = True
                if panel.proc:
                    panel.stop("試合を止めました" + note)
                panel.event("match_stop", **({"reason": reason} if reason else {}),
                            **({"analyze": False} if body.get("analyze") is False else {}))
                panel.stop_t3()
                panel.timer_pending = False
                panel.pending_boss = None
                panel._timer_pause()
                panel.end_run("試合を止めた" + note)
                panel.message = "試合を止めました (音声はヘッドセットに戻しました)"
                ok, msg = True, panel.message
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
