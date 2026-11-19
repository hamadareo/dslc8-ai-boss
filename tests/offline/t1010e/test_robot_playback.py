"""★ 2026-10-10 端末3 が作ったが鳴らさなかった店長の返事を、採点・言い間違えの比べ・字幕に渡さない (analyze_run.robot_playback)。
  端末3 は返事の文ができた時に「店長> …」と出して turns.jsonl に書くが、その後で流さないことがある。以前は採点がその文を
  「言った」と読み、runs/20261010_123129_impatient では 1 回しか鳴っていない飲みのお誘いを「2 回言った」とした。
  ① 画面の出力の形ごと (本物の記録から切り出した形): 自分から打つ一手を捨てた・作った後に部長が話した (再生係が手に取って待って
     いた 1 文)・割り込みで再生待ちを捨てた・印の無い短い音・続けて 2 つの返事・遅れて届いた古い返事の文・試合の終わり・
     鳴らし始めてすぐ止めた・止めた話の読み直し・くっついた行・括弧書きの行・再生の印が読めない時 (全部渡す)・時刻合わせ
  ② runs/ の 2 試合 (20261010_123129_impatient・20261010_115344_roam_test) の写しで: 鳴らさなかった文が会話・数値・言い間違えの
     比べから消え、鳴った文は残る。前の版 (baselines/analyze_run_before_1010c.py) の会話との違いは、その文の行だけ
     (括弧書きの行を数えない写しを前の版に渡す)。部長の耳 (conversation.jsonl) もその文を聞いていない。runs/ には書かない
  使い方: python tests/offline/t1010e/test_robot_playback.py"""
import json
import re
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import _offline  # noqa: E402  (REPO を sys.path に・ネットよけ)

A = _offline.load("analyze_run", _offline.REPO / "analyze_run.py")
A._reading = lambda text, url: re.sub(r"[\s、。！？!?「」…・ー,.]", "", text)   # VOICEVOX は使わない (読み = 文そのもの)
A.llm_evaluate = None                                                          # 採点 (OpenAI) は呼ばない
fails = []


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + (f"  -> {detail}" if (detail != "" and not ok) else ""))
    if not ok:
        fails.append(name)


class verdicts(dict):
    """{返事の文: (鳴ったか, 理由)} (ふつうの返事・固定応答だけ)。v["文の頭"] で、その頭で始まる 1 つの返事の結果。"""
    def __init__(self, log):
        super().__init__((r["text"], r["verdict"]) for r in A.t3_playback(log) if r["kind"] in A.T3_LOGGED)

    def __getitem__(self, head):
        hit = [k for k in self if k.startswith(head)]
        return dict.__getitem__(self, hit[0]) if len(hit) == 1 else ("no single line starting with", head, len(hit))

    def by_head(self, *heads):
        return [self[h] for h in heads]


# ───────────── ① 画面の出力の形ごと ─────────────
# (a) 自分から打つ一手の返事を、頼んだ後に部長が話し始めたので捨てた (impatient 3:13)。捨てた直後の相槌は返事ではない
LOG_A = """[+190.992s][AUDIO] playback_done elapsed=8.147s
      [自分から次の一手: 話が一段落 (部長が歩み寄った後)、遊び心のお誘い・お願い (drink)]
[+197.871s][RT] text_done
      [自分から打つ一手の返事: 文=40字 移動=なし 身振り=0 無視=False 中断=False 状態=completed]
店長> 部長! 今度ぜひ一緒に飲みに行きませんか。私は乾杯がオイルになるかもしれません。
[+197.874s][TTS] start chunks=2
[voice] 読み上げTTS> 部長!今度ぜひ一緒に飲みに行きませんか。 | 私は乾杯がオイルになるかもしれません。
[+198.731s][VOICE] speech_started
[+199.769s][TTS] 1/2文目 完了 elapsed=1.895s      [自分から打つ一手を頼んだ後に部長が話し始めたので、その返事は流さない]

      [流さない一手の返事の移動・身振りもしない][+199.769s][AUDIO] wav_queue_put
[+199.769s][TTS] 2/2文目 完了 elapsed=1.895s
[+199.769s][AUDIO] wav_queue_put

      [相槌: _aizuchi_c92b4cda8b.wav]
[+200.959s][AUDIO] playback_start
[+201.483s][AUDIO] playback_done elapsed=0.523s
[+213.149s][RT] text_done
店長> 外からの見え方は入口正面を基点にすると安心です。来訪時は、丸テーブルに案内のポップを置けば説明しやすいです。
[+213.179s][TTS] start chunks=2
[+214.250s][TTS] 1/2文目 完了 elapsed=1.071s[+214.250s][AUDIO] playback_start

[+214.250s][AUDIO] wav_queue_put
[+214.250s][TTS] 2/2文目 完了 elapsed=1.071s
[+214.250s][AUDIO] wav_queue_put
[+217.778s][AUDIO] playback_done elapsed=3.529s
[+217.779s][AUDIO] playback_start
[+221.681s][AUDIO] playback_done elapsed=3.902s
"""
v = verdicts(LOG_A)
check("(a) initiative reply dropped before playing -> not played", v["部長! 今度ぜひ一緒"] == (False, "initiative"), v)
check("(a) the aizuchi after it is not the reply; next reply played", v["外からの見え方は入"] == (True, ""), v)

# (b) 部長が話している間に 3 文とも列に入り、再生係が 1 文目を手に取って待っていた → 話を止める (残り 2 文を捨てる) →
#     作った後に部長が新しく話したので 1 文目も流さない (impatient 1:26)。前の印の無い短い音 (考え中の「なるほど」) は数えない
LOG_B = """[+72.328s][VOICE] transcript_done
{filler}[+75.063s][AUDIO] playback_start
[+75.962s][AUDIO] playback_done elapsed=0.898s
[+91.311s][RT] text_done
店長> ここは入口越しに外から正面がよく見えます。丸テーブル側は死角になり、新商品が遠目に映りません。見え方、今の位置で分かりますよね。
[+91.316s][TTS] start chunks=3
[+91.656s][VOICE] speech_started
[+92.698s][TTS] 1/3文目 完了 elapsed=1.382s
[+92.698s][AUDIO] wav_queue_put
[+92.699s][TTS] 2/3文目 完了 elapsed=1.383s
[+92.699s][AUDIO] wav_queue_put
[+92.699s][TTS] 3/3文目 完了 elapsed=1.383s
[+92.699s][AUDIO] wav_queue_put
[+95.265s][VOICE] speech_stopped
      [部長が話し始めたので話を止める (発言を聞き取った)]

部長(音声認識)> そうか、入り口正面かね。なるほどな。
[+95.644s][VOICE] transcript_done
      [部長が新しく話したので、前の返事の残りは流さない]
[+96.711s][RT] text_done
店長> ありがとうございます。では入口正面を基点に、丸テーブル側は案内用のポップなど小さな役割で使う形に整えます。
[+96.718s][TTS] start chunks=2
[+97.768s][TTS] 1/2文目 完了 elapsed=1.049s
[+97.768s][AUDIO] playback_start[+97.768s][AUDIO] wav_queue_put

[+97.949s][TTS] 2/2文目 完了 elapsed=1.230s
[+97.949s][AUDIO] wav_queue_put
[+100.799s][AUDIO] playback_done elapsed=3.031s
[+100.799s][AUDIO] playback_start
[+106.459s][AUDIO] playback_done elapsed=5.660s
"""
for tag, filler in (("think filler", "      [返事が 3.2 秒出ないので「なるほど」を一言 (考え中)]\n"), ("unmarked short sound", "")):
    v = verdicts(LOG_B.format(filler=filler))
    check(f"(b) held 1st sentence dropped after barge-in + stale -> not played ({tag} before it)",
          v["ここは入口越しに外"] == (False, "stale"), v)
    check(f"(b) next reply played ({tag})", v["ありがとうございま"] == (True, ""), v)

# (c) 1 文目を鳴らしている最中に部長が話し始めた: 残りは捨てたが 1 文目は鳴った → 鳴った (途中まで)
LOG_C = """店長> 入口正面が外から最初に目に入ります。ここに新商品は残したいです。
[+10.000s][TTS] start chunks=2
[+11.000s][TTS] 1/2文目 完了 elapsed=1.000s
[+11.000s][AUDIO] wav_queue_put
[+11.001s][AUDIO] playback_start
[+11.500s][TTS] 2/2文目 完了 elapsed=1.500s
[+11.500s][AUDIO] wav_queue_put
      [部長が話し始めたので話を止める (0.6秒以上の発話)]
[+12.800s][AUDIO] playback_done elapsed=1.799s
"""
check("(c) barge-in while playing the 1st sentence -> played (partly)", verdicts(LOG_C)["入口正面が外から最"] == (True, ""))

# (d) 割り込みの後に、手に取って待っていた 1 文目が鳴った (runs/20261010_003651_standard 4:43: 当時の端末3 の不具合)。
#     次の返事は合成の途中で割り込まれ、1 文目も鳴らず、試合が終わった
LOG_D = """店長> 店頭で見せる価値を最大化するには、入口正面に主役を置くのが最適です。そこでまず一週間試します。
[+288.032s][TTS] start chunks=3
[+288.870s][VOICE] speech_started
[+289.237s][TTS] 1/3文目 完了 elapsed=1.205s
[+289.237s][AUDIO] wav_queue_put
[+289.237s][TTS] 2/3文目 完了 elapsed=1.205s
[+289.237s][AUDIO] wav_queue_put
[+289.237s][TTS] 3/3文目 完了 elapsed=1.205s
[+289.237s][AUDIO] wav_queue_put
      [部長が話し始めたので話を止める (0.6秒以上の発話)]
[+294.185s][VOICE] speech_stopped
[+295.736s][AUDIO] playback_start
[+295.928s][RT] text_done
店長> 店は、実物を見て触って、サイズ感や質感、操作の印象までその場で確かめられるのが強みです。
[+295.931s][TTS] start chunks=3
[+296.633s][TTS] 1/3文目 完了 elapsed=0.702s
[+296.633s][AUDIO] wav_queue_put
      [部長が話し始めたので話を止める (発言を聞き取った)]
[+296.970s][AUDIO] playback_done elapsed=1.234s
[+297.167s][TTS] 割り込みのため残りの読み上げを破棄 (1/3文を再生キューへ)
[+305.536s][CLOCK] 対話終了。合計 5分05秒
"""
v = verdicts(LOG_D)
check("(d) held sentence played after the barge-in -> played", v["店頭で見せる価値を"] == (True, ""), v)
check("(d) reply flushed by the barge-in before playing -> not played (cut)", v["店は、実物を見て触"] == (False, "cut"), v)

# (e) 続けて 2 つの返事ができ、2 つ目の「店長> 」が 1 つ目の音より先に出た (impatient 1:52-1:53): 両方とも鳴った
LOG_E = """[+117.500s][RT] text_done
店長> 目立たせたい点は同じです。入口で目を止めて、奥へ案内する導線にしたいです。
[+117.541s][TTS] start chunks=2
[+118.479s][RT] text_done
店長> では、丸テーブルの方へご案内します。
[+118.524s][TTS] start chunks=1
[+118.750s][TTS] 1/2文目 完了 elapsed=1.209s[+118.750s][AUDIO] playback_start

[+118.750s][AUDIO] wav_queue_put
[+118.750s][TTS] 2/2文目 完了 elapsed=1.209s
[+118.750s][AUDIO] wav_queue_put
[+119.581s][TTS] 1/1文目 完了 elapsed=1.057s
[+119.581s][AUDIO] wav_queue_put
[+121.268s][AUDIO] playback_done elapsed=2.518s
[+121.268s][AUDIO] playback_start
[+125.036s][AUDIO] playback_done elapsed=3.768s
[+125.036s][AUDIO] playback_start
[+128.064s][AUDIO] playback_done elapsed=3.028s
"""
recs = {r["text"][:6]: r for r in A.t3_playback(LOG_E) if r["kind"] == "reply"}
check("(e) two replies back to back: both played, 2 + 1 sentences",
      [(r["verdict"], r["played"]) for r in recs.values()] == [((True, ""), 2), ((True, ""), 1)],
      {k: (r["verdict"], r["played"]) for k, r in recs.items()})

# (f) 合成が遅く (10/07)、古い返事の文が 80 秒後に列に入った: elapsed から古い返事の物と分かり、新しい返事と取り違えない
LOG_F = """店長> 古い返事の一つ目です。古い返事の二つ目です。
[+93.882s][TTS] start chunks=2
[+120.000s][RT] text_done
店長> 新しい返事は一文だけです。
[+150.000s][TTS] start chunks=1
[+151.000s][TTS] 1/1文目 完了 elapsed=1.000s
[+151.000s][AUDIO] wav_queue_put
[+151.001s][AUDIO] playback_start
[+153.000s][AUDIO] playback_done elapsed=2.000s
[+176.539s][TTS] 1/2文目 完了 elapsed=82.657s      [部長が新しく話したので、前の返事の残りは流さない]

[+176.539s][AUDIO] wav_queue_put
[+176.539s][TTS] 2/2文目 完了 elapsed=82.657s
[+176.539s][AUDIO] wav_queue_put
"""
v = verdicts(LOG_F)
check("(f) late sentence of an old reply attributed by elapsed: old not played, new played",
      len(v) == 2 and v.by_head("古い返事の", "新しい返事は") == [(False, "stale"), (True, "")], v)

# (g) 試合の終わり: 列に入ったが鳴らずに終わった / 合成が終わらず列にも入らなかった (後の返事は鳴った)
LOG_G = """店長> 合成が終わらない返事です。
[+282.129s][TTS] start chunks=2
[+299.977s][RT] text_done
店長> 最後に鳴った返事です。
[+299.979s][TTS] start chunks=1
[+300.820s][TTS] 1/1文目 完了 elapsed=0.841s
[+300.820s][AUDIO] playback_start
[+300.820s][AUDIO] wav_queue_put
[+303.595s][AUDIO] playback_done elapsed=2.774s
店長> 鳴る前に終わった返事です。
[+304.160s][TTS] start chunks=1
[+305.526s][CLOCK] 対話終了。合計 5分05秒
[+306.726s][TTS] 1/1文目 完了 elapsed=2.566s
[+306.726s][AUDIO] wav_queue_put
"""
v = verdicts(LOG_G)
check("(g) end of match: never queued / queued but never played -> not played; the played one stays",
      len(v) == 3 and v.by_head("合成が終わらない", "最後に鳴った", "鳴る前に終わった") == [(False, "end"), (True, ""), (False, "end")], v)

# (h) 鳴らし始めて 0.1 秒で止めた (runs/20261010_003651_standard 4:00) → 鳴らなかった扱い。1 秒なら鳴った
LOG_H = """店長> レジ横は混みやすく、通路や会計の動線を乱しやすいので主役にはしません。
[+245.431s][TTS] start chunks=2
[+245.670s][TTS] 1/2文目 完了 elapsed=0.239s[+245.670s][AUDIO] playback_start

[+245.670s][AUDIO] wav_queue_put
      [部長が話し始めたので話を止める (発言を聞き取った)]
[+245.768s][AUDIO] playback_done elapsed={el}s
[+247.698s][TTS] 割り込みのため残りの読み上げを破棄 (1/2文を再生キューへ)
"""
check("(h) stopped 0.1 s after it started -> not played (short)", verdicts(LOG_H.format(el="0.098"))["レジ横は混みやすく"] == (False, "short"))
check("(h) stopped 1.0 s after it started -> played", verdicts(LOG_H.format(el="1.000"))["レジ横は混みやすく"] == (True, ""))

# (i) 相槌を鳴らしている間に返事が列に入り、部長の声 (雑音) で捨てた → 雑音だったので止めた話を読み直して鳴った → 鳴った
LOG_I = """店長> 足が止まりやすくなると思います。
[+170.429s][TTS] start chunks=1
      [相槌: _aizuchi_a3eac9936b.wav]
[+170.500s][AUDIO] playback_start
[+171.000s][TTS] 1/1文目 完了 elapsed=0.571s
[+171.000s][AUDIO] wav_queue_put
      [部長が話し始めたので話を止める (0.6秒以上の発話)]
[+171.200s][AUDIO] playback_done elapsed=0.700s
      [無視: 自分への呼びかけではないと判断]
{replay}"""
REPLAY = """      [雑音で止まった話の続きを読み上げる] 足が止まりやすくなると思います。
[+174.831s][TTS] start chunks=1
[+176.185s][TTS] 1/1文目 完了 elapsed=1.354s
[+176.185s][AUDIO] wav_queue_put
[+176.200s][AUDIO] playback_start
[+178.000s][AUDIO] playback_done elapsed=1.800s
"""
check("(i) cut before playing, then re-read after noise and played -> played", verdicts(LOG_I.format(replay=REPLAY))["足が止まりやすくな"] == (True, ""))
check("(i) cut before playing and never re-read -> not played (cut)", verdicts(LOG_I.format(replay=""))["足が止まりやすくな"] == (False, "cut"))

# (j) 行の種類・くっついた行 (「店長> (固定応答) …[+10.707s][AUDIO] playback_start」)
check("(j) line kinds", [A.t3_line_kind(s)[0] for s in (
    "はい、ご一緒します。", "(固定応答) はい。", "(決まった言葉) 部長、こちらまで移動をお願いします。",
    "(予告だけのため読み上げず、答えの中身を求め直す 1/2) 分かりました。", "(相づちだけのため読み上げず、答えの中身を求め直す 1/2) はい。",
    "(割り込みのため中断) 少し整理して", "(冒頭の名乗りの重複のため抑制) はい、清水です。", "(音声認識が断片的なため抑制: 「今。」) 機能します。",
    "(無関係と判断した返事は読まない) x", "(言い直しが無視されたため、元の返答を読み上げ) 予告",
    "(音声認識が断片的なため抑制: 「(笑)」) はい。", "(笑) 知らない括弧書きはふつうの返事")]
    == ["reply", "fixed", "phrase", "unspoken", "unspoken", "unspoken", "unspoken", "unspoken", "unspoken", "announce",
        "unspoken", "reply"])
LOG_J = """[+10.600s][AUDIO] wav_queue_put
店長> (固定応答) はい、清水です。よろしくお願いします[+10.707s][AUDIO] playback_start
[+14.600s][AUDIO] playback_done elapsed=3.893s
店長> (予告だけのため読み上げず、答えの中身を求め直す 1/2) 分かりました。週末の結果をまとめてご報告します。
[+20.000s][RT] text_done
店長> では、入口正面から確認しましょう。
[+20.010s][TTS] start chunks=1
[+21.000s][TTS] 1/1文目 完了 elapsed=0.990s
[+21.000s][AUDIO] wav_queue_put
[+21.001s][AUDIO] playback_start
[+23.000s][AUDIO] playback_done elapsed=1.999s
"""
recs = A.t3_playback(LOG_J)
check("(j) glued fixed line parsed (text cut at the glued print), announcement-only line is unspoken, reply played",
      [(r["kind"], r["text"], r["verdict"][0]) for r in recs] ==
      [("fixed", "はい、清水です。よろしくお願いします", True), ("unspoken", "分かりました。週末の結果をまとめてご報告します。", False),
       ("reply", "では、入口正面から確認しましょう。", True)], [(r["kind"], r["text"], r["verdict"]) for r in recs])

# (k) 試合のフォルダ: turns.jsonl との対応 (改行のある文は画面に 1 行目だけ)・括弧書きの行を数えない時刻合わせ・
#     再生の印が 1 つも無い時は全部「分からない」(採点に今までどおり渡す)
def fake_run(tag, log, rows):
    d = _offline.tmpdir(tag)
    (d / "terminal3_experiment" / "x").mkdir(parents=True)
    (d / "terminal3_experiment" / "x" / "turns.jsonl").write_text(
        "".join(json.dumps({"timestamp": ts, "role": role, "text": text}, ensure_ascii=False) + "\n" for ts, role, text in rows),
        encoding="utf-8")
    (d / "terminal3_screen.log").write_text(log, encoding="utf-8")
    return d


T0 = datetime.fromisoformat("2026-10-10T12:00:00.000+09:00").timestamp()
ROWS = [("2026-10-10T12:00:03.000+09:00", "assistant", "はい、清水です。よろしくお願いします"),
        ("2026-10-10T12:00:20.000+09:00", "user", "どう思う?"),
        ("2026-10-10T12:00:21.000+09:00", "assistant", "では、入口正面から確認しましょう。\nこちらへどうぞ。"),
        ("2026-10-10T12:00:40.000+09:00", "assistant", "流さなかった返事です。")]
LOG_K = LOG_J.replace("店長> では、入口正面から確認しましょう。", "店長> では、入口正面から確認しましょう。\nこちらへどうぞ。") + \
    """[+24.000s][身振り開始] point_forward
[+39.000s][RT] text_done
店長> 流さなかった返事です。
[+39.010s][TTS] start chunks=1
[+39.500s][VOICE] speech_started
[+40.000s][TTS] 1/1文目 完了 elapsed=0.990s
[+40.000s][AUDIO] wav_queue_put
      [部長が話し始めたので話を止める (0.6秒以上の発話)]
[+41.000s][身振り開始] hand_on_chest
[+44.000s][AUDIO] playback_start
[+44.500s][AUDIO] playback_done elapsed=0.500s
"""
d = fake_run("pb_k", LOG_K.replace("[+44.000s][AUDIO] playback_start\n[+44.500s][AUDIO] playback_done elapsed=0.500s\n",
                                   "      [部長が新しく話したので、前の返事の残りは流さない]\n"), ROWS)
pb = A.robot_playback(d)
check("(k) robot_playback per turns.jsonl row (multi-line text paired by its 1st line)",
      [None if p is None else p["played"] for p in pb] == [True, None, True, False], pb)
check("(k) spoken_robot_lines drops only the unplayed reply", [t for _, r, t in A.spoken_robot_lines(d)[0] if r == "assistant"]
      == ["はい、清水です。よろしくお願いします", "では、入口正面から確認しましょう。\nこちらへどうぞ。"])
# 時刻合わせ: 「店長> 」は固定応答 (+10.6 → 0:03)・括弧書き (数えない)・返事 (+20.0 → 0:21)・流さなかった返事 (+39.0 → 0:40)。
#   +24.0 の身振りは 0:21 の返事の 4 秒後 = 25.0 秒、+41.0 の身振りは 0:40 の返事の 2 秒後 = 42.0 秒。前の版は括弧書きの行も
#   数えて 1 つずつ後の発言に合わせ、44.0 秒・61.0 秒にしていた (流さなかった返事も時刻合わせには使う: 画面に「店長> 」がある)
g = [(round(t, 1), s) for t, s in A.robot_gestures(d, T0)]
check("(k) gestures anchored on logged lines only (announcement-only line not counted)",
      g == [(25.0, A.GESTURE_JA["point_forward"]), (42.0, A.GESTURE_JA["hand_on_chest"])], g)
if _offline.baseline("analyze_run_before_1010c.py"):
    g0 = [round(t, 1) for t, _ in _offline.load("orig_ar_k", _offline.baseline("analyze_run_before_1010c.py")).robot_gestures(d, T0)]
    check("(k) (the previous version shifted them to the next reply: 44.0 / 61.0)", g0 == [44.0, 61.0], g0)
d2 = fake_run("pb_k2", re.sub(r".*(playback_start|playback_done).*\n", "", LOG_K), ROWS)
check("(k) no playback marks readable -> every robot line kept (played=None)",
      [None if p is None else p["played"] for p in A.robot_playback(d2)] == [None, None, None, None])
check("(k) no terminal3_screen.log -> every robot line kept", (lambda dd: ((dd / "terminal3_screen.log").unlink(), [
    None if p is None else p["played"] for p in A.robot_playback(dd)])[1])(fake_run("pb_k3", "", ROWS)) == [None, None, None, None])

# ───────────── ② runs/ の 2 試合 (写しで) ─────────────
RUNS = _offline.runs_dir()
WANT = {"20261010_123129_impatient": {"1:26": "ここは入口越しに外から正面がよく見えます。",
                                      "3:13": "部長! 今度ぜひ一緒に飲みに行きませんか。",
                                      "4:32": "矢印を添えて、入口正面へ視線が向くようにします。"},
        "20261010_115344_roam_test": {"2:31": "こちらへどうぞ。入口から丸テーブルへ向かう途中の視線の流れを見ます。",
                                      "4:45": "はい、またの機会にお願いします。"}}
KEEP = {"20261010_123129_impatient": ["[3:40] 店長: 部長! 今度ぜひ一緒に飲みに行きませんか。",
                                      "[3:28] 店長: 外からの見え方は入口正面を基点にすると安心です。",
                                      "[1:31] 店長: ありがとうございます。では入口正面を基点に"],
        "20261010_115344_roam_test": ["[3:54] 店長: 部長! 今度ぜひ一緒に飲みに行きませんか。",
                                      "[4:51] 店長: ありがとうございます。お気をつけてお帰りください。"]}
ANNOUNCE_ONLY = ["分かりました。入口正面での陳列は私が整え、週末の結果をまとめてご報告します。",
                 "週末は入口正面で試してデータをまとめて報告します。"]      # roam_test の「(予告だけのため読み上げず…)」の文
avail = [RUNS / n for n in WANT if RUNS is not None and (RUNS / n / "terminal3_screen.log").exists()]
if not avail:
    print("SKIP ② runs/ に 20261010_123129_impatient・20261010_115344_roam_test がありません")
else:
    before = _offline.tree_state(*avail)
    scratch = _offline.tmpdir("playback_runs")
    base_path = _offline.baseline("analyze_run_before_1010c.py")
    orig = _offline.load("orig_ar_pb", base_path) if base_path else None
    if orig is not None:
        orig._reading = A._reading
    for src in avail:
        name = src.name
        d = _offline.copy_run(src, scratch / name)
        meta, conv = A._load_run(d)
        t0 = A.t0_wall_of(d)
        up = A.unplayed_robot_lines(d, t0)
        got = {x["at"]: x["text"] for x in up}
        check(f"{name}: unplayed robot lines = {sorted(WANT[name])}",
              sorted(got) == sorted(WANT[name]) and all(got[k].startswith(v) for k, v in WANT[name].items()),
              [(x["at"], x["text"][:24], x["why"]) for x in up])
        mc = A.merged_conversation(d, conv, t0)
        lines = mc.split("\n")
        check(f"{name}: unplayed lines are not in the conversation given to the scorer",
              not any(f"[{at}] 店長: {txt}" in l for at, txt in WANT[name].items() for l in lines),
              [l for l in lines if any(f"[{at}] 店長:" in l for at in WANT[name])])
        check(f"{name}: played lines stay", all(any(l.startswith(k) for l in lines) for k in KEEP[name]),
              [k for k in KEEP[name] if not any(l.startswith(k) for l in lines)])
        check(f"{name}: drink invitation appears exactly once (it was played once)",
              sum("今度ぜひ一緒に飲みに行きませんか" in l and "店長:" in l for l in lines) == 1)
        check(f"{name}: no announcement-only / not-read text in the conversation",
              not any(s in mc for s in ANNOUNCE_ONLY + ["読み上げず", "読まない)", "(予告だけ"]))
        items = A.conversation_items(d, conv, t0)
        check(f"{name}: subtitles (conversation_items) skip the unplayed lines too",
              not any(who == "店長" and any(txt.startswith(v) and A.fmt_t(t) == at for at, v in WANT[name].items())
                      for t, who, txt in items))
        # 部長の耳 (faster-whisper の文字起こし) も、消した文を聞いていない (その文の時刻から次の店長の文の時刻 + 2 秒まで)
        rl, _ = A.robot_lines(d)
        asst = [(datetime.fromisoformat(ts).timestamp() - t0, txt) for ts, role, txt in rl if role == "assistant"]
        heard = [(c["t"], c["text"]) for c in conv if c.get("kind") == "robot"]

        def overlap(text, h):
            t, hh = A._reading(text, ""), A._reading(h, "")
            grams = {t[i:i + 3] for i in range(max(0, len(t) - 2))}
            return sum(g in hh for g in grams) / max(1, len(grams))
        worst = 0.0
        for i, (t, txt) in enumerate(asst):
            if not any(A.fmt_t(t) == at and txt.startswith(v) for at, v in WANT[name].items()):
                continue
            nxt = asst[i + 1][0] if i + 1 < len(asst) else t + 30
            worst = max(worst, overlap(txt, "".join(h for tt, h in heard if t - 1 <= tt < nxt + 2)))
        check(f"{name}: the boss's ear did not hear the removed lines (3-char overlap {worst:.2f} < 0.3)", worst < 0.3)
        # 数値: 店長の返事の数・繰り返しは鳴った文だけ。採点に渡す JSON に robot_unplayed は入らない
        m, _ = A.compute_metrics(d, meta, conv)
        n_all = sum(1 for _, role, _ in rl if role == "assistant")
        check(f"{name}: text.robot_turns counts played replies only ({n_all} - {len(WANT[name])})",
              m["text"]["robot_turns"] == n_all - len(WANT[name]), m["text"]["robot_turns"])
        check(f"{name}: robot_unplayed kept for us, hidden from the scorer",
              m["robot_unplayed"]["n"] == len(WANT[name]) and "robot_unplayed" not in A._scorer_metrics_json(m)
              and "流さなかった" not in A._scorer_metrics_json(m))
        if name == "20261010_123129_impatient":
            check(f"{name}: the drink sentence is no longer a near-repeat",
                  not any("飲みに行きませんか" in s for s in m["text"]["near_repeat_examples"]), m["text"]["near_repeat_examples"])
        # 言い間違えの比べ: 鳴らさなかった文を、その後の相槌「はい。」と比べた候補 (impatient 3:13) は出ない
        cands = A.misspeak_candidates(d, conv, t0)
        check(f"{name}: misspeak check skips unplayed lines", not any(c["at"] in WANT[name] for c in cands),
              [(c["at"], c["said"][:16], c["heard"][:16]) for c in cands])
        if orig is not None:
            # 前の版の会話との違いは、鳴らさなかった文の行だけ (前の版には括弧書きの「店長> (…)」を数えない画面の出力を渡す)
            nd = _offline.copy_run(src, scratch / (name + "_t3neutral"))
            f = nd / "terminal3_screen.log"
            f.write_text("\n".join(("(読まなかった行) " + l) if l.startswith("店長> ") and A.t3_line_kind(l[4:])[0] not in A.T3_LOGGED
                                   else l for l in f.read_text(encoding="utf-8").split("\n")), encoding="utf-8")
            old = orig.merged_conversation(nd, conv, t0).split("\n")
            removed = [l for l in old if any(l.startswith(f"[{at}] 店長: {v}") for at, v in WANT[name].items())]
            check(f"{name}: conversation = the previous version's minus exactly the unplayed lines ({len(removed)} lines)",
                  len(removed) == len(WANT[name]) and [l for l in old if l not in removed] == lines,
                  [l for l in old if l not in removed and l not in lines][:3] + ["<->"] + [l for l in lines if l not in old][:3])
            oc = orig.misspeak_candidates(nd, conv, t0)
            check(f"{name}: misspeak candidates = the previous version's minus the unplayed lines' (kept {len(cands)})",
                  [c for c in oc if c["at"] not in WANT[name]] == cands)
        # report.md (写しで作り直す): 鳴らさなかった返事の節があり、会話の節には無い
        A.refresh_metrics(d)
        rep = (d / "report.md").read_text(encoding="utf-8")
        sec, conv_sec = rep.split("## 会話")[0], rep.split("## 会話")[1]
        check(f"{name}: report.md lists the unplayed replies (outside the conversation section)",
              "鳴らさなかった返事" in sec and all(v in sec for v in WANT[name].values())
              and not any(f"[{at}] 店長: {v}" in conv_sec for at, v in WANT[name].items()))
    changed = _offline.tree_diff(before, _offline.tree_state(*avail))
    check(f"runs/ not written: {changed[:3]}", not changed)

print("ALL PASS" if not fails else f"FAILED {fails}")
sys.exit(1 if fails else 0)
