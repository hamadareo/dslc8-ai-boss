"""録画の圧縮のしかた: GPU (NVIDIA の h264_nvenc) が使えればそれ、使えなければ CPU (libx264)。

★ 2026-10-08 自作PC (WSL): 試合中は sim の描画 (llvmpipe)・一人称カメラ・録画 4 本で CPU の負荷が 17 (24 コア) になり、
  WSLg の音声 (PulseAudio) が止まった。録画の圧縮を GPU (RTX 4070 Ti、ほぼ空いていた) へ移す。
  imageio-ffmpeg に付いてくる ffmpeg は nvenc を持たないので、システムの ffmpeg (apt の ffmpeg) を使う。
  AI_BOSS_VIDEO_GPU=0 で CPU に戻す。
"""
import functools
import os
import shutil
import subprocess


@functools.lru_cache(maxsize=1)
def _nvenc_ffmpeg():
    """h264_nvenc で実際に 1 秒分を圧縮できた ffmpeg のパス (できなければ None)。"""
    if os.environ.get("AI_BOSS_VIDEO_GPU", "1").strip().lower() in ("0", "off", "false"):
        return None
    for ff in (os.environ.get("AI_BOSS_NVENC_FFMPEG"), shutil.which("ffmpeg")):
        if not ff:
            continue
        try:
            r = subprocess.run([ff, "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i",
                                "testsrc=size=256x256:rate=10", "-t", "1", "-c:v", "h264_nvenc", "-f", "null", "-"],
                               capture_output=True, timeout=20)
            if r.returncode == 0:
                return ff
        except Exception:  # noqa: BLE001
            continue
    return None


def write_frames(path, size, fps, crf, macro_block_size=1):
    """imageio_ffmpeg.write_frames と同じ使い方 (send(None) してから send(frame))。GPU があれば h264_nvenc。"""
    import imageio_ffmpeg  # noqa: PLC0415
    ff = _nvenc_ffmpeg()
    if ff:
        os.environ["IMAGEIO_FFMPEG_EXE"] = ff
        params = ["-preset", "p4", "-rc", "vbr", "-cq", str(crf), "-b:v", "0", "-movflags", "+faststart"]
        return imageio_ffmpeg.write_frames(str(path), size, fps=fps, codec="h264_nvenc", quality=None,
                                           output_params=params, macro_block_size=macro_block_size)
    return imageio_ffmpeg.write_frames(str(path), size, fps=fps, codec="libx264", quality=None,
                                       output_params=["-preset", "veryfast", "-crf", str(crf), "-movflags", "+faststart"],
                                       macro_block_size=macro_block_size)


def describe():
    return "GPU (h264_nvenc)" if _nvenc_ffmpeg() else "CPU (libx264)"
