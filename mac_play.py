#!/usr/bin/env python3
"""標準入力の 24kHz mono s16le を、この Mac のスピーカーで鳴らす (terminal4_mac.sh から使う)。"""
import sys

import sounddevice as sd

SR = 24000
with sd.RawOutputStream(samplerate=SR, channels=1, dtype="int16", blocksize=480, latency="low") as out:
    while True:
        data = sys.stdin.buffer.read(960)
        if not data:
            break
        out.write(data[: len(data) // 2 * 2])
