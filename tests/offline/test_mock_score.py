#!/usr/bin/env python3
"""模擬採点 (計画 3 (4-2)): 本物の採点と同じ指示文を LM Studio に送り、mock_evaluation.json にだけ書く。OpenAI なし。"""
import http.server
import json
import sys
import threading
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _offline  # noqa: E402,F401
import analyze_run  # noqa: E402
import mock_score  # noqa: E402

ok = True
FAKE = {"scores": {k: {"score": 3, "reason": "r"} for k in analyze_run.QUESTIONS},
        "summary": "s", "issues": [], "good": [], "misspeaks": []}


class H(http.server.BaseHTTPRequestHandler):
    wrap = "plain"
    seen = []

    http_error = None

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        H.seen.append(body)
        if H.http_error:
            data = json.dumps({"error": H.http_error}).encode()
            self.send_response(400)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return
        content = json.dumps(FAKE, ensure_ascii=False)
        if H.wrap == "think":
            content = "<think>\nえっと…\n</think>\n採点します。\n" + content + "\n以上です。"
        out = {"choices": [{"message": {"content": content}}]}
        data = json.dumps(out).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *a):
        pass


srv = http.server.HTTPServer(("127.0.0.1", 0), H)
threading.Thread(target=srv.serve_forever, daemon=True).start()
url = f"http://127.0.0.1:{srv.server_address[1]}/v1"

# 試合の記録: テスターの runs/ (compute_metrics は音声が無くても動く)
cands_dirs = [d for d in (_offline.runs_dir(),) if d and d.exists()]
src = next((r for d in cands_dirs for r in sorted(d.glob("*_standard")) if (r / "conversation.jsonl").exists()), None)
if src is None:
    _offline.skip("試合の記録 (*_standard に conversation.jsonl) が無い")
run = _offline.copy_run(src, _offline.tmpdir("mock_score") / src.name)

# 1) 指示文と型は本物の採点と同じ関数から。mock_evaluation.json 以外には書かない (test_writes_only_mock_evaluation)
before = _offline.tree_state(run)
ev = mock_score.mock_evaluate(run, llm_url=url, model="fake-model")
after = _offline.tree_state(run)
changed = {k for k in set(before) | set(after) if before.get(k) != after.get(k)}
if changed != {str(run / "mock_evaluation.json")}:
    print("FAIL mock_evaluation.json 以外に書いた/書いていない:", changed); ok = False
body = H.seen[-1]
if body.get("model") != "fake-model" or "評価項目" not in body["messages"][-1]["content"]:
    print("FAIL LM Studio に本物の指示文を送っていない"); ok = False
if body.get("response_format", {}).get("type") != "json_schema":
    print("FAIL response_format が json_schema でない:", body.get("response_format")); ok = False
if ev.get("mock") is not True or ev.get("total_100") != 50.0 or ev["scores"]["Q1"]["score"] != 3:
    print("FAIL 結果の形:", {k: ev.get(k) for k in ("mock", "total_100", "model", "error")}); ok = False
saved = json.loads((run / "mock_evaluation.json").read_text(encoding="utf-8"))
if saved.get("total_100") != 50.0 or saved.get("model") != "fake-model":
    print("FAIL 保存した中身:", saved.get("total_100"), saved.get("model")); ok = False

# 2) JSON の前後に文章・<think> が付いても読める (test_parses_json_wrapped_in_text)
H.wrap = "think"
ev2 = mock_score.mock_evaluate(run, llm_url=url, model="fake-model")
if ev2.get("total_100") != 50.0:
    print("FAIL <think> 付きの返事を読めない:", ev2.get("error")); ok = False

# 3) 読めない返事は error を書いて落ちない
FAKE_BACKUP = dict(FAKE)
FAKE.clear()
FAKE["broken"] = True
H.wrap = "plain"
ev3 = mock_score.mock_evaluate(run, llm_url=url, model="fake-model")
if "error" not in ev3 or not (run / "mock_evaluation.json").exists():
    print("FAIL 型の違う返事で error にならない:", ev3); ok = False
FAKE.clear()
FAKE.update(FAKE_BACKUP)

# 4) まとめの表: 中央値 (test_summary_medians)
mock_score.mock_evaluate(run, llm_url=url, model="fake-model")
rows = mock_score.summarize([run])
if rows[0]["total_100"] != 50.0 or rows[0]["Q1"] != 3:
    print("FAIL summarize:", rows); ok = False
med = mock_score.medians([run, run])
if med["total_100"] != 50.0 or med["part1_mean"] != 3.0 or med["n"] != 2:
    print("FAIL medians:", med); ok = False

# 5) 本物の評価の指示文は切り出した関数と同じ (回帰: analyze_run.llm_evaluate が evaluation_prompt を使う)
src_text = Path(analyze_run.__file__).read_text(encoding="utf-8")
if "prompt = evaluation_prompt(" not in src_text or "schema = evaluation_schema()" not in src_text:
    print("FAIL llm_evaluate が切り出した関数を使っていない"); ok = False
# 6) 総合点の式は本物の記録と一致 (runs/ に採点済みの試合があれば、その 1 つ目)
real = next(iter(sorted(d for rd in cands_dirs for d in rd.glob("*/evaluation.json"))), Path("/nonexistent"))
if real.exists():
    rev = json.loads(real.read_text(encoding="utf-8"))
    tot = analyze_run.score_totals(rev["scores"])
    if tot["total_100"] != rev["total_100"]:
        print("FAIL score_totals が本物の total_100 と違う:", tot, rev["total_100"]); ok = False
# 7) 試合でないフォルダ (conversation.jsonl が無い) には指示文を送らず、error を書く (レビュー Important 3)
empty = _offline.tmpdir("mock_score_empty") / "20261013_000000_standard"
empty.mkdir(parents=True, exist_ok=True)
n_before = len(H.seen)
ev7 = mock_score.mock_evaluate(empty, llm_url=url, model="fake-model")
if "error" not in ev7 or len(H.seen) != n_before:
    print("FAIL 試合でないフォルダに採点を送った/error でない:", ev7.get("error"), len(H.seen) - n_before); ok = False
if mock_score.summarize([empty]) and not mock_score.summarize([empty])[0]["error"]:
    print("FAIL 試合でないフォルダが正常な行として混ざる"); ok = False
if mock_score.medians([run, empty])["n"] != 1:
    print("FAIL medians が error の行を数えた"); ok = False
# 8) HTTP エラーの本文が raw に残る (レビュー Important 4)
H.http_error = "Model not loaded: fake-model"
ev8 = mock_score.mock_evaluate(run, llm_url=url, model="fake-model")
H.http_error = None
if "error" not in ev8 or "Model not loaded" not in (ev8.get("raw") or ""):
    print("FAIL HTTP エラーの本文が raw に無い:", ev8.get("error"), ev8.get("raw")); ok = False
# 9) 送っている型は本物の採点の型と同じ (レビュー Minor 10)
body = next(b for b in H.seen if b.get("response_format"))
if body["response_format"]["json_schema"]["schema"] != analyze_run.evaluation_schema():
    print("FAIL response_format の schema が evaluation_schema と違う"); ok = False
srv.shutdown()
print("PASS mock_score" if ok else "FAIL mock_score")
sys.exit(0 if ok else 1)
