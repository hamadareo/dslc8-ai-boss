#!/usr/bin/env python3
"""試合の録画 (いろいろな視点)。操作画面が試合の始めに起動し、終わりに止める (SIGINT)。

  .venv/bin/python video_recorder.py --out runs/<試合> [--views ego,boss,overview,follow] [--fps 10]

視点:
  ego      店長の視点: sim が配信している一人称カメラ (ZMQ 5555) をそのまま録る (描画しない)
  boss     部長の視点: 部長の頭の位置・向き (sim の b"gq") から描画
  overview 店内全体: 高い所から店全体
  follow   俯瞰: 店長と部長の両方が入るように、二人を真上近くから見下ろして追う
描画する視点は 1 つずつ別のプロセスで、sim の姿勢 (b"xq" 5560 / b"gq" 5564) を読むだけ (sim には何も送らない)。
各視点は <視点>.video.mp4 (音なし・一定 fps) と <視点>.start (最初のコマの時刻) を出す。音声・字幕との合成は
finalize_videos.py が試合の後に行う。描画は重い (1 コマ数十 ms) ので nice +10 で動かす。
"""
import argparse
import base64
import math
import os
import signal
import sys
import time
from multiprocessing import Process
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))   # video_codec

HERE = Path(__file__).resolve().parent
T3_DIR = Path(os.environ.get("T3_DIR") or Path.home() / "dslc8/robot")
SCENE = T3_DIR / "extern/unitree_rl_mjlab/src/assets/robots/unitree_g1/xmls/scene_g1_store.xml"
GUEST_XML = T3_DIR / "src/user_avatar/guest_human.xml"
VIEWS = {"ego": "店長の視点", "boss": "部長の視点", "overview": "店内全体 (横から)", "follow": "俯瞰視点 (二人を追う)"}
OVERVIEW_DIST = float(os.environ.get("AI_BOSS_OVERVIEW_DIST", 9.5))
OVERVIEW_ELEV = float(os.environ.get("AI_BOSS_OVERVIEW_ELEV", -32.0))   # 見下ろす角度 (0 = 真横、-90 = 真上)
RENDER_FPS = float(os.environ.get("AI_BOSS_RENDER_FPS", 5))   # 描画する視点の、1 秒あたりの描画回数
SIZES = {"ego": (512, 512), "boss": (640, 360), "overview": (960, 540), "follow": (640, 360)}   # 店内全体はまとめ動画の大きい画面

STOP = False


def _stop(*_):
    global STOP
    STOP = True


def writer(path, size, fps):
    import video_codec  # noqa: PLC0415    # GPU (h264_nvenc) があれば GPU で圧縮 (CPU の負荷を減らす)
    w = video_codec.write_frames(path, size, fps, crf=26)
    print(f"[video] 圧縮: {video_codec.describe()} ({path.name if hasattr(path, 'name') else path})", flush=True)
    w.send(None)
    return w


def run_ego(out, fps):
    """sim の一人称カメラ (ZMQ 5555, msgpack + JPEG) を録る。"""
    import cv2  # noqa: PLC0415
    import msgpack  # noqa: PLC0415
    import numpy as np  # noqa: PLC0415
    import zmq  # noqa: PLC0415
    signal.signal(signal.SIGINT, _stop)
    signal.signal(signal.SIGTERM, _stop)
    sub = zmq.Context.instance().socket(zmq.SUB)
    sub.setsockopt(zmq.SUBSCRIBE, b"")
    sub.setsockopt(zmq.CONFLATE, 1)
    sub.connect("tcp://127.0.0.1:5555")
    W, H = SIZES["ego"]
    frame = np.zeros((H, W, 3), np.uint8)
    w = writer(out / "ego.video.mp4", (W, H), fps)
    period, nxt, first = 1.0 / fps, time.monotonic(), True
    while not STOP:
        try:
            while True:
                m = msgpack.unpackb(sub.recv(zmq.NOBLOCK), raw=False)
                jpg = base64.b64decode(m["images"]["ego_view"])
                img = cv2.imdecode(np.frombuffer(jpg, np.uint8), cv2.IMREAD_COLOR)
                if img is not None:
                    frame = cv2.resize(img, (W, H))[:, :, ::-1].copy()
        except zmq.Again:
            pass
        except Exception:  # noqa: BLE001
            pass
        if first:
            (out / "ego.start").write_text(f"{time.time():.3f}")
            first = False
        w.send(frame)
        nxt += period
        time.sleep(max(0.0, nxt - time.monotonic()))
    w.close()


def run_render(view, out, fps):
    """sim の姿勢を読んで、MuJoCo で描画して録る (boss / overview / follow)。"""
    import mujoco  # noqa: PLC0415
    import numpy as np  # noqa: PLC0415
    import zmq  # noqa: PLC0415
    signal.signal(signal.SIGINT, _stop)
    signal.signal(signal.SIGTERM, _stop)
    os.nice(10)
    spec = mujoco.MjSpec.from_file(str(SCENE))
    spec.worldbody.add_frame().attach_body(mujoco.MjSpec.from_file(str(GUEST_XML)).worldbody.first_body(), "guest_", "")
    m = spec.compile()
    d = mujoco.MjData(m)
    uid = mujoco.mj_name2id(m, mujoco.mjtObj.mjOBJ_BODY, "user")          # 古い mocap 人形は見えなくする
    if uid >= 0:
        for gi in range(m.ngeom):
            if m.geom_bodyid[gi] == uid:
                m.geom_rgba[gi, 3] = 0.0
    gb = m.joint("guest_hroot").qposadr[0]
    gj = []
    for k in ("neck", "neck_yaw", "hip_l", "knee_l", "hip_r", "knee_r", "sho_l", "sho_r", "elb_l", "elb_r"):
        try:
            gj.append(int(m.joint(f"guest_{k}").qposadr[0]))
        except Exception:  # noqa: BLE001
            gj.append(-1)
    if view == "boss":       # 部長の視点: 部長自身の頭や体が映り込まないように、部長の体は描かない
        for gi in range(m.ngeom):
            if m.body(m.geom_bodyid[gi]).name.startswith("guest_"):
                m.geom_rgba[gi, 3] = 0.0
    W, H = SIZES[view]
    r = mujoco.Renderer(m, H, W)
    cam = mujoco.MjvCamera()
    cam.type = mujoco.mjtCamera.mjCAMERA_FREE
    ctx = zmq.Context.instance()
    xs = ctx.socket(zmq.SUB)
    xs.setsockopt(zmq.SUBSCRIBE, b"xq")
    xs.setsockopt(zmq.CONFLATE, 1)
    xs.connect("tcp://127.0.0.1:5560")
    gs = ctx.socket(zmq.SUB)
    gs.setsockopt(zmq.SUBSCRIBE, b"gq")
    gs.setsockopt(zmq.CONFLATE, 1)
    gs.connect("tcp://127.0.0.1:5564")
    w = writer(out / f"{view}.video.mp4", (W, H), fps)
    period, nxt, first = 1.0 / fps, time.monotonic(), True
    az_s = None
    # この PC の描画はソフトウェア (1 コマ 0.1〜0.6 秒)。影と映り込みを切ると約 0.11 秒。描画は RENDER_FPS 回/秒に抑え、
    #   その間は直前の絵を繰り返して、動画は一定の fps・正しい長さに保つ (遅れても時間がずれない)
    render_fps = float(os.environ.get("AI_BOSS_OVERVIEW_RENDER_FPS", 4)) if view == "overview" else RENDER_FPS   # 大きい分だけ控えめに
    render_every, last_render, img = 1.0 / render_fps, 0.0, None
    while not STOP:
        try:
            arr = np.frombuffer(xs.recv(zmq.NOBLOCK)[2:], np.float32)
            if len(arr) >= 43:
                d.qpos[0:29] = arr[0:29]
                d.qpos[29:36] = arr[36:43]
        except zmq.Again:
            pass
        try:
            g = np.frombuffer(gs.recv(zmq.NOBLOCK)[2:], np.float32)
            if len(g) >= 17:
                d.qpos[gb:gb + 7] = g[0:7]
                for j, adr in enumerate(gj):
                    if adr >= 0:
                        d.qpos[adr] = g[7 + j]
        except zmq.Again:
            pass
        mujoco.mj_forward(m, d)
        rx, ry = float(d.qpos[0]), float(d.qpos[1])
        bx, by = float(d.qpos[gb]), float(d.qpos[gb + 1])
        qw, qz = float(d.qpos[gb + 3]), float(d.qpos[gb + 6])
        byaw = 2 * math.atan2(qz, qw)
        if view == "boss":
            neck_yaw = float(d.qpos[gj[1]]) if gj[1] >= 0 else 0.0
            yaw = byaw + neck_yaw
            cam.lookat[:] = [bx + math.cos(yaw) * 0.6, by + math.sin(yaw) * 0.6, 1.45]
            cam.distance, cam.azimuth, cam.elevation = 0.6, math.degrees(yaw), -8.0
        elif view == "overview":
            # 店の手前側 (下側の壁の側) から横に見る: 左 = 入口、右 = 奥、店全体が横に入る (利用者「横から見たい」)
            cam.lookat[:] = [4.4, 0.6, 0.3]
            cam.distance, cam.azimuth, cam.elevation = OVERVIEW_DIST, 90.0, OVERVIEW_ELEV
        else:   # follow (俯瞰): 二人の中点を真上近くから見下ろして追う。向きは店内全体と同じ (左 = 入口)。
            #   二人が離れたら引いて、両方が画面に入るように (急に寄ったり引いたりしないよう、ゆっくり合わせる)
            mx, my = (rx + bx) / 2, (ry + by) / 2
            sep = math.hypot(bx - rx, by - ry)
            want = 3.0 + 1.6 * sep
            az_s = want if az_s is None else az_s + 0.15 * (want - az_s)      # (az_s を距離の平滑に使う)
            cam.lookat[:] = [mx, my, 0.4]
            cam.distance, cam.azimuth, cam.elevation = az_s, 90.0, -78.0
        if img is None or time.monotonic() - last_render >= render_every:
            r.update_scene(d, camera=cam)
            r.scene.flags[mujoco.mjtRndFlag.mjRND_SHADOW] = 0
            r.scene.flags[mujoco.mjtRndFlag.mjRND_REFLECTION] = 0
            img = r.render()
            last_render = time.monotonic()
        if first:
            (out / f"{view}.start").write_text(f"{time.time():.3f}")
            first = False
            nxt = time.monotonic()
        w.send(img)
        nxt += period
        while nxt < time.monotonic() - period:      # 遅れた分は直前の絵で埋める (動画の長さ = 実際の時間)
            w.send(img)
            nxt += period
        time.sleep(max(0.0, nxt - time.monotonic()))
    w.close()


def main():
    ap = argparse.ArgumentParser(description="試合の録画 (いろいろな視点)")
    ap.add_argument("--out", required=True)
    ap.add_argument("--views", default="ego,boss,overview,follow")
    ap.add_argument("--fps", type=float, default=10.0)
    a = ap.parse_args()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    views = [v for v in a.views.split(",") if v in VIEWS]
    procs = []
    for v in views:
        p = Process(target=run_ego if v == "ego" else run_render, args=((out, a.fps) if v == "ego" else (v, out, a.fps)),
                    daemon=False)
        p.start()
        procs.append(p)
    signal.signal(signal.SIGINT, _stop)
    signal.signal(signal.SIGTERM, _stop)
    print(f"[録画] {', '.join(VIEWS[v] for v in views)} を {a.fps:.0f}fps で録画しています → {out}", flush=True)
    while not STOP and any(p.is_alive() for p in procs):
        time.sleep(0.3)
    for p in procs:
        if p.is_alive():
            os.kill(p.pid, signal.SIGINT)
    for p in procs:
        p.join(timeout=20)
        if p.is_alive():
            p.kill()
    print("[録画] 止めました", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
