#!/usr/bin/env bash
# terminal4_mac.sh から使う: 聞く用の音 (ai_boss_listen) を標準出力へ流す (WSL などで、コマンドを 1 つで渡したい時用)
[ -x "$HOME/.local/pulse/usr/bin/pactl" ] && export PATH="$HOME/.local/pulse/usr/bin:$PATH"
# WSL でテスト専用の PulseAudio (local/own_pulse.sh) が動いていればそちら
[ -S /run/ai_boss_pulse/native ] && [ "${AI_BOSS_OWN_PULSE:-1}" != "0" ] && export PULSE_SERVER=unix:/run/ai_boss_pulse/native
for i in $(seq 1 30); do pactl list short sinks | grep -q ai_boss_listen && break; sleep 1; done
exec parec -d ai_boss_listen.monitor --rate=24000 --channels=1 --format=s16le --raw --latency-msec=50
