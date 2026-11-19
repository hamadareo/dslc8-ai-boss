"""★ 2026-10-10 offline: local_realtime の頭のモデルの決め方 (review #2 / #6) と「部長の失敗」の印 (review #2) を、
偽の LM Studio (127.0.0.1 の空き番号) で確かめる。本物の LM Studio・VOICEVOX・OpenAI は使わない。
  R  resolve_model: 届かない / 指定が無い・いくつも合う → 始めない (RuntimeError)。指定の一部が 1 つ合う → その名前。
     読み込みの失敗 → 道具を使えるモデルにだけ替える (gemma に替えない)。時間切れで裏で読み込み中 → 替えずに待つ。
  F  繋ぎの一言 (LLM の失敗) が 3 回続く / 3 回以上で 40% 以上 → BOSS_FAILED_MARK の行を 1 回 (web_panel と同じ文字)"""
import asyncio
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from panel_harness import check, done, fails, _offline  # noqa: E402,F401  (REPO を sys.path に・ネットよけ)
import fake_lms as F  # noqa: E402
import local_realtime as LR  # noqa: E402

LRT = LR.LocalRealtime


def resolve(url, want="auto"):
    logs = []
    try:
        m = LRT.resolve_model(url, want, logs.append)
        return m, logs, None
    except RuntimeError as e:
        return None, logs, str(e)


print("== R1 LM Studio に届かない")
m, logs, err = resolve(f"http://127.0.0.1:{F.free_port()}/v1", "qwen2.5-7b-instruct-1m")
check("R1 explicit + server down → fail fast", (m, bool(err and "届きません" in err)), (None, True))
m, logs, err = resolve(f"http://127.0.0.1:{F.free_port()}/v1", "auto")
check("R1 auto + server down → fail fast", (m, bool(err and "届きません" in err)), (None, True))
print("   err:", (err or "")[:120])

s = F.FakeLMS(F.rows((F.Q, "loaded"), (F.G, "not-loaded"), (F.E, "not-loaded")))
print("== R2-R5 指定のモデル")
m, logs, err = resolve(s.url, "qwen2.5-7b-instruct-1m")
check("R4 explicit loaded → id + canonical line", (m, logs[-1]), (F.Q["id"], "[local] 部長の頭のモデル: qwen2.5-7b-instruct-1m"))
m, logs, err = resolve(s.url, "qwen2.5-7b")
check("R5 explicit partial unique → full id", m, F.Q["id"])
m, logs, err = resolve(s.url, "nonexistent-x")
check("R2 explicit missing → fail fast (no canonical line)", (m, "ありません" in (err or ""), any("部長の頭のモデル:" in l for l in logs)),
      (None, True, False))
print("   err:", (err or "")[:140])
s.rows = F.rows((F.Q, "loaded"), (F.Q14, "loaded"))
m, logs, err = resolve(s.url, "qwen")
check("R3 explicit ambiguous → fail fast", (m, "2 個あります" in (err or "")), (None, True))
s.rows = F.rows((F.E, "loaded"))
m, logs, err = resolve(s.url, "auto")
check("R13 only embeddings → fail fast", (m, bool(err)), (None, True))

print("== R6-R11 読み込み (warm-up)")
LRT.WARMUP_S, LRT.WARMUP_EXTRA_S = 0.5, 3.0
s.rows, s.chat = F.rows((F.G, "loaded"), (F.Q, "not-loaded")), "ok"
m, logs, err = resolve(s.url, "auto")
check("R6 auto: tool model not loaded → warm-up loads it", (m, any("試合の前に読み込ませます" in l for l in logs)), (F.Q["id"], True))
s.rows, s.chat = F.rows((F.G, "loaded"), (F.Q, "not-loaded")), "fail400"
m, logs, err = resolve(s.url, "auto")
check("R7 warm-up fails, only non-tool gemma loaded → fail fast (never gemma)", (m, bool(err)), (None, True))
print("   err:", (err or "")[:140])
s.rows, s.chat = F.rows((F.G, "loaded"), (F.L8, "loaded"), (F.Q, "not-loaded")), "fail400"
m, logs, err = resolve(s.url, "auto")
check("R8 warm-up fails → loaded tool-capable alternative", m, F.L8["id"])
check("R8 not timeout → no extra wait", any("もう 3 秒待ちます" in l for l in logs), False)
s.rows, s.chat, s.hang_s, s.load_after = F.rows((F.L8, "loaded"), (F.Q, "not-loaded")), "hang", 2.0, 1.2
t0 = time.time()
m, logs, err = resolve(s.url, "auto")
check("R9 timeout while LM Studio keeps loading → wait, keep the chosen model (no switch)", m, F.Q["id"])
check("R9 waited a bit more", (any("裏で読み込み中かもしれない" in l for l in logs), 1.0 < time.time() - t0 < 4.5), (True, True))
LRT.WARMUP_EXTRA_S = 1.0
s.rows, s.chat, s.hang_s, s.load_after = F.rows((F.L8, "loaded"), (F.Q, "not-loaded")), "hang", 1.0, None
m, logs, err = resolve(s.url, "auto")
check("R10 timeout and never loads → loaded tool-capable alternative", m, F.L8["id"])
s.rows, s.chat = F.rows((F.L8, "loaded"), (F.Q, "not-loaded")), "fail400"
m, logs, err = resolve(s.url, "qwen2.5-7b-instruct-1m")
check("R11 explicit + warm-up fails → fail fast (explicit never switched)", (m, bool(err and "読み込めません" in err)), (None, True))
s.close()

print("== R12 LM Studio 以外 (/api/v0 が無い: llama-server)")
s = F.FakeLMS([{"id": "my-model", "owned_by": "me"}], v0=False)
m, logs, err = resolve(s.url, "my-model")
check("R12 explicit present", (m, logs[-1]), ("my-model", "[local] 部長の頭のモデル: my-model"))
m, logs, err = resolve(s.url, "other-model")
check("R12 explicit missing → fail fast", (m, bool(err)), (None, True))
m, logs, err = resolve(s.url, "auto")
check("R12 auto", m, "my-model")
s.close()

print("== F 部長の失敗の印")
WP = _offline.load("web_panel_fb", _offline.REPO / "web_panel.py")
check("F mark text is the same in local_realtime and web_panel", LRT.BOSS_FAILED_MARK, WP.BOSS_FAILED_MARK)
check("F warm-up line text is the one web_panel watches", "試合の前に読み込ませます" == WP.BOSS_WARMUP_MARK, True)
LRT._tts_sync = lambda self, text: b"\x00\x00" * 240
s = F.FakeLMS(F.rows((F.Q, "loaded")))


async def series(plan):
    s.plan = list(plan)
    logs = []
    rt = LRT(llm_url=s.url, llm_model="qwen2.5-7b-instruct-1m", stt_url="http://127.0.0.1:1", tts_url="http://127.0.0.1:1",
             log=logs.append)
    marks_at = []
    for i in range(len(plan)):
        await rt._respond({}, f"ev{i}")
        while not rt.q.empty():
            rt.q.get_nowait()
        if any(LRT.BOSS_FAILED_MARK in l for l in logs) and not marks_at:
            marks_at.append(i + 1)
    return rt, logs, marks_at

rt, logs, at = asyncio.run(series(["fail500"] * 4))
marks = [l for l in logs if LRT.BOSS_FAILED_MARK in l]
check("F1 3 failures in a row → mark at the 3rd reply, once", (at, len(marks)), ([3], 1))
check("F1 stats", (rt.stats["llm_replies"], rt.stats["llm_failures"], rt.stats["fail_streak"], bool(rt.boss_failed)), (4, 4, 4, True))
print("   ", marks[0][:150])
rt, logs, at = asyncio.run(series(["ok", "fail500"] * 3))
check("F2 alternating ok/fail → mark at reply 6 (3 of 6 = 50%), not at 4 (only 2 failures)", at, [6])
rt, logs, at = asyncio.run(series(["ok"] * 4 + ["fail500"] + ["ok"] * 5))
check("F3 1 failure in 10 → no mark", (at, rt.boss_failed), ([], None))
rt, logs, at = asyncio.run(series(["fail500", "fail500", "ok", "fail500", "fail500", "ok", "ok", "ok"]))
check("F4 2+2 failures (streak broken) → mark at reply 4 (3 of 4 = 75%)", at, [4])
s.close()
done()
