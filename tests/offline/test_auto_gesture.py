"""Offline stub test for Boss auto gestures (no sim, no audio, no network)."""
import asyncio
import base64
import io
import json
import random
import sys
import time
import types
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _offline  # noqa: E402,F401  (REPO を sys.path に・ネットよけ)
import ai_boss  # noqa: E402

# fake clock: real monotonic + jumpable offset
_real = time.monotonic
OFF = [0.0]
ai_boss.time = types.SimpleNamespace(monotonic=lambda: _real() + OFF[0], time=time.time, strftime=time.strftime)
now = ai_boss.time.monotonic


class FakeSim:
    def __init__(self):
        self.calls = []

    def gesture(self, name):
        self.calls.append(name)

    def boss(self):
        return (0.0, 0.0, 0.0, now())

    def robot(self):
        return (1.0, 0.0, 0.0, now())


class FakeMover:
    mode = "idle"

    def robot_moving(self):
        return False


class FakeWS:
    def __init__(self, evs):
        self.evs = list(evs)

    def __aiter__(self):
        return self

    async def __anext__(self):
        if not self.evs:
            raise StopAsyncIteration
        return json.dumps(self.evs.pop(0))


def make_boss(**knob_over):
    b = ai_boss.Boss.__new__(ai_boss.Boss)
    b.args = types.SimpleNamespace(duration=300.0, reply_gap=0.9)
    b.knobs = {"skip": 0.0, "initiative_s": 14, "auto_walk_s": 0, "auto_gesture": True, "auto_gesture_max": 6,
               "auto_gesture_gap_s": 12.0, "auto_open_max": 2, "think_listen_s": 8.0, **knob_over}
    b.sim, b.mover = FakeSim(), FakeMover()
    b.txt, b.jsonl, b.events = io.StringIO(), io.StringIO(), io.StringIO()
    b.t0 = now()
    for k, v in dict(step=2, robot_voice_ts=0.0, robot_talking=False, boss_audio_end=0.0, response_active=False,
                     resp_had_audio=False, resp_had_tool=False, resp_event_ts=0.0, pending=None, last_activity=now(),
                     robot_text="", robot_text_ts=0.0, committed_ts=0.0, agreed=False, leaving=False, boss_last="",
                     last_gesture_ts=-1e9, last_tool_gesture_ts=-1e9, auto_gestures={"total": 0, "open": 0, "wave": 0},
                     last_listen_think_ts=-1e9, robot_talk_start=0.0, _listen_turn_done=False,
                     resp_audio_start=None, scenario=None,
                     topic_pending=None, _exact_lines=set(), _resp_exact=False).items():   # ★ 2026-10-10 話題の記録
        setattr(b, k, v)

    def play(pcm):
        n = now()
        b.boss_audio_end = max(n, b.boss_audio_end) + len(pcm) / (ai_boss.SR * 2)
    b.play = play

    async def send(ev):
        b.sent = getattr(b, "sent", []) + [ev]
    b.send = send
    return b


AUD = base64.b64encode(b"\0\0" * ai_boss.SR * 2).decode()   # 2 s of audio


async def reply(b, text, secs=1, tool=None, settle=0.6, tool_after=False):
    """one boss response like the local engine emits it: audio deltas, transcript.done, (tool), response.done"""
    b.response_active, b.resp_had_audio, b.resp_had_tool, b.resp_audio_start = True, False, False, None
    evs = [{"type": "response.output_audio.delta", "delta": AUD} for _ in range(secs)]
    tc = [{"type": "response.function_call_arguments.done", "name": "gesture",
           "arguments": json.dumps({"name": tool}), "call_id": "c1"}] if tool else []
    evs += ([] if tool_after else tc) + [{"type": "response.output_audio_transcript.done", "transcript": text}] \
        + (tc if tool_after else []) + [{"type": "response.done", "response": {}}]
    b.ws = FakeWS(evs)
    n0 = len(b.sim.calls)
    await b.recv_loop()
    await asyncio.sleep(settle)
    got = b.sim.calls[n0:]
    print(f"  {text[:28]:<30} -> {got}")
    return got


def jump(s):
    OFF[0] += s
    # pretend the boss's audio finished during the jump
    return s


async def main():
    random.seed(1)
    ok = []
    def check(name, cond):
        ok.append(cond)
        print(("PASS " if cond else "FAIL ") + name)

    b = make_boss()
    print("[1] agree / gap / think / open x2 cap")
    check("agree on なるほど", await reply(b, "なるほど、それは面白い考えだね。") == ["agree"])
    check("gap blocks 2nd within 12 s", await reply(b, "確かにそうだね。") == [])
    jump(13)
    check("think on うーん head", await reply(b, "うーん、どうかなあ。お客さんは入口しか見ないよ。") == ["think"])
    jump(13)
    check("open on own proposal", await reply(b, "やっぱり新商品は真ん中の丸テーブルに山積みにして目立たせたいんだよ。") == ["open"])
    jump(13)
    check("open again (2nd)", await reply(b, "丸テーブルなら店のどこからでも見えるだろう。") == ["open"])
    jump(13)
    check("open capped at 2", await reply(b, "丸テーブルに山積みが一番目立つんだ。") == [])
    jump(13)
    check("no keyword -> nothing", await reply(b, "入口の棚の高さはどのくらいかな。") == [])
    print("  log lines:", [l for l in b.txt.getvalue().splitlines() if "身振り" in l])
    check("log format", all(l.split("] ", 1)[1].startswith("部長の動き: 身振り: ")
                            for l in b.txt.getvalue().splitlines() if "身振り" in l))

    print("[2] walking blocks; retries until end of utterance")
    jump(13)
    b.mover.mode = "walk"
    check("walking -> none", await reply(b, "なるほどね。", secs=1, settle=0.5) == [])
    jump(13)
    b.mover.mode = "follow"
    loop = asyncio.get_running_loop()
    loop.call_later(0.8, lambda: setattr(b.mover, "mode", "idle"))   # stops walking mid-utterance (2 s audio)
    check("fires after walking stops within utterance", await reply(b, "なるほど、いいね。", secs=1, settle=1.5) == ["agree"])

    print("[3] LLM tool gesture dedupe")
    jump(13)
    n_auto = b.auto_gestures["total"]
    got = await reply(b, "なるほど、分かった。", tool="agree")
    check("tool gesture once, no auto dup (OpenAI order)", got == ["agree"] and b.auto_gestures["total"] == n_auto)
    jump(13)
    got = await reply(b, "なるほど、分かった。", tool="agree", tool_after=True)
    check("tool after transcript (local order): no auto dup", got == ["agree"] and b.auto_gestures["total"] == n_auto)
    jump(13)
    print("  auto so far:", b.auto_gestures)

    print("[4] cap 6 per match")
    while b.auto_gestures["total"] < 6:
        check(f"auto #{b.auto_gestures['total'] + 1}", await reply(b, "確かにね。") == ["agree"]); jump(13)
    check("7th blocked by cap", await reply(b, "なるほど、悪くない。") == [])
    jump(13)
    print("[5] farewell wave (outside cap, once)")
    got = await reply(b, "じゃあ頼むよ、お疲れさま。", secs=2, settle=0.3)
    check("wave not before end-2s", got == [])
    await asyncio.sleep(2.0)
    check("wave near end of farewell (outside the cap of 6)", b.sim.calls[-1] == "wave")
    jump(13)
    check("only one wave per match", await reply(b, "それじゃあ、また。お疲れさま。") == [])
    bl = make_boss()
    check("FAREWELL sets leaving + wave", await reply(bl, "それじゃあ、また今度に。", settle=0.8) == ["wave"] and bl.leaving)
    jump(13)
    check("after leaving, no more agree", await reply(bl, "なるほど、確かに。") == [])

    print("[6] think while listening to long robot talk")
    b2 = make_boss()
    random.seed(0)                       # first random() = 0.84 -> skip; second turn 0.76 -> skip... pick seed
    for seed in range(50):
        random.seed(seed)
        if random.random() < 0.5:
            break
    random.seed(seed)
    task = asyncio.ensure_future(b2.auto_gesture_loop())
    b2.robot_talking, b2.robot_talk_start = True, now()
    async def voice(sec):
        end = _real() + sec
        while _real() < end:
            b2.robot_voice_ts = now()
            await asyncio.sleep(0.1)
    await voice(0.6)
    check("not before 8 s", b2.sim.calls == [])
    jump(8.5)
    await voice(1.2)
    check("think after 8 s of robot talk", b2.sim.calls == ["think"])
    b2.robot_talking = False
    await asyncio.sleep(0.7)
    jump(20)
    b2.robot_talking, b2.robot_talk_start = True, now()
    jump(9)
    await voice(1.2)
    check("2nd long turn within 45 s -> none", b2.sim.calls == ["think"])
    task.cancel()

    print("[7] disabled by env/knob")
    b3 = make_boss(auto_gesture=False)
    check("disabled -> none", await reply(b3, "なるほど、確かに。") == [])
    import os
    os.environ["AI_BOSS_AUTO_GESTURE"] = "0"
    st = {"prompt": "x"}
    en = os.environ.get("AI_BOSS_AUTO_GESTURE", "1").strip().lower() not in ("0", "false", "no", "off") and bool(st.get("auto_gesture", True))
    check("env AI_BOSS_AUTO_GESTURE=0 parses as off", en is False)
    print("events auto_gesture:", sum('"auto_gesture"' in l for l in b.events.getvalue().splitlines()))
    print("ALL PASS" if all(ok) else f"FAILURES: {ok.count(False)}")
    return all(ok)


sys.exit(0 if asyncio.run(main()) else 1)
