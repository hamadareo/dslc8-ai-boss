"""Real Mac LM Studio (qwen2.5-7b) with the real boss prompt + tools; fake TTS. Shows sanitized text / dropped parts.
★ 要: この PC の本物の LM Studio (既定 http://127.0.0.1:1234/v1、モデル qwen2.5-7b-instruct-1m)。OpenAI は使わない。
  手元テストではない (ネットよけを付けない) ので run_all.sh の既定では動かさない: bash tests/offline/run_all.sh --live
  LM Studio に届かなければ飛ばす (77 で終わる)。モデル・URL は LIVE_LLM_MODEL / LIVE_LLM_URL で替えられる。
  結果は目で見る用 (部長の返事の掃除で、道具の名前・中国語などが読まれずに落ちているか)。"""
import asyncio, json, os, sys, types, time, urllib.request
from pathlib import Path
REPO = Path(__file__).resolve().parents[3]                    # tests/offline/live → リポジトリの根
sys.path.insert(0, str(REPO))
URL = os.environ.get("LIVE_LLM_URL", "http://127.0.0.1:1234/v1").rstrip("/")
MODEL = os.environ.get("LIVE_LLM_MODEL", "qwen2.5-7b-instruct-1m")
try:
    urllib.request.urlopen(URL + "/models", timeout=3).read(64)
except Exception as e:  # noqa: BLE001
    print(f"SKIP: LM Studio ({URL}) に届きません ({e})"); sys.exit(77)
import ai_boss, local_realtime as LR  # noqa: E402,E401
LR.LocalRealtime._tts_sync = lambda self, text: b"\x00\x00" * 2400
b = ai_boss.Boss.__new__(ai_boss.Boss)
b.style_prompt = ai_boss.STYLES["roam_test"]["prompt"] if "roam_test" in ai_boss.STYLES else ai_boss.STYLES["standard"]["prompt"]
b.scenario = None
logs = []
rt = LR.LocalRealtime(llm_url=URL, llm_model=MODEL, log=lambda s: (logs.append(s), print("   ", s)))
async def main():
    await rt.send(json.dumps({"type": "session.update", "session": {"instructions": b.instructions(), "tools": b.tools()}}))
    lines = ["新商品は入口正面に置くのがいいと思います。外からガラス越しに見えるのは入口正面だけなんです。",
             "では、丸テーブルの方へご案内します。こちらへどうぞ。",
             "ここからだと、外の通りからは見えません。",
             "丸テーブルには案内のポップを置くのはいかがでしょうか。",
             "一週間、入口正面で試して、数字を見てから判断しませんか。",
             "在庫の200台は、入口正面と奥の棚に分けて置けます。"]
    for ln in lines:
        rt.history.append({"role": "user", "content": f"店長: {ln}"})
        await rt.send(json.dumps({"type": "response.create"}))
        tr, calls = "", []
        while True:
            m = json.loads(await asyncio.wait_for(rt.q.get(), 40))
            if m["type"] == "response.output_audio_transcript.done": tr = m["transcript"] + (" [FALLBACK]" if m.get("local_fallback") else "")
            if m["type"] == "response.function_call_arguments.done":
                calls.append((m["name"], m["arguments"]))
                rt.history.append({"role": "tool", "tool_call_id": m["call_id"], "content": "ok"})
            if m["type"] == "response.done": break
        print(f"店長: {ln}\n  部長: {tr}  道具={calls}")
asyncio.run(main())
