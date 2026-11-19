"""★ 2026-10-10 offline: 「部長だけ停止」(/api/stop) の後の端末3 の止め忘れ (T3_IDLE_STOP_S の数え) と、
「分析して改善に回す」ボタンが improve_request.py に --yes を付ける (標準入力は渡さない・記録中/分析中の試合は渡さない) ことを
偽のプロセスで確かめる (端末3・部長・OpenAI は使わない)。
  A この画面の端末3: 部長だけ停止 → 試合は開いたまま・数え始め → 時間で端末3 を止めて締める (採点しない・料金は数える)
  B 部長を始め直すと取り消し
  C タイマーを再開すると取り消し、また一時停止すると数え直し
  D 手で起動した端末3: 今までどおりすぐ締める (数えない)
  E 時間切れ: 今までどおり (端末3 を止めて採点。数えない)
  F AI_BOSS_T3_IDLE_STOP_S=0: すぐ止める
  G HTTP: /api/stop の返事・/api/status の t3_idle_stop・赤い帯の「今すぐ止める」(matchstop analyze=false)
  H バックスペース (部長が動いている時) も数える
  J improve ボタン: --yes・stdin は /dev/null・採点しない試合と記録中の試合は渡さない"""
import http.client
import json
import os
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import panel_harness as H  # noqa: E402

WP, SC = H.load("idle")
check = H.check
WP.FIRST_LINE_S, WP.WARMUP_ALLOW_S = 1000.0, 0.0       # 最初の一言の見張りはここでは働かせない
SPOKE = '{"t": 0.2, "kind": "boss", "text": "こんばんは。ここの清水店長だよね。"}\n'


def next_second():
    t = int(time.time())
    while int(time.time()) == t:
        time.sleep(0.02)


def fresh():
    next_second()
    return H.make_panel(WP)


def kinds(d):
    return [e["kind"] for e in H.events(d)]


def spoke_and_timer(p, d, elapsed=60):
    (Path(d) / "conversation.jsonl").write_text(SPOKE, encoding="utf-8")
    p.timer.update(start=time.monotonic() - elapsed, auto=True)
    p._watch_once()


print("== A この画面が起動した端末3: 部長だけ停止 → 数え → 端末3 を止めて締める")
p = fresh()
d, boss, t3 = H.start_match(p)
spoke_and_timer(p, d)
check("A running before stop", (p.run is not None, boss.poll() is None, t3.poll() is None), (True, True, True))
ok, msg = p.stop()
note = p.t3_idle_note()
check("A stop ok, boss stopped, terminal 3 left running", (ok, boss.dead, t3.poll() is None), (True, True, True))
check("A run still open (boss can be restarted)", p.run is not None and p.run["dir"] == d, True)
check("A run marked boss_stopped_at", bool(p.run.get("boss_stopped_at")), True)
check("A note warns about the open OpenAI session", "OpenAI に接続したまま" in note and "60 秒" in note, True)
check("A timer paused by stop", (p.timer["start"], p.timer["acc"] > 0), (None, True))
check("A status before the watch tick: no countdown yet", p.t3_idle_status(), None)
p._watch_once()
st = p.t3_idle_status()
check("A countdown armed after the watch tick", st is not None and st["run"] == d.name and 59 <= st["left_s"] <= 60, True)
check("A event t3_idle_countdown", "t3_idle_countdown" in kinds(d), True)
p._watch_once()
check("A not expired yet: terminal 3 still running", (p.run is not None, t3.poll() is None), (True, True))
p.t3_idle["deadline"] = time.time() - 0.01           # 60 秒たった
p._watch_once()
check("A expired: terminal 3 stopped (SIGINT to its group)", (t3.dead, (t3.pid, 2) in H.KILLS), (True, True))
check("A run closed", p.run, None)
check("A not analyzed (no OpenAI scoring)", p.ANALYZED, [])
check("A cost still accounted", [c[0] for c in p.COSTED], [d.name])
m = H.meta(d)
check("A meta analysis skipped, not boss_failed", (m["analysis"]["skipped"], m["analysis"]["boss_failed"]), (True, False))
check("A why mentions the boss stop + re-analyze hint", "部長を止めた後 60 秒" in m["analysis"]["why"]
      and "分析し直す" in m["analysis"]["why"], True)
check("A end_reason", m["end_reason"], "部長を止めた後、端末3 を止めた (60 秒)")
check("A run state skipped", p.run_state(d.name)["state"], "skipped")
check("A status countdown gone", p.t3_idle_status(), None)
check("A events order", [k for k in kinds(d) if k in ("boss_stop", "t3_idle_countdown", "t3_idle_stop", "t3_stop",
                                                       "analysis_skipped")],
      ["boss_stop", "t3_idle_countdown", "t3_idle_stop", "t3_stop", "analysis_skipped"])
check("A timer reset for the next match", (p.timer["start"], p.timer["acc"], p.timer["done"]), (None, 0.0, False))
check("A message", p.message.startswith("⚠ 部長を止めた後 60 秒") and "採点しません" in p.message, True)

print("== B 部長を始め直すと取り消し")
p = fresh()
d, boss, t3 = H.start_match(p)
spoke_and_timer(p, d)
p.stop()
p._watch_once()
check("B armed", p.t3_idle_status() is not None, True)
ok, msg = p.start({"style": "standard", "video_views": []})
boss2 = H.FakeProc.find("ai_boss.py")[-1]
check("B boss restarted on the same terminal 3 and run", (ok, boss2 is not boss, boss2.poll() is None, p.run["dir"] == d),
      (True, True, True, True))
check("B boss_stopped_at cleared", "boss_stopped_at" in p.run, False)
p._watch_once()
check("B countdown cancelled", (p.t3_idle_status(), p.t3_idle), (None, None))
check("B event t3_idle_cancel", "t3_idle_cancel" in kinds(d), True)
p.t3_idle = None
p._watch_once()
check("B terminal 3 + run untouched", (t3.poll() is None, p.run is not None), (True, True))
p.match_stop(analyze=False, reason="test cleanup")

print("== C タイマーの再開で取り消し、また一時停止で数え直し")
p = fresh()
d, boss, t3 = H.start_match(p)
spoke_and_timer(p, d)
p.stop()
p._watch_once()
first = dict(p.t3_idle)
check("C armed", p.t3_idle_status() is not None, True)
ok, msg = p.timer_cmd("start", None, {"style": "standard"})     # 「▶ 再開」(画面は部長の設定も送る)
check("C resume accepted, timer running, no new boss", (ok, bool(p.timer["start"]), H.FakeProc.find("ai_boss.py")[-1] is boss),
      (True, True, True))
p._watch_once()
check("C countdown cancelled while the timer runs", p.t3_idle_status(), None)
time.sleep(0.05)
p.timer_cmd("pause")
p._watch_once()
st = p.t3_idle_status()
check("C paused again → countdown restarts from the full time", st is not None and st["left_s"] >= 59.9
      and p.t3_idle["since"] > first["since"], True)
p.match_stop(analyze=False, reason="test cleanup")
check("C matchstop clears the countdown", p.t3_idle_status(), None)

print("== D 手で起動した端末3: 今までどおりすぐ締める (数えない)")
p = fresh()
d, boss, t3 = H.start_match(p, ready_t3=True)
spoke_and_timer(p, d)
p.stop()
check("D run closed at once, analyzed (as before)", (p.run, p.ANALYZED), (None, [d.name]))
check("D no note, no countdown", (p.t3_idle_note(), p.t3_idle_status()), ("", None))
p._watch_once()
check("D no countdown events", "t3_idle_countdown" in kinds(d), False)

print("== E 時間切れ: 今までどおり (端末3 を止めて採点。数えない)")
p = fresh()
d, boss, t3 = H.start_match(p)
spoke_and_timer(p, d, elapsed=301)
check("E time up: t3 stopped, analyzed", (p.run, t3.dead, p.ANALYZED), (None, True, [d.name]))
check("E no countdown", ("t3_idle_countdown" in kinds(d), "t3_idle_stop" in kinds(d), p.t3_idle_status()), (False, False, None))

print("== F AI_BOSS_T3_IDLE_STOP_S=0: 部長を止めたらすぐ (次の見張りで) 端末3 も止める")
WP.T3_IDLE_STOP_S = 0.0
p = fresh()
d, boss, t3 = H.start_match(p)
spoke_and_timer(p, d)
p.stop()
check("F note says immediately", "すぐに" in p.t3_idle_note(), True)
p._watch_once()
check("F terminal 3 stopped on the next tick, run closed, not analyzed", (t3.dead, p.run, p.ANALYZED), (True, None, []))
check("F why", "部長を止めたので" in H.meta(d)["analysis"]["why"], True)
WP.T3_IDLE_STOP_S = 60.0

print("== G HTTP: /api/stop の返事・/api/status・赤い帯の「今すぐ止める」")
p = fresh()
d, boss, t3 = H.start_match(p)
spoke_and_timer(p, d)
srv = WP.ThreadingHTTPServer(("127.0.0.1", 0), WP.make_handler(p))
port = srv.server_address[1]
threading.Thread(target=srv.serve_forever, daemon=True).start()


def req(method, path, body=None):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=20)
    data = None if body is None else json.dumps(body).encode()
    c.request(method, path, body=data, headers={"Content-Type": "application/json"} if data is not None else {})
    r = c.getresponse()
    out = r.status, json.loads(r.read() or b"{}")
    c.close()
    return out


p.status = WP.Panel.status.__get__(p)
code, j = req("POST", "/api/stop", {})
check("G POST /api/stop ok", (code, j.get("ok")), (200, True))
check("G reply warns (OpenAI session left open + countdown)", "OpenAI に接続したまま" in j.get("message", ""), True)
check("G panel message = reply (page notice)", p.message, j.get("message"))
code, s = req("GET", "/api/status")
check("G status before the tick: t3_idle_stop None, t3_idle_stop_s 60", (s.get("t3_idle_stop"), s.get("t3_idle_stop_s")),
      (None, 60.0))
check("G status has t3_idle_stop key (new panel)", "t3_idle_stop" in s, True)
p._watch_once()
code, s = req("GET", "/api/status")
ti = s.get("t3_idle_stop") or {}
check("G status countdown", (ti.get("run"), ti.get("total_s"), 0 < (ti.get("left_s") or 0) <= 60), (d.name, 60.0, True))
check("G status warning text for API users", "OpenAI に接続したまま" in (ti.get("warning") or ""), True)
code, j = req("POST", "/api/matchstop", {"analyze": False, "reason": "部長を止めた後、端末3 を止めた"})
check("G banner stop-now (matchstop analyze=false)", (code, t3.dead, p.run, p.ANALYZED), (200, True, None, []))
check("G why", H.meta(d)["analysis"]["why"], "試合を止めました (部長を止めた後、端末3 を止めた)")
code, s = req("GET", "/api/status")
check("G status countdown gone", s.get("t3_idle_stop"), None)
srv.shutdown()
html = (H.REPO / "panel.html").read_text(encoding="utf-8")
check("G panel.html has the red banner + countdown + stop-now", all(x in html for x in (
    'id="t3Idle"', "s.t3_idle_stop", 't3IdleCd', '"/api/matchstop", {analyze: false')), True)

print("== H バックスペース (部長が動いている時) も数える")
p = fresh()
d, boss, t3 = H.start_match(p)
spoke_and_timer(p, d)
ok, msg = p.backspace()
check("H boss stopped, t3 left, message warns", (boss.dead, t3.poll() is None, "OpenAI に接続したまま" in msg), (True, True, True))
p._watch_once()
check("H countdown armed", p.t3_idle_status() is not None, True)
p.match_stop(analyze=False, reason="test cleanup")

print("== K 重なり: 締めている最中は部長を始めない / 数え終わりの直前に部長が始まっていたら止めない")
p = fresh()
d, boss, t3 = H.start_match(p)
spoke_and_timer(p, d)
p.stop()
p._watch_once()
cur = dict(p.t3_idle)
p.run["aborting"] = True
ok, msg = p.start({"style": "standard", "video_views": []})
check("K start refused while the run is closing", (ok, "締めているところ" in msg), (False, True))
p.run.pop("aborting")
ok, msg = p.start({"style": "standard", "video_views": []})      # 部長が始まった (数え終わりの見張りより先に)
check("K start ok again", ok, True)
p._t3_idle_stop(cur)                                             # 古い数えで止めに来ても
check("K idle stop does nothing while a boss runs", (p.run is not None, t3.poll() is None, "aborting" in p.run),
      (True, True, False))
p.match_stop(analyze=False, reason="test cleanup")

print("== J improve ボタン: --yes・stdin は /dev/null・採点しない試合と記録中の試合は渡さない")
p = fresh()
for name, meta, conv in (("20990101_000001_standard", {"ended_wall": 1}, SPOKE),
                         ("20990101_000002_stubborn", {"ended_wall": 1, "analysis": {"skipped": True, "why": "x",
                                                                                       "boss_failed": True}}, SPOKE)):
    (WP.RUNS / name).mkdir()
    (WP.RUNS / name / "meta.json").write_text(json.dumps(meta), encoding="utf-8")
    (WP.RUNS / name / "conversation.jsonl").write_text(conv, encoding="utf-8")
cur = p.begin_run({"style": "standard", "video_views": []})          # 記録中の試合 (渡さない)
log = SC / "fake_improve.log"
log.unlink(missing_ok=True)
fake = SC / "fake_improve.py"           # improve_request.py の代わり (引数と標準入力を書くだけ。OpenAI には何も送らない)
fake.write_text("#!" + sys.executable + "\nimport os, sys\nst, dn = os.fstat(0), os.stat(os.devnull)\n"
                "open(" + repr(str(log)) + ", 'a').write('ARGS ' + ' '.join(sys.argv[1:]) + '\\n' + "
                "('STDIN devnull' if (st.st_rdev, st.st_mode) == (dn.st_rdev, dn.st_mode) else 'STDIN other') + '\\n')\n"
                "print('[改善] 改善依頼書: fake.md')\n")
os.chmod(fake, 0o755)
WP.PY = str(fake)
WP.subprocess.Popen = H.REAL_POPEN
try:
    ok, msg = p.improve_async("new")
    end = time.time() + 15
    while time.time() < end and not (log.exists() and "ARGS" in log.read_text() and p.improving is None):
        time.sleep(0.05)
finally:
    WP.subprocess.Popen = H.FakeProc
lines = log.read_text().splitlines() if log.exists() else []
args = next((l for l in lines if l.startswith("ARGS ")), "")
check("J improve started", ok, True)
check("J --yes passed (button = explicit user action)", args.split()[-1:] == ["--yes"], True)
check("J explicit --runs: normal run only (skipped + recording run excluded)",
      ("--runs" in args, "20990101_000001_standard" in args, "20990101_000002_stubborn" in args, cur.name in args),
      (True, True, False, False))
check("J stdin is /dev/null (never waits for y/N on the terminal-4 tty)", "STDIN devnull" in lines, True)
check("J panel message on success", p.message, "改善依頼書ができました (「改善依頼」タブ)")
check("J busy_runs has the recording run", cur.name in p.busy_runs(), True)
srv = WP.ThreadingHTTPServer(("127.0.0.1", 0), WP.make_handler(p))
port = srv.server_address[1]
threading.Thread(target=srv.serve_forever, daemon=True).start()
code, j = req("GET", "/api/improvements")
check("J GET /api/improvements pending_runs: normal only", (code, "20990101_000001_standard" in j.get("pending_runs", []),
      "20990101_000002_stubborn" in j.get("pending_runs", []), cur.name in j.get("pending_runs", [])), (200, True, False, False))
srv.shutdown()
p.end_run("test cleanup")
print("killpg calls (fake pids only):", len(H.KILLS))
H.done()
