#!/usr/bin/env python3
"""video_all.mp4 (見やすい 1 本) を作る。finalize_videos.py から呼ぶ。

画面 (1600x900):
  上の帯   試合の情報 (日時・部長のタイプ・端末3 の版) と経過時間、下に進み具合のバー
  左の大   店内全体 (横から)
  右の列   店長の視点 / 部長の視点 / 俯瞰視点
  左下     字幕 (直近の発言をチャットのように。部長 = 紫・左 / 店長 = 水色・右) と部長の動き
  話している人の画面 (部長の視点 / 店長の視点) は枠が光る (録音の声の区間から)
"""
import json
import subprocess
from pathlib import Path

import imageio_ffmpeg
import numpy as np
from PIL import Image, ImageDraw, ImageFont

W, H = 1600, 900
BG = (14, 17, 23)
CARD = (24, 28, 37)
LINE = (44, 50, 62)
FG = (232, 235, 241)
MUTED = (150, 158, 175)
BOSS = (178, 140, 245)
BOSS_SOFT = (52, 40, 78)
ROBOT = (78, 197, 214)
ROBOT_SOFT = (22, 56, 64)
ACCENT = (107, 156, 255)
FONT_R = "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc"
FONT_B = "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc"
LABEL = {"ego": "店長の視点", "boss": "部長の視点", "follow": "俯瞰視点 (二人を追う)", "overview": "店内全体 (横から)"}

# 置き場所 (x, y, 幅, 高さ)
MAIN = (16, 84, 1080, 608)
SIDE_SLOTS = [(1112, 84, 472, 265), (1112, 359, 472, 265), (1112, 634, 472, 250)]
SUBS = (16, 704, 1080, 180)


def font(path, size):
    return ImageFont.truetype(path, size, index=0)


def wrap(draw, text, f, width, max_lines):
    lines, cur = [], ""
    for ch in text:
        if draw.textlength(cur + ch, font=f) > width:
            lines.append(cur)
            cur = ch
            if len(lines) == max_lines:
                break
        else:
            cur += ch
    else:
        lines.append(cur)
        return lines
    lines[-1] = lines[-1][:-1] + "…"
    return lines


def fit(img, w, h, crop_square_to_wide=False):
    if crop_square_to_wide and img.width == img.height:        # 一人称の正方形は真ん中を横長に切り出す
        ch = int(img.width * h / w)
        top = (img.height - ch) // 2
        img = img.crop((0, top, img.width, top + ch))
    return img.resize((w, h), Image.BILINEAR)


def mmss(s):
    s = max(0, int(s))
    return f"{s // 60}:{s % 60:02d}"


def compose(d, views, starts, T, total, speech, items, t0_wall, meta, wav, fps=10, ffmpeg=None):
    """views: 録れている視点 / starts: 各視点の最初のコマの時刻 / T: 動画の 0 秒の時刻 / speech: {"boss"/"robot": [(開始時刻, 終了時刻)] 壁時計}
    items: [(会話の経過秒, 誰, 文)] / t0_wall: 会話の 0:00 の時刻。"""
    ff = ffmpeg or imageio_ffmpeg.get_ffmpeg_exe()
    d = Path(d)
    fr, fb = font(FONT_R, 22), font(FONT_B, 22)
    f_small, f_label = font(FONT_R, 16), font(FONT_B, 16)
    f_clock, f_title = font(FONT_B, 34), font(FONT_B, 20)
    # 大きい画面 = 店内全体 (無ければ俯瞰)。右の列 = 店長の視点・部長の視点・俯瞰視点 (利用者「店内全体をメインの大きいところに」)
    main_view = "overview" if "overview" in views else ("follow" if "follow" in views else views[0])
    side_views = [v for v in ("ego", "boss", "follow", "overview") if v in views and v != main_view][:3]
    boxes = {main_view: MAIN}
    for v, slot in zip(side_views, SIDE_SLOTS):
        boxes[v] = slot
    readers, sizes, last = {}, {}, {}
    for v in views:
        r = imageio_ffmpeg.read_frames(str(d / f"{v}.video.mp4"))
        m = next(r)
        sizes[v] = tuple(m["size"])
        for _ in range(max(0, round((T - starts[v]) * fps))):      # 遅く始まった視点に合わせて頭を捨てる
            next(r, None)
        readers[v] = r
        last[v] = None
    # 変わらない部分 (背景・枠・名前)
    base = Image.new("RGB", (W, H), BG)
    dr = ImageDraw.Draw(base)
    dr.rectangle((0, 0, W, 64), fill=CARD)
    style = (meta.get("style_def") or {}).get("label", meta.get("style", ""))
    t3 = meta.get("terminal3", {})
    started = meta.get("started", "")
    dr.text((20, 10), "AI部長テスト", font=f_title, fill=FG)
    dr.text((20, 36), f"{started[5:16].replace('-', '/')}   部長: {style}   端末3: {t3.get('branch', '?')}@{str(t3.get('head', ''))[:7]}",
            font=f_small, fill=MUTED)
    for v, (x, y, w, h) in boxes.items():
        dr.rounded_rectangle((x - 2, y - 2, x + w + 2, y + h + 2), radius=10, fill=LINE)
    sx, sy, sw_, sh_ = SUBS
    dr.rounded_rectangle((sx, sy, sx + sw_, sy + sh_), radius=12, fill=CARD)
    match_len = float((meta.get("settings") or {}).get("duration") or 300)
    speech_w = {k: [(a, b) for a, b in v] for k, v in speech.items()}
    flat = lambda s: " ".join(str(s).split())      # 改行を含む発言 (部長の 2 段落の返事など) も 1 行に   # noqa: E731
    talk_items = [(t0_wall + t, who, flat(txt)) for t, who, txt in items if who in ("部長", "店長")] if t0_wall else []
    moves = [(t0_wall + t, flat(txt)) for t, who, txt in items if who == "部長の動き"] if t0_wall else []
    tmp = d / "video_all.noaudio.mp4"
    import video_codec  # noqa: PLC0415     # GPU (h264_nvenc) があれば GPU で圧縮
    wr = video_codec.write_frames(tmp, (W, H), fps, crf=23)
    wr.send(None)
    n = int(total * fps)
    for i in range(n):
        now = T + i / fps
        frame = base.copy()
        dw = ImageDraw.Draw(frame)
        for v, (x, y, w, h) in boxes.items():
            raw = next(readers[v], None)
            if raw is not None:
                last[v] = raw
            if last[v] is None:
                continue
            img = Image.frombytes("RGB", sizes[v], last[v])
            frame.paste(fit(img, w, h, crop_square_to_wide=(v == "ego")), (x, y))
        talking = {k: any(a <= now <= b for a, b in speech_w.get(k, [])) for k in ("boss", "robot")}
        for v, (x, y, w, h) in boxes.items():
            hot = (v == "boss" and talking["boss"]) or (v == "ego" and talking["robot"])
            col = BOSS if v == "boss" else ROBOT if v == "ego" else None
            if hot and col:
                dw.rounded_rectangle((x - 4, y - 4, x + w + 4, y + h + 4), radius=12, outline=col, width=4)
            label = LABEL[v] + ("  ● 話しています" if hot else "")
            tw = dw.textlength(label, font=f_label)
            dw.rounded_rectangle((x + 8, y + 8, x + 8 + tw + 16, y + 34), radius=7, fill=(0, 0, 0))
            dw.text((x + 16, y + 10), label, font=f_label, fill=col if hot else FG)
        # 経過時間 (会話の 0:00 = 部長の最初の一言から) と進み具合
        if t0_wall and now >= t0_wall:
            el = now - t0_wall
            txt = f"{mmss(el)} / {mmss(match_len)}"
            frac = min(1.0, el / match_len)
        else:
            txt, frac = "準備中", 0.0
        tw = dw.textlength(txt, font=f_clock)
        dw.text((W - 24 - tw, 10), txt, font=f_clock, fill=FG)
        dw.rectangle((0, 64, W, 69), fill=LINE)
        dw.rectangle((0, 64, int(W * frac), 69), fill=ACCENT if frac < 0.9 else (230, 167, 74))
        # 話している人 (上の帯の真ん中)
        who = "部長が話しています" if talking["boss"] else "店長が話しています" if talking["robot"] else ""
        if who:
            c = BOSS if talking["boss"] else ROBOT
            ww = dw.textlength(who, font=fb)
            dw.rounded_rectangle((W / 2 - ww / 2 - 18, 14, W / 2 + ww / 2 + 18, 50), radius=18, fill=BOSS_SOFT if talking["boss"] else ROBOT_SOFT)
            dw.text((W / 2 - ww / 2, 17), who, font=fb, fill=c)
        # 字幕: 直近 3 つの発言 (新しいものが下)。部長の記録の時刻は話し終わりなので、話した長さだけ前から出す
        shown = []
        for tw_, who_, txt_ in talk_items:
            st = tw_ - (min(12.0, len(txt_) / 7.0) if who_ == "部長" else 0.0)
            if st <= now:
                shown.append((st, who_, txt_))
        shown = shown[-3:]
        x0, y0, sw, sh = SUBS
        yy = y0 + sh - 12
        for k, (st, who_, txt_) in enumerate(reversed(shown)):
            newest = k == 0 and now - st < 12
            c = BOSS if who_ == "部長" else ROBOT
            fnt = fb if newest else fr
            lines = wrap(dw, txt_, fnt, sw - 150, 2 if newest else 1)
            hgt = 32 * len(lines)
            yy -= hgt + 8
            if yy < y0 + 8:
                break
            dim = 1.0 if newest else 0.55
            col = tuple(int(a * dim + b * (1 - dim)) for a, b in zip(FG, CARD))
            ccol = tuple(int(a * dim + b * (1 - dim)) for a, b in zip(c, CARD))
            dw.text((x0 + 18, yy + 2), who_, font=fb, fill=ccol)
            for j, ln in enumerate(lines):
                dw.text((x0 + 90, yy + 32 * j), ln, font=fnt, fill=col)
        mv = [txt_ for tw_, txt_ in moves if 0 <= now - tw_ <= 5]
        if mv:
            m_txt = "部長の動き: " + mv[-1]
            dw.text((x0 + sw - 18 - dw.textlength(m_txt, font=f_small), y0 + 10), m_txt, font=f_small, fill=MUTED)
        wr.send(np.asarray(frame))
    wr.close()
    out = d / "video_all.mp4"
    tmp2 = d / "video_all.tmp.mp4"
    cmd = [ff, "-y", "-v", "error", "-i", str(tmp)]
    if wav and Path(wav).exists():
        cmd += ["-ss", f"{max(0.0, T - float(meta['started_wall'])):.3f}", "-i", str(wav), "-map", "0:v", "-map", "1:a",
                "-c:a", "aac", "-b:a", "128k", "-shortest"]
    cmd += ["-c:v", "copy", "-movflags", "+faststart", str(tmp2)]
    r = subprocess.run(cmd, capture_output=True, text=True)
    tmp.unlink(missing_ok=True)
    if r.returncode != 0:
        raise RuntimeError(r.stderr[-800:])
    tmp2.replace(out)
    return out
