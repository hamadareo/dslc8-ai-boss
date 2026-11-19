#!/usr/bin/env python3
"""AI 部長 (ローカル版) の耳: 店長の声を文字にする小さな HTTP サービス (faster-whisper、GPU)。

  POST /transcribe  本文 = 24kHz 16bit mono の PCM (raw)  →  {"text": "...", "sec": 処理秒数}
  GET  /health      → {"ok": true, "model": ...}

端末3 の環境とは別の venv (~/ai_boss_local/stt-venv) で動かす:
  ~/ai_boss_local/stt-venv/bin/python stt_server.py --port 8771
"""
import argparse
import json
import os
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import numpy as np


def cuda_lib_paths():
    """pip の nvidia-cublas / nvidia-cudnn の .so の場所 (ctranslate2 が読み込めるように LD_LIBRARY_PATH へ)。"""
    # ★ 新しい nvidia-* の pip パッケージは名前空間パッケージで __file__ が None (2026-10-08 自作PC: GPU で失敗して CPU に
    #   落ち、7 秒の声に 4.5 秒)。__path__ から探す
    out = []
    for mod in ("nvidia.cublas.lib", "nvidia.cudnn.lib"):
        try:
            m = __import__(mod, fromlist=["_"])
            paths = list(getattr(m, "__path__", []) or []) or ([os.path.dirname(m.__file__)] if getattr(m, "__file__", None) else [])
            out += [p for p in paths if os.path.isdir(p)]
        except Exception:  # noqa: BLE001
            pass
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="127.0.0.1", help="LAN の PC から使う時は 0.0.0.0")
    ap.add_argument("--port", type=int, default=8771)
    ap.add_argument("--model", default="auto",
                    help="auto = GPU なら large-v3-turbo、CPU なら small (Mac M3 の CPU で 7 秒の声: turbo 5.1 秒 / small 1.2 秒。2026-10-08)")
    ap.add_argument("--device", default="auto", help="auto = GPU (CUDA) があれば cuda、無ければ cpu (Mac 等)")
    ap.add_argument("--compute-type", default="auto", help="auto = cuda なら float16、cpu なら int8")
    ap.add_argument("--hotwords", default=os.environ.get(
        "AI_BOSS_STT_HOTWORDS", "入口 入口正面 丸テーブル レジ横 陳列棚 新商品 清水店長 山積み 死角 昼間 動線 通路幅"),
        help="優先して聞く店の言葉 (空なら使わない。★ 2026-10-12。10/13: 死角→四角・昼→ヒル・動線→道線 (23:58 の試合) を足した)")
    args = ap.parse_args()
    libs = cuda_lib_paths()
    if libs and not os.environ.get("_STT_REEXEC"):
        os.environ["LD_LIBRARY_PATH"] = ":".join(libs + [os.environ.get("LD_LIBRARY_PATH", "")])
        os.environ["_STT_REEXEC"] = "1"
        os.execv(sys.executable, [sys.executable] + sys.argv)
    from faster_whisper import WhisperModel  # noqa: PLC0415
    if args.device == "auto":
        try:
            import ctranslate2  # noqa: PLC0415
            args.device = "cuda" if ctranslate2.get_cuda_device_count() > 0 else "cpu"
        except Exception:  # noqa: BLE001
            args.device = "cpu"
    if args.model == "auto":
        args.model = "large-v3-turbo" if args.device == "cuda" else "small"
    if args.compute_type == "auto":
        args.compute_type = "float16" if args.device == "cuda" else "int8"
    t = time.time()
    model = WhisperModel(args.model, device=args.device, compute_type=args.compute_type)
    print(f"[stt] {args.model} ({args.device}/{args.compute_type}) 読み込み {time.time() - t:.1f} 秒", flush=True)
    lock = threading.Lock()
    cpu = {"model": None}

    def run(m, x):
        # ★ 2026-10-12 hotwords: 店の言葉を優先して聞く (faster-whisper 1.1+)。店長の「入口」を「飯口」「井口」と書いていた
        #   (runs/20261012_193143_standard 4:11〜4:38、部長が訂正した)。人の部長なら聞き違えない語なので、耳の側で補う。
        #   AI_BOSS_STT_HOTWORDS="" で従来どおり。initial_prompt は短い声で繰り返しを作るので使わない
        kw = {"hotwords": args.hotwords} if args.hotwords else {}
        segs, _ = m.transcribe(x, language="ja", beam_size=1, vad_filter=False,
                               condition_on_previous_text=False, without_timestamps=True, **kw)
        return "".join(s.text for s in segs).strip()

    def transcribe(pcm):
        x = np.frombuffer(pcm[:len(pcm) // 2 * 2], dtype="<i2").astype(np.float32) / 32768.0
        if x.size < 2400:
            return ""
        x = np.interp(np.arange(0, x.size, 1.5), np.arange(x.size), x).astype(np.float32)   # 24kHz → 16kHz
        with lock:
            try:
                return run(model, x)
            except RuntimeError as e:
                # ★ GPU が一杯だと cuBLAS の領域が取れず失敗する (GPUサーバー 2026-10-08: 他の人の推論サーバー 42GB +
                #   LM Studio 21GB + 一人称カメラ 32GB)。その時は CPU (int8、5 秒の声で約 3 秒) で文字にする
                if args.device == "cpu":
                    raise
                print(f"[stt] GPU で失敗したので CPU で文字にします: {e}", flush=True)
                if cpu["model"] is None:
                    cpu["model"] = WhisperModel(args.model, device="cpu", compute_type="int8")
                return run(cpu["model"], x)

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _send(self, code, obj):
            b = json.dumps(obj, ensure_ascii=False).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(b)))
            self.end_headers()
            self.wfile.write(b)

        def do_GET(self):
            self._send(200, {"ok": True, "model": args.model})

        def do_POST(self):
            n = int(self.headers.get("Content-Length") or 0)
            pcm = self.rfile.read(n)
            t0 = time.time()
            try:
                text = transcribe(pcm)
            except Exception as e:  # noqa: BLE001
                return self._send(500, {"error": str(e)})
            self._send(200, {"text": text, "sec": round(time.time() - t0, 3)})

    print(f"[stt] http://{args.host}:{args.port}/transcribe", flush=True)
    ThreadingHTTPServer((args.host, args.port), H).serve_forever()


if __name__ == "__main__":
    main()
