#!/usr/bin/env python3
"""試合の録画の仕上げ: 視点ごとの動画に音声を付け、4 視点をまとめた動画 (字幕・時計つき) を作る。

  .venv/bin/python finalize_videos.py runs/<試合>

入力 (video_recorder.py の出力): <視点>.video.mp4 / <視点>.start、試合の音声 both_L_boss_R_robot.wav
出力:
  video_<視点>.mp4        視点ごと (音声つき: 左 = 部長 / 右 = 店長)
  video_all.mp4           見やすい 1 本 (左に店内全体を大きく、右に店長の視点・部長の視点・俯瞰視点、下に字幕、上に経過時間。
                          話している人の画面は枠が光る) + 音声 (compose_video.py)
  video_subtitles.ass     字幕 (他の動画プレイヤーでも使える)
"""
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import imageio_ffmpeg

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from analyze_run import conversation_items, t0_wall_of  # noqa: E402

FF = imageio_ffmpeg.get_ffmpeg_exe()
VIEWS = ["ego", "boss", "follow", "overview"]     # 4 分割の並び (左上・右上・左下・右下)
LABEL = {"ego": "店長の視点", "boss": "部長の視点", "follow": "俯瞰視点", "overview": "店内全体 (横から)"}
FONT_DIR = "/usr/share/fonts/opentype/noto"


def run(cmd):
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError(r.stderr[-1500:])


def duration(path):
    r = subprocess.run([FF, "-i", str(path)], capture_output=True, text=True)
    for line in r.stderr.splitlines():
        if "Duration:" in line:
            h, m, s = line.split("Duration:")[1].split(",")[0].strip().split(":")
            return int(h) * 3600 + int(m) * 60 + float(s)
    return 0.0


def ass_time(t):
    t = max(0.0, t)
    return f"{int(t // 3600)}:{int(t % 3600 // 60):02d}:{t % 60:05.2f}"


def ass_escape(s):
    return s.replace("\\", "＼").replace("{", "｛").replace("}", "｝").replace("\n", " ")


def make_ass(path, items, t0_video, t0_wall, total, labels=True):
    """字幕: 下に部長・店長の発言、上に経過時間、各画面の隅に視点の名前。"""
    L = ["[Script Info]", "ScriptType: v4.00+", "PlayResX: 1280", "PlayResY: 720", "WrapStyle: 0", "",
         "[V4+ Styles]",
         "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, "
         "Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding",
         "Style: Boss,Noto Sans CJK JP,26,&H00F4D8FF,&H000000FF,&H00200A30,&HA0000000,1,0,0,0,100,100,0,0,3,2,0,1,30,30,24,1",
         "Style: Robot,Noto Sans CJK JP,26,&H00F5F0B8,&H000000FF,&H00302008,&HA0000000,1,0,0,0,100,100,0,0,3,2,0,3,30,30,24,1",
         "Style: Info,Noto Sans CJK JP,20,&H00E0E0E0,&H000000FF,&H00000000,&H80000000,0,0,0,0,100,100,0,0,3,1,0,2,30,30,70,1",
         "Style: Clock,Noto Sans CJK JP,30,&H00FFFFFF,&H000000FF,&H00000000,&H90000000,1,0,0,0,100,100,0,0,3,2,0,5,10,10,8,1",
         "Style: Label,Noto Sans CJK JP,18,&H00FFFFFF,&H000000FF,&H00000000,&H90000000,1,0,0,0,100,100,0,0,3,1,0,7,8,8,6,1",
         "", "[Events]", "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text"]
    off = (t0_wall - t0_video) if t0_wall else 0.0        # 会話の経過秒 → 動画の秒
    for s in range(int(total) + 1):                        # 経過時間 (部長の最初の一言から)
        e = s - off
        if e >= 0:
            L.append(f"Dialogue: 0,{ass_time(s)},{ass_time(s + 1)},Clock,,0,0,0,,{{\\pos(640,360)}}{int(e // 60)}:{int(e % 60):02d}")
    if labels:
        for i, v in enumerate(VIEWS):
            x, y = (i % 2) * 640 + 8, (i // 2) * 360 + 6
            L.append(f"Dialogue: 0,{ass_time(0)},{ass_time(total)},Label,,0,0,0,,{{\\pos({x},{y})}}{LABEL[v]}")
    speech = [(t, who, txt) for t, who, txt in items if who in ("部長", "店長")]
    for i, (t, who, txt) in enumerate(speech):
        st = t + off
        if who == "部長":                     # 部長の記録の時刻は話し終わり: 話した長さ (およそ 7 字/秒) だけ前へ
            st -= min(12.0, len(txt) / 7.0)
        nxt = next((t2 + off for t2, w2, _ in speech[i + 1:] if w2 == who), None)
        en = max(st + 2.5, min(st + max(3.0, len(txt) / 6.0 + 1.5), (nxt or 1e9) - 0.1))
        style = "Boss" if who == "部長" else "Robot"
        L.append(f"Dialogue: 1,{ass_time(st)},{ass_time(en)},{style},,0,0,0,,{who}: {ass_escape(txt)}")
    for t, who, txt in items:
        if who == "部長の動き":
            L.append(f"Dialogue: 0,{ass_time(t + off)},{ass_time(t + off + 3)},Info,,0,0,0,,部長の動き: {ass_escape(txt)}")
    Path(path).write_text("\n".join(L) + "\n", encoding="utf-8")


VIDEOS = HERE / "videos"      # 動画はここに 1 か所にまとめる (試合フォルダの動画と同じデータへのハードリンク。容量は増えない)
FILE_LABEL = {"all": "まとめ", "ego": "店長の視点", "boss": "部長の視点", "follow": "俯瞰視点", "overview": "店内全体"}


def video_name(run_name, meta, view):
    """videos/ でのファイル名: 日付_時刻_部長の性格_視点.mp4"""
    date_time = "_".join(run_name.split("_")[:2])
    style = ((meta.get("style_def") or {}).get("label") or meta.get("style") or "").split(" (")[0]
    style = re.sub(r"[\\/:*?\"<>| ・]", "", style)
    return f"{date_time}_{style}_{FILE_LABEL[view]}.mp4"


def collect(d, meta):
    """試合フォルダの完成した動画を videos/ に集める。"""
    VIDEOS.mkdir(exist_ok=True)
    for v in FILE_LABEL:
        src = d / f"video_{v}.mp4"
        if not src.exists():
            continue
        dst = VIDEOS / video_name(d.name, meta, v)
        dst.unlink(missing_ok=True)
        try:
            os.link(src, dst)
        except OSError:
            shutil.copy2(src, dst)


def finalize(run_dir):
    d = Path(run_dir).resolve()
    meta = json.loads((d / "meta.json").read_text(encoding="utf-8"))
    audio_start = float(meta["started_wall"])
    wav = d / "both_L_boss_R_robot.wav"
    views = [v for v in VIEWS if (d / f"{v}.video.mp4").exists() and (d / f"{v}.start").exists()]
    if not views:
        print("[動画] 録画がありません")
        return 1
    starts = {v: float((d / f"{v}.start").read_text()) for v in views}
    made = []
    # 利用者 2026-10-09「ビデオ録画の保存はまとめだけでいい」: 既定はまとめの 1 本 (video_all.mp4) だけ残す。
    #   視点ごとの動画も残す時は AI_BOSS_KEEP_VIEWS=1
    keep_views = os.environ.get("AI_BOSS_KEEP_VIEWS", "0").strip() in ("1", "on", "true")
    for v in (views if keep_views else []):   # 視点ごとに音声を付ける
        out = d / f"video_{v}.mp4"
        cmd = [FF, "-y", "-v", "error", "-i", str(d / f"{v}.video.mp4")]
        if wav.exists():
            cmd += ["-ss", f"{max(0.0, starts[v] - audio_start):.3f}", "-i", str(wav), "-map", "0:v", "-map", "1:a",
                    "-c:a", "aac", "-b:a", "128k", "-shortest"]
        cmd += ["-c:v", "copy", "-movflags", "+faststart", str(out)]
        run(cmd)
        made.append(out.name)
    # 4 視点をまとめる (そろっていない視点は黒で埋める)
    T = max(starts.values())
    total = min(duration(d / f"{v}.video.mp4") - (T - starts[v]) for v in views)
    conv = [json.loads(l) for l in (d / "conversation.jsonl").read_text(encoding="utf-8").splitlines()
            if l.strip()] if (d / "conversation.jsonl").exists() else []
    t0w = t0_wall_of(d)
    items = conversation_items(d, conv, t0w) if conv else []
    ass = d / "video_subtitles.ass"
    make_ass(ass, items, T, t0w, total)
    # 見やすい 1 本 (compose_video.py): 店内全体を大きく・3 視点を横に・字幕の欄・話している人の枠・経過時間
    from analyze_run import speech_segments  # noqa: PLC0415
    from compose_video import compose  # noqa: PLC0415
    segs = {}
    for k, f in (("boss", "boss_voice.wav"), ("robot", "robot_voice.wav")):
        sg, _ = speech_segments(d / f)
        segs[k] = [(audio_start + a, audio_start + b) for a, b in sg]
    try:
        compose(d, views, starts, T, total, segs, items, t0w, meta, wav if wav.exists() else None, ffmpeg=FF)
        made.append("video_all.mp4")
        if not keep_views and (d / "video_all.mp4").exists():
            for v in views:                    # まとめができたら、元の録画 (視点ごと) は消す
                (d / f"{v}.video.mp4").unlink(missing_ok=True)
    except Exception as e:  # noqa: BLE001
        print("[動画] まとめの動画に失敗 (元の録画は残します):", e)
    collect(d, meta)
    print(f"[動画] {d.name}: {', '.join(made)} ({total:.0f} 秒)")
    return 0


if __name__ == "__main__":
    if sys.argv[1] == "--collect-all":        # これまでの試合の動画も videos/ に集める
        for rd in sorted((HERE / "runs").glob("*/")):
            if (rd / "meta.json").exists():
                collect(rd.resolve(), json.loads((rd / "meta.json").read_text(encoding="utf-8")))
        print(f"[動画] {VIDEOS}: {len(list(VIDEOS.glob('*.mp4')))} 本")
        sys.exit(0)
    sys.exit(finalize(sys.argv[1]))
