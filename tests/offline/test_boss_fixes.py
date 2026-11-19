"""★ 2026-10-10 Offline stub tests for ai_boss.py fixes (no sim, no audio, no network, no OpenAI):
  [A] topic logged only when actually voiced (fallback / refused / watchdog / tool-only / exact lines)
  [B] topic end-to-end with the real LocalRealtime and a hanging fake LM Studio
  [C] wander_loop starts only after >=3 s of quiet (postpones otherwise)
  [D] follow mode: robot walking toward the boss -> boss waits instead of chasing
  ★ 2026-10-10 review fixes:
  [E] opening LINE2: reply_when_quiet cancelled by speech_started mid-synthesis -> LINE2 still said, response.done, step 1
  [F] detour move line logged once per walk/follow leg (not every 0.2 s tick)
  [G] topic credited by request seq / response id (not "latest pending"); refusal matched by event_id; late voicing
  [H] Mover loop survives _tick exceptions
  [I] watchdog vs slow local reply: created / local_progress keep it quiet; default = LLM timeout + TTS margin
  ★ 2026-10-14
  [J] opening topic pre-generated after LINE2 (local): said right after the robot's 「はい」 from cached audio; slow
      pre-generation -> normal response.create; cancelled while waiting -> step stays 1 and the next reply uses it
"""
import asyncio
import io
import json
import math
import socket
import sys
import time
import types
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _offline  # noqa: E402,F401  (REPO を sys.path に・ネットよけ)
import ai_boss  # noqa: E402
import local_realtime as LR  # noqa: E402

_real = time.monotonic
OFF = [0.0]
ai_boss.time = types.SimpleNamespace(monotonic=lambda: _real() + OFF[0], time=time.time, strftime=time.strftime,
                                     sleep=time.sleep)
now = ai_boss.time.monotonic
ok = []


def check(name, cond, extra=""):
    ok.append(bool(cond))
    print(("PASS " if cond else "FAIL ") + name + (f"  [{extra}]" if extra and not cond else ""))


class FakeSim:
    def __init__(self):
        self.calls, self.r, self.b = [], (1.0, 0.0, 0.0), (0.0, 0.0, 0.0)

    def gesture(self, name):
        self.calls.append(("gesture", name))

    def boss(self):
        return (*self.b, now())

    def robot(self):
        return (*self.r, now())

    def goto(self, x, y):
        self.calls.append(("goto", round(x, 2), round(y, 2)))

    def look(self, x, y):
        self.calls.append(("look",))

    def stop(self):
        self.calls.append(("stop",))


class FakeMover:
    mode = "idle"

    def robot_moving(self):
        return False

    def walk_to(self, p):
        self.walked = p
        return "ok"


class ListWS:
    def __init__(self, evs):
        self.evs = list(evs)

    def __aiter__(self):
        return self

    async def __anext__(self):
        if not self.evs:
            raise StopAsyncIteration
        return json.dumps(self.evs.pop(0))


def make_boss(topics=None):
    b = ai_boss.Boss.__new__(ai_boss.Boss)
    b.args = types.SimpleNamespace(duration=300.0, reply_gap=0.9)
    b.knobs = {"skip": 0.0, "initiative_s": 14, "auto_walk_s": 35, "auto_gesture": False, "auto_gesture_max": 6,
               "auto_gesture_gap_s": 12.0, "auto_open_max": 2, "think_listen_s": 8.0}
    b.sim, b.mover = FakeSim(), FakeMover()
    b.txt, b.jsonl, b.events = io.StringIO(), io.StringIO(), io.StringIO()
    b.t0 = now() - 200
    for k, v in dict(step=2, robot_voice_ts=0.0, robot_talking=False, boss_audio_end=0.0, response_active=False,
                     resp_had_audio=False, resp_had_tool=False, resp_event_ts=0.0, pending=None, last_activity=now(),
                     robot_text="", robot_text_ts=0.0, committed_ts=0.0, agreed=False, leaving=False, boss_last="",
                     last_gesture_ts=-1e9, last_tool_gesture_ts=-1e9, auto_gestures={"total": 0, "open": 0, "wave": 0},
                     last_listen_think_ts=-1e9, robot_talk_start=0.0, _listen_turn_done=False, resp_audio_start=None,
                     topic_pending=None, _exact_lines=set(), _resp_exact=False).items():
        setattr(b, k, v)
    b.scenario = {"topics": [dict(t) for t in (topics or [])]} if topics is not None else None
    b.instructions = lambda: "SYS"
    b.sent = []

    async def send(ev):
        b.sent.append(ev)
        if hasattr(b.ws, "send"):
            await b.ws.send(json.dumps(ev))
    b.send = send
    b.ws = None

    def play(pcm):
        b.boss_audio_end = max(now(), b.boss_audio_end) + len(pcm) / (ai_boss.SR * 2)
    b.play = play
    return b


def lines(b):
    return [l.split("] ", 1)[1] for l in b.txt.getvalue().splitlines()]


TOPIC = {"id": "lighting", "text": "照明が暗くないか気になる", "at": 0}
AUD = "AAAA"


async def feed(b, evs):
    b.ws = ListWS(evs)
    await b.recv_loop()


async def test_topics():
    print("[A] topic logged only when voiced")
    # A1 voiced: info line right before the boss line
    b = make_boss([TOPIC])
    await b.create_response()
    req = b.sent[-1]["response"]["instructions"]
    check("A1 topic text injected into request", TOPIC["text"] in req)
    check("A1 nothing logged at request time", not any("話題" in l for l in lines(b)))
    await feed(b, [{"type": "response.output_audio.delta", "delta": AUD},
                   {"type": "response.output_audio_transcript.done", "transcript": "なるほど。ところで照明は暗くない?"},
                   {"type": "response.done", "response": {"status": "completed"}}])
    L = lines(b)
    check("A1 '(この回の話題を出す: lighting)' just before the boss line",
          L[-2:] == ["情報: (この回の話題を出す: lighting)", "部長: なるほど。ところで照明は暗くない?"], L)

    # A2 local fallback line -> not voiced, separate wording, re-armed and voiced on next reply
    b = make_boss([TOPIC])
    await b.create_response()
    await feed(b, [{"type": "response.output_audio.delta", "delta": AUD},
                   {"type": "response.output_audio_transcript.done", "transcript": LR.LocalRealtime.FALLBACK_LINES[0],
                    "local_fallback": True},
                   {"type": "response.done", "response": {"status": "completed"}}])
    L = lines(b)
    check("A2 fallback: old format NOT logged", not any("この回の話題を出す" in l for l in L), L)
    check("A2 fallback: '言えなかった … もう一度' logged",
          any("話題 lighting は部長が言えなかった" in l and "もう一度" in l for l in L), L)
    await b.create_response()
    check("A2 re-armed: next request carries the topic again", TOPIC["text"] in b.sent[-1]["response"]["instructions"])
    await feed(b, [{"type": "response.output_audio_transcript.done", "transcript": "照明って暗くないかな?"},
                   {"type": "response.done", "response": {"status": "completed"}}])
    check("A2 then voiced -> old format logged once", sum("この回の話題を出す: lighting" in l for l in lines(b)) == 1)

    # A3 refused (conversation_already_has_active_response right after the topic request)
    b = make_boss([TOPIC])
    await b.create_response()
    await feed(b, [{"type": "error", "error": {"code": "conversation_already_has_active_response"}}])
    L = lines(b)
    check("A3 refused -> not-voiced line", any("前の返事の最中で断られた" in l for l in L) and b.topic_pending is None, L)
    check("A3 refused -> re-armed", not b.scenario["topics"][0]["used"])

    # A4 watchdog clears a hung response -> not-voiced line
    b = make_boss([TOPIC])
    await b.create_response()
    b.WATCHDOG_S = 0.5
    task = asyncio.ensure_future(b.response_watchdog())
    OFF[0] += 2
    await asyncio.sleep(1.2)
    task.cancel()
    L = lines(b)
    check("A4 watchdog -> not-voiced line", any("届かなかった" in l and "話題 lighting" in l for l in L)
          and not b.response_active, L)

    # A5 empty response (no audio, no transcript, status failed)
    b = make_boss([TOPIC])
    await b.create_response()
    await feed(b, [{"type": "response.done", "response": {"status": "failed"}}])
    check("A5 failed -> '作れなかった (failed)'", any("作れなかった (failed)" in l for l in lines(b)), lines(b))

    # A6 tool-only response -> silently carried into the follow-up request (which runs automatically)
    b = make_boss([TOPIC])
    await b.create_response()
    n0 = len(b.sent)
    b.mover = types.SimpleNamespace(mode="idle", walk_to=lambda p: "ok", follow=lambda: "ok", come_near=lambda: "ok",
                                    robot_moving=lambda: False)
    await feed(b, [{"type": "response.function_call_arguments.done", "name": "walk_to",
                    "arguments": json.dumps({"place": "入口正面"}), "call_id": "c1"},
                   {"type": "response.done", "response": {"status": "completed"}}])
    follow = [e for e in b.sent[n0:] if e.get("type") == "response.create"]
    check("A6 tool-only: no failure line, follow-up request carries topic",
          not any("言えなかった" in l for l in lines(b)) and follow
          and TOPIC["text"] in follow[-1]["response"]["instructions"], lines(b))

    # A7 retries exhausted -> final line, not re-armed
    b = make_boss([TOPIC])
    for i in range(b.TOPIC_RETRIES + 1):
        await b.create_response()
        await feed(b, [{"type": "response.output_audio_transcript.done", "transcript": "うーん…", "local_fallback": True},
                       {"type": "response.done", "response": {"status": "completed"}}])
    L = lines(b)
    check("A7 3 attempts, last one says no retry", sum("言えなかった" in l for l in L) == 3
          and "もう一度" not in L[-1] and b.scenario["topics"][0]["used"], L)
    await b.create_response()
    check("A7 no 4th injection", TOPIC["text"] not in (b.sent[-1].get("response") or {}).get("instructions", ""))

    # A8 say_exact (wander line) transcript is not taken as the topic reply; OpenAI path never injects topics into it
    b = make_boss([TOPIC])
    await b.create_response()                      # topic request in flight...
    b.ws = types.SimpleNamespace()                 # no speak_exact -> OpenAI path (create_response(topic=False))
    b.response_active = False
    await b.say_exact("ちょっとこっちも見てみようか。")
    req = b.sent[-1]["response"]["instructions"]
    check("A8 exact line request has no topic", TOPIC["text"] not in req)
    await feed(b, [{"type": "response.output_audio_transcript.done", "transcript": "ちょっとこっちも見てみようか。"},
                   {"type": "response.done", "response": {"status": "completed"}}])
    check("A8 exact line not logged as topic", not any("この回の話題を出す" in l for l in lines(b)), lines(b))


class FakeResp:
    def __init__(self, timeout):
        self.timeout = timeout

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def __iter__(self):
        time.sleep(self.timeout)
        raise socket.timeout("timed out")
        yield b""


async def test_topic_e2e():
    print("[B] end-to-end: LocalRealtime + hanging LM Studio -> topic not claimed")
    LR.LocalRealtime.resolve_model = staticmethod(lambda *a, **k: "mock")
    LR.LocalRealtime._tools_supported = staticmethod(lambda *a, **k: True)
    LR.LocalRealtime._tts_sync = lambda self, text: b"\x00\x00" * 2400
    LR.LocalRealtime.LLM_TIMEOUT_S = 1.5
    LR.urllib.request.urlopen = lambda req, timeout=None: FakeResp(timeout)
    b = make_boss([TOPIC])
    b.ws = LR.LocalRealtime(log=lambda s: print("   ", s))
    rx = asyncio.ensure_future(b.recv_loop())
    await b.create_response()
    t0 = _real()
    while b.response_active and _real() - t0 < 10:
        await asyncio.sleep(0.1)
    await b.ws.close()
    await asyncio.wait_for(rx, 3)
    L = lines(b)
    print("   ", L)
    check("B fallback spoken, topic NOT claimed, failure logged",
          any(l.startswith("部長: ") for l in L) and not any("この回の話題を出す" in l for l in L)
          and any("繋ぎの一言だけだった" in l for l in L), L)


async def test_wander():
    print("[C] wander waits for >=3 s of quiet")
    b = make_boss()
    t = now()
    b.robot_voice_ts = t - 1.0
    check("C1 robot spoke 1 s ago -> no", not b.wander_quiet_ok(t))
    b.robot_voice_ts = t - 3.2
    check("C2 robot spoke 3.2 s ago -> yes", b.wander_quiet_ok(t))
    b.robot_talking = True
    check("C3 robot talking (VAD) -> no", not b.wander_quiet_ok(t))
    b.robot_talking = False
    b.boss_audio_end = t + 1.0
    check("C4 boss audio playing -> no", not b.wander_quiet_ok(t))
    b.boss_audio_end = t - 1.5
    check("C5 boss finished 1.5 s ago -> no", not b.wander_quiet_ok(t))
    b.boss_audio_end, b.boss_last, b.robot_voice_ts = t - 4.0, "入口だと邪魔にならないかな?", t - 10
    check("C6 boss asked a question 4 s ago, robot not answered -> no (needs 8 s)", not b.wander_quiet_ok(t))
    b.boss_audio_end = t - 8.5
    b.robot_voice_ts = t - 10
    check("C7 ... 8.5 s -> yes", b.wander_quiet_ok(t))
    b.response_active = True
    check("C8 response being generated -> no", not b.wander_quiet_ok(t))
    b.response_active = False
    b.pending = asyncio.ensure_future(asyncio.sleep(5))
    check("C9 reply_when_quiet pending -> no", not b.wander_quiet_ok(t))
    b.pending.cancel()
    b.committed_ts = t - 2.0
    check("C10 robot utterance committed 2 s ago -> no", not b.wander_quiet_ok(t))

    # C11 the loop itself: robot keeps talking -> postponed (no walk, no line); then quiet -> walks after 3 s
    b = make_boss()
    b.WANDER_MAX_WAIT_S, b.WANDER_RETRY_S = 1.0, 0.2
    b.knobs["auto_walk_s"] = 0.01
    said = []

    async def say_exact(line):
        said.append((now(), line))
    b.say_exact = say_exact
    orig_sleep = asyncio.sleep

    async def fast_sleep(s, *a):                    # wander_loop's initial 25 s / every*… waits shortened
        return await orig_sleep(min(s, 0.3) if s > 2 else s, *a)
    ai_boss.asyncio.sleep = fast_sleep
    try:
        stop_talk = [False]

        async def robot_talks():
            while not stop_talk[0]:
                b.robot_voice_ts = now()
                b.robot_talking = True
                await orig_sleep(0.1)
            b.robot_talking = False
        talk = asyncio.ensure_future(robot_talks())
        w = asyncio.ensure_future(b.wander_loop())
        await orig_sleep(2.0)
        postponed = b.events.getvalue().count("wander_postponed")
        check("C11 talking the whole time -> postponed, no walk", postponed >= 1 and not said
              and not hasattr(b.mover, "walked"), f"postponed={postponed} said={said}")
        stop_talk[0] = True
        t_quiet = now()
        await orig_sleep(4.5)
        w.cancel()
        talk.cancel()
        check("C12 walks + line only after >=3 s quiet", said and said[0][0] - t_quiet >= 3.0
              and hasattr(b.mover, "walked"), f"said={said and round(said[0][0] - t_quiet, 2)}")
    finally:
        ai_boss.asyncio.sleep = orig_sleep


def test_chase():
    print("[D] follow: robot coming toward the boss -> boss waits (no chase)")
    ai_boss._ROUTE = False                          # straight lines (no fixture planner)

    def run(robot_path, boss0, mode="follow", secs=12.0, speed_b=0.6):
        sim = FakeSim()
        logs = []
        m = ai_boss.Mover.__new__(ai_boss.Mover)
        m.sim, m.log = sim, lambda k, t: logs.append(t)
        m.mode, m.target, m._last_goto, m._robot_hist = mode, None, (None, 0.0), []
        m._follow_quiet_since, m._waiting, m._last_look = None, False, 0.0
        import threading
        m._lock = threading.Lock()
        bx, by = boss0
        tgt, path_len, trace, gl = None, 0.0, [], []
        m._robot_hist = []                            # (the real loop keeps history in every mode)
        for k in range(-15, 0):                       # 3 s of robot history before the test starts
            m._robot_hist.append((1000.0 + k * 0.2, *robot_path(k * 0.2)))
        t = 0.0
        while t < secs:
            rx, ry = robot_path(t)
            sim.r, sim.b = (rx, ry, 0.0), (bx, by, 0.0)
            n0 = len(sim.calls)
            m._tick((rx, ry, 0.0, 0), (bx, by, 0.0, 0), 1000.0 + t)
            for c in sim.calls[n0:]:
                if c[0] == "goto":
                    tgt = (c[1], c[2])
                    gl.append((c, (rx, ry)))
                elif c[0] == "stop":
                    tgt = None
            if tgt:                                   # the sim's boss walks straight to its goto target
                dx, dy = tgt[0] - bx, tgt[1] - by
                d = math.hypot(dx, dy)
                st = min(d, speed_b * 0.2)
                if d > 1e-6:
                    bx, by = bx + dx / d * st, by + dy / d * st
                    path_len += st
            trace.append((t, rx, ry, bx, by))
            t += 0.2
        m.gl = gl
        return sim, logs, path_len, trace, m

    # D1: robot at (5,0) walks toward the boss at (1,0) at 0.3 m/s and stops at 1.6 m away
    def toward(t):
        return (max(2.6, 4.6 - 0.3 * t), 0.0)
    sim, logs, plen, trace, m = run(toward, (1.0, 0.0))
    gotos = [c for c in sim.calls if c[0] == "goto"]
    far_side = [g for g in gotos if g[1] > 3.0]      # targets behind the robot (toward its start) = chase
    print(f"    gotos={gotos[:4]} path={plen:.2f} m logs={logs}")
    check("D1 no goto behind the robot (no chase)", not far_side, far_side)
    check("D1 boss moved < 0.3 m while the robot came", plen < 0.3, f"{plen:.2f}")
    check("D1 logged waiting once", logs.count("店長がこちらへ来るので、その場で待つ") == 1, logs)
    check("D1 boss looks at the robot while waiting", any(c[0] == "look" for c in sim.calls))

    # D1b: robot stops 1.4 m away (typical talk distance) -> no side-step either
    sim, logs, plen, trace, m = run(lambda t: (max(2.4, 4.6 - 0.3 * t), 0.0), (1.0, 0.0), secs=16)
    check("D1b robot stops at 1.4 m -> boss never side-steps / moves", plen < 0.05 and
          not [c for c in sim.calls if c[0] == "goto"], (plen, sim.calls[:6]))
    # D1c: robot keeps walking right into the boss (< SIDESTEP_DIST) -> boss steps aside (old safety kept)
    sim, logs, plen, trace, m = run(lambda t: (4.0 - 0.3 * t, 0.0), (1.0, 0.0), secs=12)
    check("D1c robot walks into the boss -> side-step", any(abs(c[2]) > 0.5 for c in sim.calls if c[0] == "goto"),
          sim.calls[-6:])
    # D2: robot passes 1.4 m beside the boss (direction dot < 0.5, but its path goes near the boss) -> wait, no chase
    m0 = ai_boss.Mover.__new__(ai_boss.Mover)
    check("D2a heading-near rule alone (dot 0.39, path 1.4 m)",
          m0.robot_coming((0.6, 1.4), (0.0, 0.0), -1.0, 0.0, 0.5, math.hypot(0.6, 1.4)))
    check("D2b path 2.5 m beside -> not coming", not m0.robot_coming((0.6, 2.5), (0.0, 0.0), -1.0, 0.0, 0.5, 2.57))
    sim, logs, plen, _, m = run(lambda t: (3.0 - 0.3 * t, 1.4), (0.0, 0.0), secs=8)
    check("D2 robot walking past 1.4 m beside -> boss waits (moves < 0.2 m)",
          "店長がこちらへ来るので、その場で待つ" in logs and plen < 0.2, (logs, plen))

    # D3: robot walks AWAY (guiding) -> boss still follows behind (regression)
    sim, logs, plen, trace, m = run(lambda t: (2.0 + 0.3 * t, 0.0), (0.5, 0.0), secs=10)
    last = trace[-1]
    check("D3 robot walking away -> boss follows", plen > 1.5 and math.hypot(last[1] - last[3], last[2] - last[4]) < 2.5,
          f"path={plen:.2f} end_d={math.hypot(last[1] - last[3], last[2] - last[4]):.2f}")

    # D4: robot far (6 m) and coming -> boss approaches on the robot's near side, never goes behind it
    sim, logs, plen, trace, m = run(lambda t: (6.5 - 0.3 * t, 0.0), (0.5, 0.0), secs=6)
    gotos = [c for c in sim.calls if c[0] == "goto"]
    behind = [g for g, tr in zip(gotos, trace) if g[1] > trace[-1][1]]
    check("D4 far + coming -> boss goes toward the robot, never behind it",
          m.gl and all(g[1] < rp[0] - 0.5 for g, rp in m.gl), m.gl[:5])

    # D5: idle boss, robot walks straight toward it -> stays idle (no '…ついて行く' then chase)
    sim, logs, plen, _, m = run(toward, (1.0, 0.0), mode="idle")
    check("D5 idle + robot coming -> stays idle", m.mode == "idle" and plen == 0.0 and
          "店長が歩き出したので、ついて行く" not in logs, (m.mode, logs))


def _patch_local(tts_s=0.0, llm_timeout=None):
    LR.LocalRealtime.resolve_model = staticmethod(lambda *a, **k: "mock")
    LR.LocalRealtime._tools_supported = staticmethod(lambda *a, **k: True)
    LR.LocalRealtime._tts_sync = lambda self, text: (time.sleep(tts_s), b"\x00\x00" * 2400)[1]
    if llm_timeout is not None:
        LR.LocalRealtime.LLM_TIMEOUT_S = llm_timeout


async def test_opening_cancel():
    print("[E] LINE2 survives reply_when_quiet being cancelled by speech_started")
    _patch_local(tts_s=0.8)
    b = make_boss()
    b.step, b.robot_voice_ts = 0, now() - 5.0
    b.ws = LR.LocalRealtime(log=lambda s: print("   ", s))
    rx = asyncio.ensure_future(b.recv_loop())
    b.pending = asyncio.ensure_future(b.reply_when_quiet())
    t0 = _real()
    while not b.response_active and _real() - t0 < 3:        # say_exact(LINE2) started (synthesis 0.8 s)
        await asyncio.sleep(0.02)
    await asyncio.sleep(0.2)
    b.ws._emit({"type": "input_audio_buffer.speech_started"})  # robot talks over -> recv_loop cancels pending
    await asyncio.sleep(0.1)
    check("E pending was cancelled", b.pending.done())
    t1 = _real()
    while b.response_active and _real() - t1 < 5:
        await asyncio.sleep(0.05)
    await b.ws.close()
    await asyncio.wait_for(rx, 3)
    L = lines(b)
    check("E LINE2 still said + response.done cleared response_active within ~1 s",
          ("部長: " + ai_boss.LINE2) in L and not b.response_active and _real() - t1 < 2.0, (L, b.response_active))
    check("E opening step advanced to 1 (next robot reply -> 本題)", b.step == 1)


def test_detour_once():
    print("[F] detour line once per leg")
    route = types.SimpleNamespace(keepouts=lambda: [(3.0, 0.0, 0.6)])
    old_route = ai_boss._ROUTE
    ai_boss._ROUTE = route
    try:
        sim, logs = FakeSim(), []
        m = ai_boss.Mover.__new__(ai_boss.Mover)
        m.sim, m.log = sim, lambda k, t: logs.append(t)
        m.mode, m.target, m._last_goto, m._robot_hist = "follow", None, (None, 0.0), []
        m._follow_quiet_since, m._waiting, m._last_look = None, False, 0.0
        import threading
        m._lock = threading.Lock()
        bx, by = 0.0, 0.0
        for k in range(60):                              # 12 s: robot on the far side of the table, walking around
            rx, ry = 6.0 + 0.4 * math.sin(k / 5), 0.3 * math.cos(k / 4)
            sim.b = (bx, by, 0.0)
            m._tick((rx, ry, 0.0, 0), (bx, by, 0.0, 0), 2000.0 + k * 0.2)
            bx = min(bx + 0.02, 1.5)                     # boss creeps toward the table (still in front of it)
        n1 = sum("丸テーブルを避けて" in l for l in logs)
        check("F follow: detour logged once in 60 ticks", n1 == 1, logs)
        sim.r = (7.0, 0.0, 0.0)
        m.walk_to("右奥の棚の前")                          # new leg -> logged once more
        for k in range(20):
            m._tick((7.0, 1.5, 0.0, 0), (bx, by, 0.0, 0), 2020.0 + k * 0.2)
        n2 = sum("丸テーブルを避けて" in l for l in logs)
        check("F new walk_to leg -> one more line", n2 == 2, logs)
    finally:
        ai_boss._ROUTE = old_route


async def test_topic_seq():
    print("[G] topic credited by request seq / response id")
    T = dict(TOPIC)
    b = make_boss([T])
    # an older non-topic request (seq 1) is in flight in the engine; Boss sends the topic request (seq 2)
    await b.create_response(topic=False)
    s_old = b._seq
    await feed(b, [{"type": "response.created", "response": {"id": "rOld", "metadata": {"boss_seq": str(s_old)}}}])
    await b.create_response()
    s_top = b.topic_pending["seq"]
    check("G request carries metadata.boss_seq + event_id", b.sent[-1]["event_id"] == f"boss_req_{s_top}"
          and b.sent[-1]["response"]["metadata"] == {"boss_seq": str(s_top)})
    await feed(b, [{"type": "response.output_audio_transcript.done", "transcript": "うん、入口の棚だね。", "response_id": "rOld"},
                   {"type": "response.done", "response": {"id": "rOld", "status": "completed", "metadata": {"boss_seq": str(s_old)}}}])
    L = lines(b)
    check("G older reply's transcript NOT credited to the topic", not any("話題" in l for l in L) and b.topic_pending, L)
    check("G older reply's done keeps waiting for the topic request", b.response_active)
    await feed(b, [{"type": "response.created", "response": {"id": "rTop", "metadata": {"boss_seq": str(s_top)}}},
                   {"type": "response.output_audio_transcript.done", "transcript": "ところで照明は暗くない?", "response_id": "rTop"},
                   {"type": "response.done", "response": {"id": "rTop", "status": "completed", "metadata": {"boss_seq": str(s_top)}}}])
    L = lines(b)
    check("G topic credited right before its own reply", L[-2:] == ["情報: (この回の話題を出す: lighting)", "部長: ところで照明は暗くない?"]
          and not b.response_active, L)

    # refusal matched by event_id (even > 3 s after the request); a refusal of another request doesn't touch the topic
    b = make_boss([dict(TOPIC)])
    await b.create_response()
    s_top = b.topic_pending["seq"]
    OFF[0] += 5
    await feed(b, [{"type": "error", "error": {"code": "conversation_already_has_active_response", "event_id": "boss_req_999"}}])
    check("G refusal of another request -> topic still pending", b.topic_pending and not any("断られた" in l for l in lines(b)))
    await feed(b, [{"type": "error", "error": {"code": "conversation_already_has_active_response", "event_id": f"boss_req_{s_top}"}}])
    check("G refusal by event_id (5 s later) -> not-voiced line + re-armed",
          any("前の返事の最中で断られた" in l for l in lines(b)) and not b.scenario["topics"][0]["used"], lines(b))

    # watchdog gave up on the topic request, then its reply arrives late -> credited (truthful), not injected again
    b = make_boss([dict(TOPIC)])
    b.WATCHDOG_S = 0.5
    await b.create_response()
    s_top = b.topic_pending["seq"]
    task = asyncio.ensure_future(b.response_watchdog())
    OFF[0] += 2
    await asyncio.sleep(1.2)
    task.cancel()
    await feed(b, [{"type": "response.created", "response": {"id": "rLate", "metadata": {"boss_seq": str(s_top)}}},
                   {"type": "response.output_audio_transcript.done", "transcript": "照明、暗くないかな?", "response_id": "rLate"},
                   {"type": "response.done", "response": {"id": "rLate", "status": "completed", "metadata": {"boss_seq": str(s_top)}}}])
    L = lines(b)
    check("G late reply after watchdog -> topic logged before it", L[-2:] == ["情報: (この回の話題を出す: lighting)", "部長: 照明、暗くないかな?"], L)
    await b.create_response()
    check("G ... and not injected again", TOPIC["text"] not in b.sent[-1]["response"].get("instructions", ""))


def test_mover_survives():
    print("[H] Mover loop survives _tick exceptions")
    import threading
    m = ai_boss.Mover.__new__(ai_boss.Mover)
    m.sim = FakeSim()
    n = {"calls": 0, "ok": 0}

    def bad_tick(r, b, t):
        n["calls"] += 1
        if n["calls"] <= 3:
            raise ZeroDivisionError("boom")
        n["ok"] += 1
    m._tick = bad_tick
    th = threading.Thread(target=m._loop, daemon=True)
    th.start()
    time.sleep(1.6)
    check("H loop alive and ticking after 3 exceptions", th.is_alive() and n["ok"] >= 2, n)
    check("H same error reported once (rate-limited)", len(m._tick_err) == 1)
    m._tick = lambda *a: n.__setitem__("ok", -999)      # stop counting (thread is a daemon)


async def test_watchdog_slow_local():
    print("[I] watchdog vs slow local reply (LLM 2.4 s + TTS 1.6 s > watchdog 3 s)")
    import os
    check("I default watchdog = LLM timeout + TTS margin",
          os.environ.get("AI_BOSS_RESPONSE_WATCHDOG_S") or ai_boss.Boss.WATCHDOG_S ==
          float(os.environ.get("AI_BOSS_LLM_TIMEOUT_S", "20")) + float(os.environ.get("AI_BOSS_TTS_MARGIN_S", "12")),
          ai_boss.Boss.WATCHDOG_S)
    _patch_local(tts_s=1.6, llm_timeout=6.0)

    class SlowResp(FakeResp):
        def __iter__(self):
            for p in ["なるほど。", "ところで照明は", "暗くないかな?"]:
                time.sleep(0.8)
                yield ("data: " + json.dumps({"choices": [{"delta": {"content": p}}]}, ensure_ascii=False) + "\n").encode()
            yield b"data: [DONE]\n"
    LR.urllib.request.urlopen = lambda req, timeout=None: SlowResp(timeout)
    b = make_boss([dict(TOPIC)])
    b.WATCHDOG_S = 3.0
    b.ws = LR.LocalRealtime(log=lambda s: print("   ", s))
    rx = asyncio.ensure_future(b.recv_loop())
    wd = asyncio.ensure_future(b.response_watchdog())
    await b.create_response()
    t0 = _real()
    while b.response_active and _real() - t0 < 12:
        await asyncio.sleep(0.1)
    await asyncio.sleep(1.1)
    wd.cancel()
    await b.ws.close()
    await asyncio.wait_for(rx, 3)
    L = lines(b)
    ev = b.events.getvalue()
    check("I no watchdog give-up, topic voiced, local_progress recorded",
          not any("返事待ちをやめる" in l for l in L) and any("この回の話題を出す: lighting" in l for l in L)
          and "response.local_progress" in ev, L)
    check("I reply took longer than the watchdog in total", _real() - t0 > 3.0)


async def test_topic_pregen():
    print("[J] opening topic pre-generated right after LINE2 (no ~6 s silence after the robot's 「はい」)")
    _patch_local()
    tts = []
    LR.LocalRealtime._tts_sync = lambda self, text: (tts.append(text), time.sleep(0.3), b"\x00\x00" * 2400)[2]
    PARTS = ["<think>考え中</think>新商品を", "中央の丸テーブルに山積みにしたいんだ(笑顔)。", "目立つ場所だからね♪。",
             "三文目だよ。", "四文目は言わない。"]
    WANT = "新商品を中央の丸テーブルに山積みにしたいんだ。目立つ場所だからね。三文目だよ。"

    def fake_llm(slow_first):
        seen = []

        def stream(body, on_delta, timeout=None, stop=None):
            seen.append(body)
            end = _real() + (3.0 if slow_first and len(seen) == 1 else 0.1)
            while _real() < end:
                if stop is not None and stop.is_set():
                    return
                time.sleep(0.02)
            for p in PARTS:
                on_delta({"choices": [{"delta": {"content": p}}]})
        return seen, stream

    async def opening(slow_first=False):
        b = make_boss()
        b.step, b.robot_voice_ts = 0, now() - 5.0
        b.ws = LR.LocalRealtime(log=lambda s: print("   ", s))
        seen, b.ws._llm_stream = fake_llm(slow_first)
        rx = asyncio.ensure_future(b.recv_loop())
        await b.reply_when_quiet()                          # step 0 -> LINE2, pre-generation starts
        t0 = _real()
        while b.response_active and _real() - t0 < 3:
            await asyncio.sleep(0.02)
        return b, seen, rx

    async def robot_says_hai(b):
        b.ws.history.append({"role": "user", "content": "店長: はい"})
        b.robot_voice_ts = now() - 5.0

    async def wait_line(b, want, limit=3.0):
        t0 = _real()
        while ("部長: " + want) not in lines(b) and _real() - t0 < limit:
            await asyncio.sleep(0.02)
        return _real() - t0

    async def finish(b, rx):
        await b.ws.close()
        await asyncio.wait_for(rx, 3)

    # J1: pre-generation ready -> said at once from the cached audio, no LLM request for it
    b, seen, rx = await opening()
    check("J1 LINE2 said, step 1, pre-generation started", ("部長: " + ai_boss.LINE2) in lines(b) and b.step == 1
          and getattr(b, "_topic_pre", None) is not None, lines(b))
    await asyncio.sleep(0.8)                                # the robot's 「はい」 takes longer than LLM 0.1 s + TTS 0.3 s
    msgs = seen[0]["messages"] if seen else []
    check("J1 pre-generation: history + assumed 「はい」 + the topic instruction, no tools",
          len(msgs) == 4 and msgs[1] == {"role": "assistant", "content": ai_boss.LINE2}
          and msgs[2]["content"] == "店長: はい" and ai_boss.TOPIC_OPENING in msgs[3]["content"]
          and "tools" not in seen[0], msgs)
    check("J1 pre-generation leaves the conversation record alone", len(b.ws.history) == 1, b.ws.history)
    await robot_says_hai(b)
    n_sent = len(b.sent)
    t1 = _real()
    await b.reply_when_quiet()
    dt = await wait_line(b, WANT)
    await finish(b, rx)
    check("J1 topic said within ~1 s of the reply turn (gap 0.9 s already passed)", dt < 0.6 and _real() - t1 < 1.0,
          (round(dt, 2), lines(b)))
    check("J1 cleaned text (no think / parentheses / ♪, 3 sentences max), step 2",
          ("部長: " + WANT) in lines(b) and b.step == 2, lines(b))
    check("J1 no response.create for the topic, audio synthesized once",
          not any(e.get("type") == "response.create" for e in b.sent[n_sent:]) and tts.count(WANT) == 1
          and len(seen) == 1, (b.sent[n_sent:], tts))
    check("J1 the topic is in the boss's own record after it is said",
          b.ws.history[-1] == {"role": "assistant", "content": WANT}, b.ws.history[-2:])

    # J2: pre-generation too slow (3 s > TOPIC_PRE_WAIT_S) -> normal response.create, the slow one is cancelled
    tts.clear()
    b, seen, rx = await opening(slow_first=True)
    await robot_says_hai(b)
    n_sent = len(b.sent)
    t1 = _real()
    await b.reply_when_quiet()
    waited = _real() - t1
    creates = [e for e in b.sent[n_sent:] if e.get("type") == "response.create"]
    check("J2 waited ~TOPIC_PRE_WAIT_S then asked the model the usual way",
          ai_boss.TOPIC_PRE_WAIT_S - 0.1 < waited < ai_boss.TOPIC_PRE_WAIT_S + 0.6 and len(creates) == 1
          and ai_boss.TOPIC_OPENING in creates[0]["response"].get("instructions", "") and b.step == 2,
          (round(waited, 2), creates))
    await wait_line(b, WANT, 4.0)
    await asyncio.sleep(0.3)
    await finish(b, rx)
    check("J2 topic said once (from the normal reply), the slow pre-generation was dropped",
          lines(b).count("部長: " + WANT) == 1 and getattr(b, "_topic_pre", None) is None, lines(b))

    # J3: the robot talks again while waiting -> cancelled, step stays 1, the next reply turn uses the pre-generation
    tts.clear()
    b, seen, rx = await opening(slow_first=True)
    await robot_says_hai(b)
    b.pending = asyncio.ensure_future(b.reply_when_quiet())
    await asyncio.sleep(0.5)
    b.pending.cancel()
    await asyncio.sleep(0.05)
    check("J3 cancelled while waiting: step still 1, pre-generation kept",
          b.step == 1 and getattr(b, "_topic_pre", None) is not None and not b._topic_pre.done())
    await asyncio.sleep(3.0)
    await robot_says_hai(b)
    await b.reply_when_quiet()
    await wait_line(b, WANT)
    await finish(b, rx)
    check("J3 the next reply turn says the pre-generated topic, no response.create",
          lines(b).count("部長: " + WANT) == 1 and b.step == 2
          and not any(e.get("type") == "response.create" for e in b.sent), lines(b))


async def main_review():
    await test_opening_cancel()
    test_detour_once()
    await test_topic_seq()
    test_mover_survives()
    await test_watchdog_slow_local()
    await test_topic_pregen()


async def main():
    await test_topics()
    await test_topic_e2e()
    await test_wander()
    test_chase()
    await main_review()
    print("ALL PASS" if all(ok) else f"FAILURES: {ok.count(False)}")
    return all(ok)


sys.exit(0 if asyncio.run(main()) else 1)
