# offline: no network. Does cancelling the caller of speak_exact (Boss.reply_when_quiet via pending.cancel()) lose response.done?
# ★ 2026-10-10 (tests/offline へ移した時) 見るだけだった結果を確かめにした: 呼んだ側を取り消しても、決まった台詞の
#   response.created → 音 → 文字 → response.done が全部出る (response.done が無いと Boss の response_active が下りない)
import asyncio, json, sys, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import _offline  # noqa: E402,F401  (REPO を sys.path に・ネットよけ)
import local_realtime as LR  # noqa: E402
LR.LocalRealtime.resolve_model = staticmethod(lambda *a, **k: "m")
LR.LocalRealtime._tools_supported = staticmethod(lambda *a, **k: True)
LR.LocalRealtime._tts_sync = lambda self, text: (time.sleep(0.8), b"\x00\x00" * 2400)[1]
async def main():
    rt = LR.LocalRealtime(log=print)
    t = asyncio.ensure_future(rt.speak_exact("いやいや、写真で顔は見ていたからね。"))
    await asyncio.sleep(0.2); t.cancel()
    await asyncio.sleep(1.2)
    evs = []
    while not rt.q.empty(): evs.append(json.loads(rt.q.get_nowait())["type"])
    print("events after cancel:", evs)
    return evs
evs = asyncio.run(main())
want = ["response.created", "response.output_audio.delta", "response.output_audio_transcript.done", "response.done"]
got = [e for i, e in enumerate(evs) if i == 0 or e != evs[i - 1]]      # 音が何切れに分かれても 1 つと数える
ok = got == want
print(("PASS " if ok else "FAIL ") + f"cancelled caller: the exact line still ends with response.done: {evs!r}" + ("" if ok else f" (want {want!r})"))
print("ALL PASS" if ok else "FAILED")
sys.exit(0 if ok else 1)
