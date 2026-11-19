"""★ 2026-10-10 offline: silence ownership with the NEW local engine event format (synthetic run, no network)."""
import json, sys, urllib.request
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import _offline  # noqa: E402  (REPO を sys.path に・ネットよけ)
R = _offline.tmpdir("synth_run") / "synth_run"; R.mkdir()     # 作った試合の記録は一時の場所 (runs/ には書かない)
urllib.request.urlopen = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("blocked"))
ar = _offline.load("analyze_run", _offline.REPO / "analyze_run.py")
ev = []
def E(t, d, e): ev.append({"wall": 0, "elapsed": t, "dir": d, "event": e})
def resp(seq, rid, t_create, llm_s, t_audio, t_done, fallback=False, status="completed", exact=False, audio=True):
    if not exact: E(t_create, "send", {"type": "response.create", "event_id": f"boss_req_{seq}", "response": {"metadata": {"boss_seq": str(seq)}}})
    E(t_create + 0.1, "recv", {"type": "response.created", "response": {"id": rid, "status": "in_progress", "metadata": {"boss_seq": str(seq), **({"exact": "1"} if exact else {})}}})
    if llm_s is not None: E(t_create + llm_s, "recv", {"type": "response.local_progress", "response_id": rid, "stage": "llm_done", "llm_s": llm_s})
    if audio: E(t_audio, "recv", {"type": "response.output_audio.delta", "delta": "<b64>", "response_id": rid})
    if audio: E(t_done - 0.1, "recv", {"type": "response.output_audio_transcript.done", "transcript": "x", "response_id": rid, **({"local_fallback": True} if fallback else {})})
    E(t_done, "recv", {"type": "response.done", "response": {"id": rid, "status": status, "metadata": {"boss_seq": str(seq)}}})
resp(1, "r_exact", 0.0, None, 0.5, 3.0, exact=True)          # opening line: not a generation
resp(3, "r_fb", 50.0, 20.1, 71.0, 72.0, fallback=True)      # LLM deadline -> filler line
resp(4, "r_ok", 100.0, 2.1, 103.0, 104.0)                   # normal reply
resp(5, "r_to", 130.0, 20.0, 151.0, 153.0)                  # deadline, partial reply (no fallback)
resp(6, "r_fail", 160.0, None, 0, 161.0, status="failed", audio=False)
E(175.0, "send", {"type": "response.create", "event_id": "boss_req_7", "response": {"metadata": {"boss_seq": "7"}}})
E(175.2, "recv", {"type": "error", "error": {"code": "conversation_already_has_active_response", "message": "busy", "event_id": "boss_req_7"}})  # benign
(R / "boss_realtime_events.jsonl").write_text("\n".join(json.dumps(x, ensure_ascii=False) for x in ev), encoding="utf-8")
(R / "boss_stdout.log").write_text("[local] 部長の頭のモデル: qwen2.5-7b-instruct-1m\n[local] LM Studio が 20 秒以内に返事を書き終えませんでした (ここまでの文で返事)\n"
    "[local] 部長の返事が作れませんでした (締め切り、20.1 秒)。繋ぎの一言を言います\n[local] LM Studio が 20 秒以内に返事を書き終えませんでした (ここまでの文で返事)\n"
    "[local] 文字起こし失敗: boom\n", encoding="utf-8")
conv = [{"t": 3.0, "kind": "boss", "text": "こんばんは。ここの清水店長だよね。"}, {"t": 200.0, "kind": "info", "text": "(部長の返事が 30 秒届かないので、返事待ちをやめる)"}]
wins, counts, gen = ar.boss_failure_windows(R, conv)
fails = []
def check(name, got, want):
    ok = got == want; print(("PASS " if ok else "FAIL ") + f"{name}: {got!r}" + ("" if ok else f" (want {want!r})"))
    if not ok: fails.append(name)
check("kinds", [(w["kind"], w["from_s"], w["to_s"], w["detail"][:12]) for w in wins],
      [("fallback", 50.0, 71.9, "締め切り"), ("timeout", 130.0, 152.9, "20.0 秒 (締め切り"), ("failed", 160.0, 161.0, "failed"), ("watchdog", 170.0, 200.0, "")])
check("counts", counts, {"fallback": 1, "timeout": 1, "failed": 1, "watchdog": 1, "stt_error": 1})
check("gen windows (exact line excluded)", [tuple(g) for g in gen], [(50.0, 71.0), (100.0, 103.0), (130.0, 151.0), (160.0, 161.0)])
# silences: robot spoke [40,49.5] -> silence 49.5..72 (boss turn, fallback); boss spoke [72,75] -> silence 75..90 robot turn;
#           robot short "はい" after boss [96,96.6] then silence 96.6..103 -> boss generating (100..103) only 3.0/6.4 -> stays robot
boss = [(0.5, 3.0), (72.0, 75.0), (90.0, 95.5), (103.0, 110.0)]
robot = [(40.0, 49.5), (96.0, 96.6)]
tm = {"silences_over_5s": [{"at_s": 49.5, "len_s": 22.5}, {"at_s": 75.0, "len_s": 15.0}, {"at_s": 96.6, "len_s": 6.4}]}
so = ar.silence_owners(R, tm, boss, robot, conv)
check("owners", [(x["owner"], x["after"], x["boss_failure"], x["boss_generating_s"]) for x in tm["silences_over_5s"]],
      [("boss", "robot", ["fallback"], 21.0), ("robot", "boss", [], 0.0), ("robot", "boss", [], 3.0)])
print("   line:", ar.silence_owner_line(so))
check("scorer json hides extras", any(k in ar._scorer_metrics_json({"timing": tm, "silence_owner": so}) for k in ('"owner"', "silence_owner", "boss_failure")), False)
print("ALL PASS" if not fails else f"FAILED {fails}"); sys.exit(1 if fails else 0)
