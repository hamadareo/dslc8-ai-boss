"""★ 2026-10-10 offline: web_panel.boss_preflight (review #1/#2 — 端末3 を起動する前に、ローカル版の部長の頭・耳・声と
指定の頭のモデルを確かめる)。偽の LM Studio / 耳 / 声 (127.0.0.1 の空き番号)。端末3・部長・OpenAI は使わない。"""
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import panel_harness as H  # noqa: E402  (REPO を sys.path に・ネットよけ)
import fake_lms as F  # noqa: E402

check = H.check
WP, SC = H.load("preflight")
p = H.make_panel(WP)
pre = WP.Panel.boss_preflight.__get__(p)
s = F.FakeLMS(F.rows((F.Q, "loaded"), (F.G, "not-loaded")))
dead = f"http://127.0.0.1:{F.free_port()}"


def env(**kw):
    for k in ("AI_BOSS_ENGINE", "AI_BOSS_LLM_URL", "AI_BOSS_LLM_MODEL", "AI_BOSS_STT_URL", "AI_BOSS_TTS_URL"):
        os.environ.pop(k, None)
    os.environ.update({k: v for k, v in kw.items() if v is not None})


base = dict(AI_BOSS_ENGINE="local", AI_BOSS_LLM_URL=s.url, AI_BOSS_STT_URL=s.base, AI_BOSS_TTS_URL=s.base)
env(AI_BOSS_ENGINE="openai")
check("P0 OpenAI boss → not checked here (no network)", pre(), (True, ""))
env(**base)
check("P1 all reachable, auto", pre(), (True, ""))
env(**dict(base, AI_BOSS_LLM_MODEL="qwen2.5-7b"))
check("P1 explicit partial unique", pre(), (True, ""))
env(**dict(base, AI_BOSS_LLM_MODEL="nope-model"))
ok, why = pre()
check("P3 explicit model missing → refuse", (ok, "nope-model" in why and "ありません" in why), (False, True))
print("   ", why[:120])
env(**dict(base, AI_BOSS_LLM_URL=dead + "/v1"))
ok, why = pre()
check("P2 LM Studio down → refuse", (ok, "届きません" in why), (False, True))
env(**dict(base, AI_BOSS_STT_URL=dead))
ok, why = pre()
check("P4 STT down → refuse", (ok, "耳" in why), (False, True))
env(**dict(base, AI_BOSS_TTS_URL=dead))
ok, why = pre()
check("P4 TTS down → refuse", (ok, "声" in why), (False, True))
s.version = 500
env(**base)
check("P5 TTS answers with an HTTP error → still reachable", pre(), (True, ""))
s.version = 200
s.rows = F.rows((F.E, "loaded"))
check("P6 only embeddings → refuse", pre()[0], False)
s.rows = F.rows((F.Q, "loaded"))

print("== start() / timer_cmd() で使う (端末3 を起動しない)")
p.boss_preflight = pre
env(**dict(base, AI_BOSS_LLM_URL=dead + "/v1"))
H.SH["t3_pids"] = H.SH["pw"] = ""
n_t3, n_runs = len(H.FakeProc.find("voice_dialogue.py")), len(list(WP.RUNS.glob("*/")))
ok, msg = p.start({"style": "standard"})
check("P7 /api/start refused, no terminal 3, no run", (ok, len(H.FakeProc.find("voice_dialogue.py")), len(list(WP.RUNS.glob("*/")))),
      (False, n_t3, n_runs))
print("   ", msg[:140])
ok, msg = p.timer_cmd("start", 300, {"style": "standard", "video_views": []})
time.sleep(0.2)
check("P7 match start refused synchronously, nothing created", (ok, len(H.FakeProc.find("voice_dialogue.py")),
                                                                 len(list(WP.RUNS.glob("*/")))), (False, n_t3, n_runs))
env(**base)
ok, msg = p.timer_cmd("start", 300, {"style": "standard", "video_views": []})
end = time.time() + 3
while time.time() < end and not p.pending_boss:
    time.sleep(0.02)
check("P8 reachable → match starts (terminal 3 launched)", (ok, len(H.FakeProc.find("voice_dialogue.py")) == n_t3 + 1), (True, True))
p.match_stop(analyze=False, reason="test")
env()
s.close()
H.done()
