"""★ 2026-10-10 offline: improve_request.py の料金の確かめを、読み込んで差し替えるだけで確かめる (OpenAI・analyze_run.py は
動かさない。urlopen は偽の返事、subprocess.run は記録して採点の結果を書くだけ)。
  1 採点しない印 (skipped / boss_failed)・終わっていない・部長が一言も話していない試合は飛ばし、理由を出す。採点し直してある試合は入れる
  2 端末でない (操作画面の古い版・cron) + --yes なし → 見積もりだけ出して送らない (rc 2)。採点もしない
  3 端末 + N → 送らない / 端末 + y → 採点 (印の無い試合だけ) → 送る (rc 0)
  4 --yes → 確かめずに送る (操作画面のボタン)
  5 --include-skipped → 印の試合も入れる (meta.json を読めない試合は除く)
  6 見積もりの数 (トークン・料金)"""
import io
import json
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import panel_harness as H  # noqa: E402  (REPO を sys.path に・ネットよけ)

check = H.check
SC = H._offline.tmpdir("improve")               # 試合の記録・改善依頼・端末3 の設定 (偽の鍵) は一時の場所
for sub in ("runs", "improvements", "t3/configs"):
    (SC / sub).mkdir(parents=True)
(SC / "t3/configs/config.yaml").write_text("openai:\n  api_key: dummy-offline-test-key\n", encoding="utf-8")
IR = H._offline.load("improve_request_t", H.REPO / "improve_request.py")
IR.RUNS, IR.OUT, IR.T3_DIR = SC / "runs", SC / "improvements", SC / "t3"
SPOKE = '{"t": 0.2, "kind": "boss", "text": "こんばんは。ここの清水店長だよね。"}\n{"t": 3.0, "kind": "robot", "text": "はい"}\n'
ROBOT_ONLY = '{"t": 3.0, "kind": "robot", "text": "いらっしゃいませ"}\n'


def ev(total=70.0):
    return {"total_100": total, "scores": {f"Q{i}": {"score": 3, "reason": "r"} for i in range(1, 13)}, "summary": "s",
            "issues": [], "good": [], "misspeaks": [], "usage": {"input_tokens": 7000, "output_tokens": 5000}}


def mk(name, meta=None, conv=SPOKE, evaluation=None, bad_meta=False):
    d = SC / "runs" / name
    d.mkdir()
    m = {"started": "2026-10-10 00:00:00", "style": "standard", "style_def": {"label": "標準"}, "ended_wall": 1.0,
         "settings": {"duration": 300}, "terminal3": {"branch": "b", "head": "abcdef0123", "md5": {}}}
    m.update(meta or {})
    (d / "meta.json").write_text("{broken" if bad_meta else json.dumps(m, ensure_ascii=False), encoding="utf-8")
    if conv is not None:
        (d / "conversation.jsonl").write_text(conv, encoding="utf-8")
    if evaluation is not None:
        (d / "evaluation.json").write_text(json.dumps(evaluation, ensure_ascii=False), encoding="utf-8")
    return name


R_OK = mk("20991010_000001_standard", evaluation=ev(71))                                    # 採点済み
R_NEW = mk("20991010_000002_stubborn")                                                       # まだ採点していない (話した)
R_BF = mk("20991010_000003_impatient", {"analysis": {"skipped": True, "boss_failed": True,
                                                      "why": "部長の頭 (LLM) の失敗: 繋ぎの一言が 3 回続きました"}})
R_MUTE = mk("20991010_000004_logical", {"analysis": {"skipped": True, "boss_failed": False,
                                                      "why": "部長が一言も話さないまま終わった試合なので、採点しません"}}, conv=ROBOT_ONLY)
R_OPEN = mk("20991010_000005_standard", {"ended_wall": None})                               # 終わっていない
R_OLD = mk("20991010_000006_standard", conv=ROBOT_ONLY)                                      # 印の無い古い試合・部長が話していない
R_RESC = mk("20991010_000007_friendly", {"analysis": {"skipped": True, "why": "止めた"}}, evaluation=ev(55))   # 採点し直した
R_BAD = mk("20991010_000008_standard", bad_meta=True)
ALL = [R_OK, R_NEW, R_BF, R_MUTE, R_OPEN, R_OLD, R_RESC, R_BAD]

CALLS = {"run": [], "urlopen": []}


def fake_run(args, **kw):
    """analyze_run.py の代わり: 採点できたことにする (OpenAI は使わない)。compare_runs.py は何もしない。"""
    args = [str(a) for a in args]
    CALLS["run"].append((args, kw.get("stdin")))
    if args[1].endswith("analyze_run.py"):
        (Path(args[2]) / "evaluation.json").write_text(json.dumps(ev(60)), encoding="utf-8")
    return None


PLAN = {"overview": "o", "priorities": [{"title": "t", "problem": "p", "evidence": "e", "questions": ["Q1"], "area": IR.AREAS[0],
                                          "change": "c", "verify": "v", "risk": "r", "confidence": "中"}],
        "tester_issues": [], "keep": ["k"], "next_tests": ["n"]}


def fake_urlopen(req, timeout=None):
    """OpenAI の代わり (ネットには出ない)。頼みの中身を記録し、決まった返事を返す。"""
    CALLS["urlopen"].append({"url": req.full_url, "auth": req.headers.get("Authorization"), "body": json.loads(req.data)})
    return io.BytesIO(json.dumps({"output": [{"type": "message", "content": [{"type": "output_text", "text": json.dumps(PLAN)}]}],
                                  "usage": {"input_tokens": 12345, "output_tokens": 4321}}).encode())


IR.subprocess.run = fake_run
IR.urllib.request.urlopen = fake_urlopen


class Std(io.StringIO):
    def __init__(self, text="", tty=False):
        super().__init__(text)
        self.tty = tty

    def isatty(self):
        return self.tty


def run(argv, stdin_text="", tty=False):
    """main(argv) を、標準入力・出力を差し替えて動かす。(rc, 出力)"""
    CALLS["run"].clear()
    CALLS["urlopen"].clear()
    old_in, old_out = sys.stdin, sys.stdout
    sys.stdin, sys.stdout = Std(stdin_text, tty), Std("", tty)
    try:
        rc = IR.main(argv)
        out = sys.stdout.getvalue()
    finally:
        sys.stdin, sys.stdout = old_in, old_out
    return rc, out


def reset_eval():
    f = SC / "runs" / R_NEW / "evaluation.json"
    f.unlink(missing_ok=True)
    shutil.rmtree(SC / "improvements")
    (SC / "improvements").mkdir()


print("== 1 飛ばす試合と理由 (skip_reason / select_runs)")
keep, skipped = IR.select_runs(ALL)
check("1 keep", keep, [R_OK, R_NEW, R_RESC])
why = dict(skipped)
check("1 skipped set", sorted(why), sorted([R_BF, R_MUTE, R_OPEN, R_OLD, R_BAD]))
check("1 boss_failed reason", why[R_BF].startswith("部長の失敗: 部長の頭 (LLM) の失敗"), True)
check("1 marked never-spoke reason", why[R_MUTE].startswith("採点しない印: 部長が一言も話さない"), True)
check("1 not ended", why[R_OPEN].startswith("まだ終わっていない"), True)
check("1 old unmarked never-spoke", why[R_OLD].startswith("部長が一言も話していない"), True)
check("1 bad meta", why[R_BAD], IR.META_BAD)

print("== 2 端末でない + --yes なし → 見積もりだけ (送らない・採点しない)")
reset_eval()
rc, out = run(["--runs", *ALL])
print("   " + "\n   ".join(out.strip().splitlines()))
check("2 rc 2 (not sent)", rc, 2)
check("2 no OpenAI call, no scoring subprocess", (len(CALLS["urlopen"]), len(CALLS["run"])), (0, 0))
check("2 printed each skipped run", all(f"飛ばします: {r}" in out for r in (R_BF, R_MUTE, R_OPEN, R_OLD, R_BAD)), True)
check("2 printed the estimate (score 1 run + request tokens + total $)", ("先に採点 (analyze_run.py・gpt-5.5): 1 試合" in out,
      "改善依頼書 1 回 (gpt-5.5): 送る 約" in out, "合計 約 $" in out), (True, True, True))
check("2 says how to send", "--yes" in out.strip().splitlines()[-1], True)
check("2 nothing written", list((SC / "improvements").iterdir()), [])

print("== 3 端末: N なら送らない / y なら採点 (印の無い試合だけ) → 送る")
reset_eval()
rc, out = run(["--runs", *ALL], "n\n", tty=True)
check("3 N → rc 2, no call", (rc, len(CALLS["urlopen"]), len(CALLS["run"])), (2, 0, 0))
check("3 the y/N question was asked", "OpenAI に送りますか?" in out, True)
rc, out = run(["--runs", *ALL], "y\n", tty=True)
check("3 y → rc 0", rc, 0)
scored = [a[2] for a, _ in CALLS["run"] if a[1].endswith("analyze_run.py")]
check("3 scored only the unmarked unscored run", [Path(s).name for s in scored], [R_NEW])
check("3 analyze_run gets no terminal stdin", all(stdin == IR.subprocess.DEVNULL for _, stdin in CALLS["run"]), True)
check("3 one OpenAI request with the fake key", (len(CALLS["urlopen"]), CALLS["urlopen"][0]["auth"]),
      (1, "Bearer dummy-offline-test-key"))
body = CALLS["urlopen"][0]["body"]["input"]
check("3 request contains the kept runs", all(r in body for r in (R_OK, R_NEW, R_RESC)), True)
check("3 request does not contain skipped runs", any(r in body for r in (R_BF, R_MUTE, R_OPEN, R_OLD, R_BAD)), False)
check("3 usage printed", "OpenAI の使用量 (改善依頼書): 送る 12,345 / 返事 4,321 トークン" in out, True)
h = json.loads((SC / "improvements" / "handoffs.json").read_text(encoding="utf-8"))
check("3 handoffs = sent runs only", sorted(h["runs"]), sorted([R_OK, R_NEW, R_RESC]))

print("== 4 --yes (操作画面のボタン): 確かめずに送る (端末でなくても)")
reset_eval()
rc, out = run(["--runs", R_OK, R_NEW, "--yes"])
check("4 rc 0, scored 1, one request", (rc, len([1 for a, _ in CALLS["run"] if a[1].endswith("analyze_run.py")]),
                                        len(CALLS["urlopen"])), (0, 1, 1))
check("4 estimate still printed before sending", out.find("合計 約 $") < out.find("まとめています"), True)
rc, out = run(["--yes"])            # 新しい試合だけ (handoffs にある物は除く): 残りは採点し直した 1 試合と印の試合
body = CALLS["urlopen"][0]["body"]["input"] if CALLS["urlopen"] else ""
check("4 new-only mode: sends the re-scored run only, no scoring", (rc, R_RESC in body, R_OK in body, len(CALLS["run"]) - 1),
      (0, True, False, 0))
rc, out = run(["--yes"])
check("4 then nothing new (only marked runs left) → rc 1, no call", (rc, len(CALLS["urlopen"]), len(CALLS["run"])), (1, 0, 0))
check("4 says why", "改善に回す試合がありません" in out.strip().splitlines()[-1], True)

print("== 5 --include-skipped: 印の試合も入れる (meta.json を読めない試合は除く)")
reset_eval()
rc, out = run(["--runs", *ALL, "--include-skipped"])
check("5 rc 2 without --yes (not a terminal)", rc, 2)
check("5 only the broken meta is skipped", [l for l in out.splitlines() if "飛ばします" in l], [f"[改善] 飛ばします: {R_BAD} ({IR.META_BAD})"])
check("5 scoring estimate covers the marked unscored runs too", "先に採点 (analyze_run.py・gpt-5.5): 5 試合" in out, True)
rc, out = run(["--runs", *ALL, "--include-skipped", "--yes"])
scored = sorted(Path(a[2]).name for a, _ in CALLS["run"] if a[1].endswith("analyze_run.py"))
check("5 with --yes: the marked runs are scored (explicit opt-in)", scored, sorted([R_NEW, R_BF, R_MUTE, R_OPEN, R_OLD]))

print("== 6 見積もりの数")
check("6 est_tokens: Japanese ~1/char", IR.est_tokens("あ" * 100), 101)
check("6 est_tokens: ASCII ~1/3.5 chars", IR.est_tokens("a" * 350), 101)
pr = IR.prices()
check("6 prices from api_cost.py (scorer)", pr, {"in": 5.0, "out": 30.0})
items = IR.gather([R_OK])
e = IR.estimate(items, "まとめ" * 100, 2, "gpt-5.5")
check("6 score tokens from evaluation.json usage (max of recent)", (e["score_in"], e["score_out"]), (7000, 5000))
check("6 score usd = n × tokens × price", round(e["score_usd"], 4), round(2 * (7000 * 5 + 5000 * 30) / 1e6, 4))
check("6 request grows with runs to score", IR.estimate(items, "", 5, "gpt-5.5")["req_in"] > IR.estimate(items, "", 0, "gpt-5.5")["req_in"], True)
big = IR.estimate(items, "x" * 10 ** 6, 10 ** 4, "gpt-5.5")
check("6 request capped like the prompt (items 60000 + summary 15000 chars)", big["req_in"] < 80000, True)
check("6 total = score + request", round(e["total_usd"], 6), round(e["score_usd"] + e["req_usd"], 6))
check("6 build_prompt still has the same sections", all(s in IR.build_prompt(items, "S") for s in (
    "## 試合ごとの結果 (1 試合)", "## 全試合のまとめ", "## 作るもの")), True)
H.done()
