#!/usr/bin/env python3
"""AI 部長 (ローカル版) の声を Mac の読み上げ (say) で作る、VOICEVOX と同じ形の小さな HTTP サービス。

VOICEVOX (Docker) の無い Mac で、部長の声を作るため (2026-10-08)。local_realtime.py が使う分だけ:
  GET  /version
  POST /audio_query?text=…&speaker=…   → {"text": …, "speedScale": 1.0, …}
  POST /synthesis?speaker=…  本文 = audio_query の結果 (speedScale・outputSamplingRate を見る) → WAV (16bit mono)

  python3 mac_tts_server.py --port 50021 --voice Reed          (LAN の PC から使う時は --host 0.0.0.0)
日本語の男性の声: Reed / Eddy / Rocko / Grandpa (say -v '?' | grep ja_JP)。
"""
import argparse
import json
import os
import subprocess
import tempfile
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

BASE_RATE = 190      # say の速さ (語/分) の基準。speedScale を掛ける


def synth(text, voice, speed, sr):
    with tempfile.TemporaryDirectory() as d:
        out = os.path.join(d, "o.wav")
        subprocess.run(["say", "-v", voice, "-r", str(int(BASE_RATE * speed)), "-o", out,
                        "--file-format=WAVE", f"--data-format=LEI16@{int(sr)}", text],
                       check=True, capture_output=True, timeout=30)
        with open(out, "rb") as f:
            return f.read()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=50021)
    ap.add_argument("--voice", default=os.environ.get("AI_BOSS_SAY_VOICE", "Reed"))
    a = ap.parse_args()

    class H(BaseHTTPRequestHandler):
        def log_message(self, *x):
            pass

        def _send(self, code, body, ctype):
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            if urlparse(self.path).path == "/version":
                return self._send(200, b'"say"', "application/json")
            self._send(404, b"{}", "application/json")

        def do_POST(self):
            u = urlparse(self.path)
            q = parse_qs(u.query)
            n = int(self.headers.get("Content-Length") or 0)
            body = self.rfile.read(n) if n else b""
            if u.path == "/audio_query":
                text = (q.get("text") or [""])[0]
                return self._send(200, json.dumps({"text": text, "speedScale": 1.0, "outputSamplingRate": 24000,
                                                   "outputStereo": False}, ensure_ascii=False).encode(),
                                  "application/json")
            if u.path == "/synthesis":
                try:
                    qd = json.loads(body or b"{}")
                    t0 = time.time()
                    wav = synth(qd.get("text", ""), a.voice, float(qd.get("speedScale", 1.0)),
                                int(qd.get("outputSamplingRate", 24000)))
                    print(f"[say] {time.time() - t0:.2f} 秒 {qd.get('text', '')[:30]}", flush=True)
                    return self._send(200, wav, "audio/wav")
                except Exception as e:  # noqa: BLE001
                    return self._send(500, json.dumps({"error": str(e)}).encode(), "application/json")
            self._send(404, b"{}", "application/json")

    print(f"[say] http://{a.host}:{a.port}/  声={a.voice}", flush=True)
    ThreadingHTTPServer((a.host, a.port), H).serve_forever()


if __name__ == "__main__":
    main()
