"""★ 2026-10-10 offline: web_panel の試合の見張り (review #1/#2/#8) を偽のプロセスで確かめる (端末3・部長・OpenAI は使わない)。
  1a 部長が最初の一言の前に終わる (この画面の端末3) → 端末3 を止め、採点しない (料金は数える)、理由 = 部長の記録の最後の行
  1b 同じ (手で起動した端末3) → 端末3 は止めず、止めるように知らせる
  1c 部長が途中で終わる → 止めて採点しない
  1d 部長がタイマーの終わりに自分で終わる → 時間切れと同じ (端末3 を止めて採点する)
  1e 見張り: 端末3 の起動から FIRST_LINE_S 秒、最初の一言が無い → 止める
  1f 見張り: 部長が頭のモデルを読み込み中 → その分だけ長く待つ
  1g この試合の端末3 が部長の前に終わった → すぐ止める
  1h 部長の失敗の印 (local_realtime の BOSS_FAILED_MARK) → 止めて採点しない
  1i 端末3 の準備の後に部長を始められない → 端末3 を残さない
  1j 部長の最初の一言を見た試合は見張りが止めない / 部長が一言も話さずに終わった試合は採点しない
  1k 部長の準備 (preflight) がだめなら、試合の記録も端末3 も作らない
  8  matchstop analyze=false でも料金は数える (api_cost.py を呼ぶ。実際の run_cost は手元の記録だけで cost.json を作る)"""
import json
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import panel_harness as H  # noqa: E402

WP, SC = H.load("watch")
check = H.check
WP.FIRST_LINE_S, WP.WARMUP_ALLOW_S = 1.0, 2.0


def next_second():
    """試合フォルダの名前は秒まで (同じ秒の試合は同じフォルダになる) なので、次の秒まで待つ。"""
    t = int(time.time())
    while int(time.time()) == t:
        time.sleep(0.02)


def fresh():
    next_second()
    return H.make_panel(WP)


def boss_log(d, text):
    (Path(d) / "boss_stdout.log").write_text(text, encoding="utf-8")


def kinds(d):
    return [e["kind"] for e in H.events(d)]


print("== 1a 部長が最初の一言の前に終わる (この画面が起動した端末3)")
p = fresh()
d, boss, t3 = H.start_match(p)
check("1a terminal 3 launched by panel", t3 is not None and t3.poll() is None, True)
boss_log(d, "[ai-boss] 部長の動かし方: ローカル版 (API 代なし)\nTraceback (most recent call last):\n  File ...\n"
            "RuntimeError: 部長の頭 (LLM のサーバー http://127.0.0.1:1234/v1) に届きません: <urlopen error refused>\n")
boss.die(1)
p._watch_once()
check("1a run ended", p.run, None)
check("1a terminal 3 stopped (SIGINT to its group)", (t3.dead, (t3.pid, 2) in H.KILLS), (True, True))
check("1a no analysis", p.ANALYZED, [])
check("1a cost still accounted", [c[0] for c in p.COSTED], [d.name])
m = H.meta(d)
check("1a meta analysis skipped + boss_failed", (m["analysis"]["skipped"], m["analysis"]["boss_failed"]), (True, True))
check("1a reason has the boss error line", "RuntimeError: 部長の頭" in m["analysis"]["why"] and "最初の一言の前" in m["analysis"]["why"], True)
check("1a state", p.run_state(d.name)["state"], "skipped")
check("1a events", [k for k in kinds(d) if k in ("boss_exit", "match_abort", "t3_stop", "match_abort_done", "analysis_skipped")],
      ["boss_exit", "match_abort", "t3_stop", "match_abort_done", "analysis_skipped"])
check("1a timer reset (next start is a fresh match)", (p.timer["start"], p.timer["acc"], p.timer["done"]), (None, 0.0, False))
check("1a audio back to headset after t3 stop", len(p.HEADSET) >= 1, True)
print("   message:", p.message[:160])

print("== 1b 同じ (手で起動した端末3)")
p = fresh()
n_t3 = len(H.FakeProc.find("voice_dialogue.py"))
d, boss, t3 = H.start_match(p, ready_t3=True)
check("1b no terminal 3 launched", (t3, len(H.FakeProc.find("voice_dialogue.py"))), (None, n_t3))
boss_log(d, "[ai-boss] シミュレータの位置情報が届きません (ZMQ 5560/5564)。sim は動いていますか\n")
boss.die(1)
p._watch_once()
check("1b run ended, no analysis", (p.run, p.ANALYZED), (None, []))
check("1b manual terminal 3 not signalled (no terminal 3 process of ours)", len(H.FakeProc.find("voice_dialogue.py")), n_t3)
check("1b message tells to stop terminal 3", "ターミナル3 で Ctrl-C" in p.message, True)
check("1b reason", "シミュレータの位置情報" in H.meta(d)["analysis"]["why"], True)

print("== 1c 部長が途中 (100 秒) で終わる")
p = fresh()
d, boss, t3 = H.start_match(p)
(Path(d) / "conversation.jsonl").write_text('{"t": 0.2, "kind": "boss", "text": "こんばんは。ここの清水店長だよね。"}\n', encoding="utf-8")
p.timer.update(start=time.monotonic() - 100, auto=True)
boss.die(1)
p._watch_once()
check("1c aborted, no analysis, t3 stopped", (p.run, p.ANALYZED, t3.dead), (None, [], True))
check("1c reason", "途中 (100 秒)" in H.meta(d)["analysis"]["why"], True)

print("== 1d 部長がタイマーの終わりに自分で終わる (時間どおり)")
p = fresh()
d, boss, t3 = H.start_match(p)
(Path(d) / "conversation.jsonl").write_text('{"t": 0.2, "kind": "boss", "text": "こんばんは。ここの清水店長だよね。"}\n', encoding="utf-8")
p.timer.update(start=time.monotonic() - 299.4, auto=True)
boss.die(0)
p._watch_once()
check("1d normal end: analyzed, t3 stopped, timer done", (p.run, p.ANALYZED, t3.dead, p.timer["done"]), (None, [d.name], True, True))
check("1d end reason", H.meta(d)["end_reason"], "5分00秒経過")
check("1d not skipped", "analysis" in H.meta(d), False)

print("== 1e 見張り: 端末3 の起動から FIRST_LINE_S 秒たっても最初の一言が無い")
p = fresh()
d, boss, t3 = H.start_match(p)
p._watch_once()
check("1e not yet", p.run is not None, True)
p.t3_launch["at"] -= 5
p._watch_once()
check("1e aborted: boss + t3 stopped, no analysis", (p.run, boss.dead, t3.dead, p.ANALYZED), (None, True, True, []))
check("1e reason", "最初の一言を言いません" in H.meta(d)["analysis"]["why"], True)

print("== 1f 見張り: 頭のモデルの読み込み中は長く待つ")
p = fresh()
d, boss, t3 = H.start_match(p)
boss_log(d, "[local] qwen2.5-7b-instruct-1m はまだ読み込まれていないので、試合の前に読み込ませます (最大 120 秒)\n")
p.t3_launch["at"] -= 2.5
p._watch_once()
check("1f still running at FIRST_LINE_S + 1.5 (warm-up allowance)", p.run is not None and boss.poll() is None, True)
p.t3_launch["at"] -= 1.0
p._watch_once()
check("1f aborted after FIRST_LINE_S + WARMUP_ALLOW_S", p.run, None)

print("== 1g この試合の端末3 が部長の前に終わった (OpenAI の残高切れ等)")
p = fresh()
d, _, t3 = H.start_match(p, wait_launch=False)
check("1g pending boss", bool(p.pending_boss), True)
t3.die(1)
p._watch_once()
check("1g aborted immediately", (p.run, p.pending_boss, p.ANALYZED), (None, None, []))
check("1g reason", "端末3 (プログラム) が終わりました (終了コード 1。部長の最初の一言の前)" in H.meta(d)["analysis"]["why"], True)

print("== 1h 部長の失敗の印 (繋ぎの一言が続いた)")
p = fresh()
d, boss, t3 = H.start_match(p)
(Path(d) / "conversation.jsonl").write_text('{"t": 0.2, "kind": "boss", "text": "こんばんは。ここの清水店長だよね。"}\n', encoding="utf-8")
p.timer.update(start=time.monotonic() - 60, auto=True)
p._watch_once()
check("1h running before the mark", p.run is not None, True)
boss_log(d, "[local] 部長の頭のモデル: qwen2.5-7b-instruct-1m\n[local] ⚠ 部長の失敗: 繋ぎの一言 (部長の頭の失敗) が 3 回続きました "
            "(最後: 失敗: LM Studio の失敗)。部長の頭 (LM Studio) を確かめてください。この試合は採点しません\n")
p._watch_once()
check("1h aborted, boss + t3 stopped, no analysis", (p.run, boss.dead, t3.dead, p.ANALYZED), (None, True, True, []))
st = p.run_state(d.name)
check("1h state skipped + boss_failed", (st["state"], st["boss_failed"]), ("skipped", True))
check("1h reason", "3 回続きました" in st["why"], True)

print("== 1i 端末3 の準備の後に部長を始められない")
p = fresh()
d, _, t3 = H.start_match(p, wait_launch=False)
H.SH["t3_pids"], H.SH["pw"] = "12345", "777"
p.boss_preflight = lambda: (False, "部長の頭 (LLM のサーバー http://x:1234/v1) に届きません")
WP.time.sleep, real_sleep = (lambda s: None), WP.time.sleep       # _watch_once の 2 秒待ちを飛ばす
try:
    p._watch_once()
finally:
    WP.time.sleep = real_sleep
check("1i aborted, t3 stopped", (p.run, t3.dead, p.ANALYZED), (None, True, []))
check("1i reason", "部長を始められませんでした" in H.meta(d)["analysis"]["why"], True)

print("== 1j 最初の一言を見た試合は見張りが止めない / 一言も無い試合は採点しない")
p = fresh()
d, boss, t3 = H.start_match(p)
(WP.LOGS / "ai_boss_status.json").write_text(json.dumps({"running": True, "elapsed": 1.2, "updated": time.time(),
                                                       "log": str(d / "conversation.txt")}), encoding="utf-8")
p._watch_once()
check("1j first line seen from status", bool(p.run.get("first_line_at")), True)
p.t3_launch["at"] -= 500
p._watch_once()
check("1j watchdog does not fire after the first line", p.run is not None and boss.poll() is None, True)
p.match_stop(analyze=True)
check("1j matchstop after first line (no conversation file) → analyzed", p.ANALYZED, [d.name])
p = fresh()
d, boss, t3 = H.start_match(p)
p.match_stop(analyze=True)
check("1j matchstop before the boss spoke → not analyzed", (p.ANALYZED, "一言も話さない" in H.meta(d)["analysis"]["why"]), ([], True))

print("== 1k 部長の準備がだめなら、記録も端末3 も作らない")
p = fresh()
p.boss_preflight = lambda: (False, "部長の頭のモデル AI_BOSS_LLM_MODEL=nope がありません")
n_runs, n_t3 = len(list(WP.RUNS.glob("*/"))), len(H.FakeProc.find("voice_dialogue.py"))
H.SH["t3_pids"] = H.SH["pw"] = ""
ok, msg = p.timer_cmd("start", 300, {"style": "standard", "video_views": []})
check("1k timer start refused", ok, False)
print("   msg:", msg)
ok2, msg2 = p.start({"style": "standard"})
check("1k /api/start refused", ok2, False)
check("1k no run dir, no terminal 3", (len(list(WP.RUNS.glob("*/"))), len(H.FakeProc.find("voice_dialogue.py"))), (n_runs, n_t3))
ok3, msg3 = fresh().timer_cmd("start", 300, {"style": "no_such_style", "video_views": []})
check("1k unknown style refused before anything starts", ok3, False)

print("== 8 matchstop analyze=false でも料金を数える (api_cost.py)")
log = SC / "fake_py.log"
fake_py = SC / "fake_py.sh"
fake_py.write_text('#!/bin/bash\necho "$@" >> ' + str(log) + '\nexit 0\n')
os.chmod(fake_py, 0o755)
p = H.make_panel(WP, cost=None)
p.cost_async = WP.Panel.cost_async.__get__(p)      # 本物の cost_async (中の subprocess.run だけ本物の Popen で偽の python)
next_second()
d, boss, t3 = H.start_match(p)
WP.PY = str(fake_py)
WP.subprocess.Popen = H.REAL_POPEN
try:
    p.match_stop(analyze=False, reason="部長のモデルが違う")
    end = time.time() + 10
    while time.time() < end and p.run_state(d.name)["state"] != "skipped":
        time.sleep(0.05)
finally:
    WP.subprocess.Popen = H.FakeProc
check("8 state skipped after cost accounting", p.run_state(d.name)["state"], "skipped")
calls = log.read_text().splitlines() if log.exists() else []
check("8 api_cost.py called with the run dir", any(c.endswith(f"api_cost.py {d}") for c in calls), True)
check("8 analyze_run.py NOT called", any("analyze_run.py" in c for c in calls), False)
check("8 analysis.log notes the skip", "採点しません" in (d / "analysis.log").read_text(encoding="utf-8"), True)
# 本物の run_cost (料金の記録は一時の場所へ。手元のファイルだけを読む = OpenAI に問い合わせない)
import importlib.util  # noqa: E402
spec = importlib.util.spec_from_file_location("api_cost_t", H.REPO / "api_cost.py")
AC = importlib.util.module_from_spec(spec)
spec.loader.exec_module(AC)
AC.LEDGER = SC / "ledger.jsonl"
AC.urllib.request.urlopen = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("network blocked"))
(d / "terminal3_experiment" / "x_voice").mkdir(parents=True)
(d / "terminal3_experiment" / "x_voice" / "usage.json").write_text(json.dumps({"api": {"measured": True, "total_usd": 0.0421}}))
c = AC.run_cost(d)
check("8 run_cost on a skipped run (terminal 3 only)", (c["parts"]["terminal3"], c["parts"]["scorer"], c["total_usd"]), (0.0421, 0.0, 0.0421))
check("8 cost.json written + ledger row", ((d / "cost.json").exists(), len(AC.ledger())), (True, 1))
nb = SC / "runs" / "20990101_000000_noboss"
nb.mkdir()
(nb / "meta.json").write_text(json.dumps({"boss_model": "gpt-realtime-2.1", "started_wall": 1}), encoding="utf-8")
c2 = AC.run_cost(nb)
check("8 boss never started (no boss_stdout.log) → no 'boss on OpenAI' alert", (c2["boss_engine"], c2["alerts"]), ("local", []))
(nb / "boss_stdout.log").write_text("[ai-boss] Realtime に接続しました\n", encoding="utf-8")
check("8 boss really on Realtime → still alerted", bool(AC.run_cost(nb)["alerts"]), True)

print("== headset: _to_headset は AI 部長につないでいる時だけ機器を替える (2 回目で最初の alsa の機器に替えない)")
calls = []
def sh2(*cmd, timeout=5):
    calls.append(cmd)
    return {("pactl", "get-default-sink"): CUR["sink"], ("pactl", "get-default-source"): CUR["src"],
            ("pactl", "list", "short", "sinks"): "1 alsa_output.pci-onboard s16le\n2 alsa_output.usb-Logi_Headset s16le",
            ("pactl", "list", "short", "sources"): "3 alsa_input.usb-Logi_Headset s16le"}.get(cmd, "")
WP.sh = sh2
q = H.make_panel(WP)
real = WP.Panel._to_headset.__get__(q)
CUR = {"sink": "alsa_output.usb-Logi_Headset", "src": "alsa_input.usb-Logi_Headset"}
q.saved_defaults = None
real()
check("headset: already on the headset -> no set-default", [c for c in calls if c[:2] == ("pactl", "set-default-sink")], [])
CUR = {"sink": "robot_to_ai_boss", "src": "ai_boss_mic"}
q.saved_defaults = ("alsa_output.usb-Logi_Headset", "alsa_input.usb-Logi_Headset")
real()
check("headset: saved defaults restored", [c[2] for c in calls if c[:2] == ("pactl", "set-default-sink")], ["alsa_output.usb-Logi_Headset"])
WP.sh = H.fake_sh
print("killpg calls (fake pids only):", len(H.KILLS))
H.done()
