"""local_realtime.py の手元テスト (OpenAI・VOICEVOX・STT は使わない。TTS は偽物)。

  python test_local_realtime.py          # 偽物の LM Studio だけ
  python test_local_realtime.py --real   # + この PC の LM Studio (127.0.0.1:1234) で 1 回返事を作って時間を測る

★ 2026-10-10 確かめること: LM Studio が固まっても締め切りで繋ぎの一言を言い、response.done が必ず出る /
  文がゆっくり届いても、1 つの返事の音は途切れずに続けて出る / 返事は同時に 1 つだけ /
  返事の掃除 (道具の名前・JSON・中国語・店長の台詞を読まない。書かれた道具は呼ぶ) / ふつうの発言は変えない。
"""
import asyncio
import json
import socket
import sys
import time
import urllib.error

import local_realtime as LR

LR.LocalRealtime.resolve_model = staticmethod(lambda *a, **k: "mock-model")
LR.LocalRealtime._tools_supported = staticmethod(lambda *a, **k: True)


def fake_tts(self, text):
    time.sleep(0.3)                                     # 合成に 0.3 秒
    return b"\x00\x00" * int(LR.SR * 0.15 * len(text))  # 1 文字 0.15 秒の声


LR.LocalRealtime._tts_sync = fake_tts


class FakeResp:
    """SSE の行を、決まった間隔で返す偽物の応答。hang_after 行の後は止まる (socket の待ちで timed out)。"""

    def __init__(self, pieces, every, timeout, hang_after=None):
        self.pieces, self.every, self.timeout, self.hang_after = pieces, every, timeout, hang_after

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def __iter__(self):
        for i, p in enumerate(self.pieces):
            if self.hang_after is not None and i >= self.hang_after:
                time.sleep(self.timeout)
                raise socket.timeout("timed out")
            time.sleep(self.every)
            yield ("data: " + json.dumps({"choices": [{"delta": {"content": p}}]}, ensure_ascii=False) + "\n").encode()
        yield b"data: [DONE]\n"


def patch_urlopen(fn):
    LR.urllib.request.urlopen = fn


async def run_one(rt, wait=30.0, n_create=1):
    """response.create を送り、response.done までのイベントを (時刻, 型, 中身) で集める。"""
    t0 = time.monotonic()
    for _ in range(n_create):
        await rt.send(json.dumps({"type": "response.create"}))
    evs, dones = [], 0
    while time.monotonic() - t0 < wait:
        try:
            raw = await asyncio.wait_for(rt.q.get(), timeout=wait)
        except asyncio.TimeoutError:
            break
        m = json.loads(raw)
        evs.append((time.monotonic() - t0, m["type"], m))
        if m["type"] == "response.done":
            dones += 1
            if dones >= 1:
                await asyncio.sleep(0.2)
                while not rt.q.empty():
                    m = json.loads(rt.q.get_nowait())
                    evs.append((time.monotonic() - t0, m["type"], m))
                break
    return evs


def check_contiguous(evs):
    aud = [t for t, tp, _ in evs if tp == "response.output_audio.delta"]
    assert aud, "音が出ていない"
    span = aud[-1] - aud[0]
    assert span < 0.1, f"音が途切れて出ている (最初〜最後 {span:.2f} 秒)"
    done = [t for t, tp, _ in evs if tp == "response.done"]
    assert done and done[0] >= aud[-1], "response.done が音より先"
    return aud[0]


def transcript(evs):
    return "".join(m.get("transcript", "") for _, tp, m in evs if tp == "response.output_audio_transcript.done")


async def main(real=False):
    logs = []
    LR.LocalRealtime.LLM_TIMEOUT_S = 2.0

    def mk():
        return LR.LocalRealtime(log=lambda s: (logs.append(s), print("   ", s)))

    # 1) LM Studio が固まる (接続しても何も返さない) → 締め切り 2 秒で繋ぎの一言、done
    print("1) 固まる")
    def hang(req, timeout=None):
        time.sleep(timeout)
        raise socket.timeout("timed out")
    patch_urlopen(hang)
    rt = mk()
    evs = await run_one(rt)
    first = check_contiguous(evs)
    tr = transcript(evs)
    assert tr in LR.LocalRealtime.FALLBACK_LINES, tr
    assert not any(tp == "error" for _, tp, _ in evs), "error を Boss に送っている"
    print(f"   OK 繋ぎ「{tr}」 最初の音 {first:.2f} 秒 / done {evs[-1][0]:.2f} 秒")
    assert first < 4.0

    # 2) すぐ失敗する (接続できない) → 繋ぎの一言、done
    print("2) 接続できない")
    def refuse(req, timeout=None):
        raise urllib.error.URLError("connection refused")
    patch_urlopen(refuse)
    rt = mk()
    evs = await run_one(rt)
    check_contiguous(evs)
    assert transcript(evs) in LR.LocalRealtime.FALLBACK_LINES
    print(f"   OK 「{transcript(evs)}」")

    # 3) 1 文目の後で固まる → 締め切りまでの文だけで返事 (書きかけは読まない)、done
    print("3) 途中で固まる")
    pieces = ["それは", "いいね。", "でも", "お客さんは"]
    patch_urlopen(lambda req, timeout=None: FakeResp(pieces, 0.1, timeout, hang_after=3))
    rt = mk()
    evs = await run_one(rt)
    check_contiguous(evs)
    assert transcript(evs) == "それはいいね。", transcript(evs)
    print(f"   OK 「{transcript(evs)}」 done {evs[-1][0]:.2f} 秒")

    # 4) 文がゆっくり届く (1 文ごとに 0.6 秒) → 音は全文が揃ってから続けて出る (途中で間が空かない)
    print("4) ゆっくり届く")
    LR.LocalRealtime.LLM_TIMEOUT_S = 20.0
    pieces = ["なるほど。", "棚の前は", "混むよね。", "中央のテーブルなら", "どうかな?"]
    patch_urlopen(lambda req, timeout=None: FakeResp(pieces, 0.6, timeout))
    rt = mk()
    evs = await run_one(rt)
    first = check_contiguous(evs)
    assert transcript(evs) == "なるほど。棚の前は混むよね。中央のテーブルならどうかな?", transcript(evs)
    gen_end = 0.6 * len(pieces)
    print(f"   OK 最初の音 {first:.2f} 秒 (生成 {gen_end:.1f} 秒 + 最後の文の合成 0.3 秒)")
    assert first < gen_end + 0.3 + 0.5, "合成が生成と並行していない"

    # 5) 返事は同時に 1 つ: 2 つ目の response.create は断られる
    print("5) 重なり")
    patch_urlopen(lambda req, timeout=None: FakeResp(["うん。", "そうだね。"], 0.3, timeout))
    rt = mk()
    evs = await run_one(rt, n_create=2)
    errs = [m for _, tp, m in evs if tp == "error"]
    assert errs and errs[0]["error"]["code"] == "conversation_already_has_active_response", errs
    assert sum(tp == "response.done" for _, tp, _ in evs) == 1
    print("   OK 2 つ目は conversation_already_has_active_response")

    # ★ 2026-10-10 6) 返事の掃除: 道具の名前・JSON・中国語・店長の台詞を読まない。書かれた道具は本当に呼ぶ
    print("6) 返事の掃除 (道具の名前・JSON・中国語・店長の台詞)")
    LR.LocalRealtime.LLM_TIMEOUT_S = 5.0
    TOOLS = [{"type": "function", "name": "walk_to", "description": "",
              "parameters": {"type": "object", "properties": {"place": {"type": "string",
                             "enum": ["入口正面", "丸テーブルの入口側", "丸テーブルの手前側"]}}, "required": ["place"]}},
             {"type": "function", "name": "come_to_store_manager", "description": "",
              "parameters": {"type": "object", "properties": {}, "required": []}},
             {"type": "function", "name": "gesture", "description": "",
              "parameters": {"type": "object", "properties": {"name": {"type": "string",
                             "enum": ["think", "agree", "open", "wave"]}}, "required": ["name"]}}]

    def calls_of(evs):
        return [(m["name"], json.loads(m["arguments"])) for _, tp, m in evs if tp == "response.function_call_arguments.done"]

    async def leak(pieces, resp=None, second=None):
        n = {"i": 0}
        def op(req, timeout=None):
            n["i"] += 1
            return FakeResp(second if (second is not None and n["i"] > 1) else pieces, 0.02, timeout)
        patch_urlopen(op)
        rt = mk()
        await rt.send(json.dumps({"type": "session.update", "session": {"instructions": "部長", "tools": TOOLS}}))
        t0 = time.monotonic()
        await rt.send(json.dumps({"type": "response.create", **({"response": resp} if resp else {})}))
        evs = []
        while time.monotonic() - t0 < 15:
            m = json.loads(await asyncio.wait_for(rt.q.get(), 15))
            evs.append((0, m["type"], m))
            if m["type"] == "response.done":
                break
        fb = any(m.get("local_fallback") for _, tp, m in evs if tp == "response.output_audio_transcript.done")
        return transcript(evs), calls_of(evs), fb, n["i"], rt

    cases = [
        # (LLM の出力の切れ端, 読む文, 呼ぶ道具)  — 今日の試合 (20261010_004621 / 011503) の実物
        (["ちょっと丸テーブルの方へ", "行こうか。[walk_to]\n", '{"place": "丸テーブルの', '入口側"}'],
         "ちょっと丸テーブルの方へ行こうか。", [("walk_to", {"place": "丸テーブルの入口側"})]),
        (['walk_to "入口正面"', "ちょっと考えてみるよ。", "確かに外から見えるところは重要だけど、店内に入ってからの流れも大事だね。"],
         "ちょっと考えてみるよ。確かに外から見えるところは重要だけど、店内に入ってからの流れも大事だね。",
         [("walk_to", {"place": "入口正面"})]),
        (["なるほどね。", "通路を邪魔せず、注目度も上げられるかもしれないな。", "店長: はい、その通りです。",
          "入口と丸テーブルで半分ずつ置いて比べてみようかと思います。"],
         "なるほどね。通路を邪魔せず、注目度も上げられるかもしれないな。", []),
        (["部長: うーん…なるほどね。", "確かにガラス越しにしか見えないのは入口正面だけなんだな。[come_to_store_manager]"],
         "うーん…なるほどね。確かにガラス越しにしか見えないのは入口正面だけなんだな。", [("come_to_store_manager", {})]),
        (['{"name": "gesture", "arguments": {"name": "agree"}}', "うん、いいね。"], "うん、いいね。", [("gesture", {"name": "agree"})]),
        (["うん、それはいいね。", "1週間かけて様子を見よう。\n店長：ありがとうございます。\n部長: じゃあ頼むよ。"],
         "うん、それはいいね。1週間かけて様子を見よう。", []),
    ]
    for pieces, want, want_calls in cases:
        tr, cl, fb, _, _ = await leak(pieces)
        assert tr == want, (tr, want)
        assert cl == want_calls, (cl, want_calls)
        assert not fb
        print(f"   OK 「{tr}」 道具 {cl}")

    # 中国語だけ (片仮名の混ざる文も) → 何も残らない → 繋ぎの一言 (local_fallback の印つき)
    tr, cl, fb, _, _ = await leak(["嗯，确实从入口看过去这里挺显眼的。", "不过如果让顾客一进来就能看到并产生兴趣，然后再引导他们走到丸テーブル旁细细查看新商品，或许是个更好的办法呢。"])
    assert tr in LR.LocalRealtime.FALLBACK_LINES and fb and cl == [], (tr, fb, cl)
    print(f"   OK 中国語だけ → 繋ぎ「{tr}」 (local_fallback)")
    # 道具の名前 + 中国語 → 道具は呼び、話す文は道具なしでもう一度頼む
    tr, cl, fb, n, _ = await leak(["come_to_store_manager  嗯，确实从入口看过去这里挺显眼的。"],
                                  second=["そうだね、入口の方へ戻ろう。"])
    assert tr == "そうだね、入口の方へ戻ろう。" and cl == [("come_to_store_manager", {})] and n == 2 and not fb, (tr, cl, n)
    print(f"   OK 道具 + 中国語 → 道具 {cl}、もう一度頼んで「{tr}」")
    # 道具を使わない返事 (tool_choice none) では、書かれた道具を呼ばない (読まないだけ)
    tr, cl, fb, _, rt = await leak(["ちょっと見てみよう。[walk_to]\n", '{"place": "入口正面"}'], resp={"tool_choice": "none"})
    assert tr == "ちょっと見てみよう。" and cl == [], (tr, cl)
    assert rt.history[-1]["content"] == "ちょっと見てみよう。"         # 記録 (次の頼みの文脈) にもごみを残さない
    print(f"   OK tool_choice none → 「{tr}」 道具なし / 記録もきれい")
    # システムの指示に、台詞の決まり (日本語だけ・店長の台詞や道具の名前を書かない) が入っている
    assert "店長の返事は書かない" in LR.LocalRealtime.STYLE_NOTE and "中国語" in LR.LocalRealtime.STYLE_NOTE

    # 7) ふつうの日本語は変えない (runs/ の全試合の部長の発言で、ごみの無いもの全部)
    print("7) ふつうの発言は変えない (runs/ の全試合の部長の発言)")
    import glob
    import re as _re
    good = changed = 0
    convs = sorted(glob.glob(str(LR.__file__).rsplit("/", 1)[0] + "/runs/*/conversation.txt"))
    if not convs:                                          # ★ 2026-10-10 runs/ の無い所 (記録を置かない PC) では飛ばす
        print("SKIP 7) runs/ がありません (本物の試合の発言で確かめる部分)")
    for f in convs:
        for line in open(f, encoding="utf-8"):
            mm = _re.match(r"\[\d+:\d\d\] 部長: (.*)", line)
            if not mm:
                continue
            said = mm.group(1).strip()
            if _re.search(r"[A-Za-z_]{4,}|店長[:：]|[嗯们这个让]|\{", said):
                continue                                         # ごみ入り (上で試した)
            st, out = {}, []
            for sent in LR.LocalRealtime.SENT_END.findall(said + "\n"):
                c = LR.clean_reply_sentence(sent, st, {})
                if c:
                    out.append(c)
            good += 1
            if _re.sub(r"\s", "", "".join(out)) != _re.sub(r"\s", "", said):   # 文ごとの前後の空白は元から読まない
                changed += 1
                print("    変わった:", said, "→", "".join(out))
    if convs:
        assert good >= 300 and changed == 0, (good, changed)
        print(f"   OK {good} 文、変わったもの 0")

    # ★ 2026-10-10 8) 決まった台詞 (speak_exact) を呼んだ側が取り消されても、台詞は最後まで言い、response.done が必ず出る
    #   (Boss.reply_when_quiet が店長の話し出しで取り消され、冒頭の 2 つ目の台詞が出ず response_active が 30 秒立ったままだった)
    print("8) 決まった台詞の取り消し")
    rt = mk()
    job = asyncio.ensure_future(rt.speak_exact("いやいや、写真で顔は見ていたからね。", metadata={"boss_seq": "7"}))
    await asyncio.sleep(0.1)
    job.cancel()
    await asyncio.sleep(0.2 + 0.3 + 0.3)                 # 合成 0.3 秒 + 余裕
    evs = []
    while not rt.q.empty():
        evs.append(json.loads(rt.q.get_nowait()))
    tps = [m["type"] for m in evs]
    assert tps[0] == "response.created" and tps[-1] == "response.done", tps
    assert "response.output_audio.delta" in tps and transcript([(0, m["type"], m) for m in evs]) == "いやいや、写真で顔は見ていたからね。"
    done = evs[-1]["response"]
    assert done["status"] == "completed" and done["metadata"] == {"boss_seq": "7"} and done["id"] == evs[0]["response"]["id"]
    assert not rt._busy and rt.history[-1]["content"] == "いやいや、写真で顔は見ていたからね。"
    print(f"   OK 取り消しても {tps[0]} … {tps[-1]} (status {done['status']})")

    # 9) 返事の始め・生成の終わりの知らせ、response_id / metadata / 断りの event_id
    print("9) 返事の知らせと番号")
    LR.LocalRealtime.LLM_TIMEOUT_S = 5.0
    patch_urlopen(lambda req, timeout=None: FakeResp(["うん。", "そうだね。"], 0.3, timeout))
    rt = mk()
    t0 = time.monotonic()
    await rt.send(json.dumps({"type": "response.create", "event_id": "boss_req_3", "response": {"metadata": {"boss_seq": "3"}}}))
    await asyncio.sleep(0.05)
    await rt.send(json.dumps({"type": "response.create", "event_id": "boss_req_4", "response": {"metadata": {"boss_seq": "4"}}}))
    evs = []
    while time.monotonic() - t0 < 10:
        m = json.loads(await asyncio.wait_for(rt.q.get(), 10))
        evs.append((time.monotonic() - t0, m["type"], m))
        if m["type"] == "response.done":
            break
    tps = [tp for _, tp, _ in evs]
    rid = evs[0][2]["response"]["id"] if tps[0] == "response.created" else None
    assert rid and evs[0][2]["response"]["metadata"] == {"boss_seq": "3"}, evs[0]
    errs = [m for _, tp, m in evs if tp == "error"]
    assert errs and errs[0]["error"]["event_id"] == "boss_req_4", errs
    prog = [(t, m) for t, tp, m in evs if tp == "response.local_progress"]
    aud = [t for t, tp, _ in evs if tp == "response.output_audio.delta"]
    assert prog and prog[0][1]["stage"] == "llm_done" and prog[0][0] <= aud[0], (prog, aud[:1])
    assert all(m.get("response_id") == rid for _, tp, m in evs if tp.startswith("response.") and tp not in
               ("response.created", "response.done")), "response_id が無い・違う"
    assert evs[-1][2]["response"] == {"id": rid, "status": "completed", "metadata": {"boss_seq": "3"}}, evs[-1]
    print(f"   OK created → local_progress ({prog[0][0]:.2f} 秒) → 音 ({aud[0]:.2f} 秒) → done、断りに event_id")

    # 10) 決まった台詞は、前の返事 (LLM) が終わるまで待つ (声を重ねない)。待っている間の response.create は断る
    print("10) 決まった台詞は前の返事の後")
    patch_urlopen(lambda req, timeout=None: FakeResp(["なるほど。", "それで?"], 0.4, timeout))
    rt = mk()
    t0 = time.monotonic()
    await rt.send(json.dumps({"type": "response.create"}))
    await asyncio.sleep(0.1)
    ex = asyncio.ensure_future(rt.speak_exact("ちょっとこっちも見てみようか。"))
    await asyncio.sleep(0.1)
    await rt.send(json.dumps({"type": "response.create", "event_id": "boss_req_9"}))
    evs, dones = [], 0
    while time.monotonic() - t0 < 15 and dones < 2:
        m = json.loads(await asyncio.wait_for(rt.q.get(), 15))
        evs.append((time.monotonic() - t0, m["type"], m))
        dones += m["type"] == "response.done"
    await ex
    created = [m["response"]["id"] for _, tp, m in evs if tp == "response.created"]
    first_done = next(i for i, (_, tp, _) in enumerate(evs) if tp == "response.done")
    exact_aud = [i for i, (_, tp, m) in enumerate(evs) if tp == "response.output_audio.delta" and m.get("response_id") == created[1]]
    assert len(created) == 2 and exact_aud and min(exact_aud) > first_done, "決まった台詞の声が前の返事と重なった"
    assert any(tp == "error" and m["error"].get("event_id") == "boss_req_9" for _, tp, m in evs), "待っている間の頼みを断っていない"
    trs = [m["transcript"] for _, tp, m in evs if tp == "response.output_audio_transcript.done"]
    assert trs == ["なるほど。それで?", "ちょっとこっちも見てみようか。"], trs
    print("   OK LLM の返事 → done → 決まった台詞 (重ならない)、間の頼みは断る")

    # 11) 返事の掃除で日本語を落とさない: 漢字だけの体言止め・小文字の英単語 (sns / user / wi-fi)。中国語は今までどおり落とす
    print("11) 漢字だけの日本語・英単語")
    keep = ["一週間様子見。", "入口正面、丸テーブル中央。", "了解、LED照明も確認しよう。", "POPはsnsでも使えるかな？",
            "それ、user目線だとどう?", "一応、wi-fiも見ておこう。", "QRコードとsaleの札、iPhoneでも見える?", "目的達成。"]
    for k in keep:
        out = LR.clean_reply_sentence(k, {}, {})
        assert out == k, (k, out)
    for zh in ["嗯，确实从入口看过去这里挺显眼的。", "我觉得这个位置很好。", "新商品放在中央圆桌的。", "这样可以吗？",
               "顾客进来以后会先看到入口。", "不过如果让顾客一进来就能看到并产生兴趣，或许是个更好的办法呢。"]:
        assert LR.clean_reply_sentence(zh, {}, {}) == "", zh
    assert LR.clean_reply_sentence("それはjsonで、functionだね。", {}, {}) == "それは で、だね。"   # (外した跡の空白は以前から)
    out = LR.clean_reply_sentence("ちょっとco-opも見よう。", {}, {})
    assert out == "ちょっと も見よう。" and "-" not in out, out      # ハイフンの語は丸ごと外す (「- 」を残さない)
    print(f"   OK 日本語 {len(keep)} 文はそのまま、中国語は落とす")

    if real:
        import urllib.request as ur
        importlib_reload_urlopen = ur.__dict__.get("_orig_urlopen")
        LR.urllib.request.urlopen = importlib_reload_urlopen
        LR.LocalRealtime.resolve_model = staticmethod(lambda *a, **k: "qwen2.5-7b-instruct-1m")
        print("8) 本物の LM Studio (TTS は偽物 0.3 秒/文)")
        rt = mk()
        rt.instructions = "あなたはスーパーの部長。店長と売り場の相談をしている。"
        rt.history = [{"role": "user", "content": "店長: 新商品は入口の棚に置くのがいいと思います。"}]
        for i in range(2):
            evs = await run_one(rt, wait=40)
            first = check_contiguous(evs)
            print(f"   OK 「{transcript(evs)}」 最初の音 {first:.2f} 秒 llm_s={rt.stats['llm_s'][-1]:.2f}")
            rt.history.append({"role": "user", "content": "店長: 入口の方がお客さんの目に入るからです。"})
    print("すべて OK")


if __name__ == "__main__":
    import urllib.request as _ur
    _ur._orig_urlopen = _ur.urlopen
    asyncio.run(main("--real" in sys.argv))
