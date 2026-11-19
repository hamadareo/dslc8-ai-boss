"""AI 部長のローカル版のエンジン: OpenAI Realtime の代わりに、GPUサーバー の中だけで動く部品をつなぐ。

  耳   : 店長の声 (24kHz PCM) を音量で区切り (VAD)、stt_server.py (faster-whisper) で文字にする
  頭   : LM Studio (OpenAI 互換の /v1/chat/completions。道具 = walk_to 等の function calling も)
  口   : VOICEVOX (/audio_query → /synthesis)

ai_boss.py の Boss は Realtime と決まったイベントだけでやりとりしているので、同じイベントを作って返す
(send() で受け取り、async for で返す)。Boss の進め方 (冒頭の台詞・相づちに返事しない・沈黙で一言 等) は変えない。

  受け取る: session.update / input_audio_buffer.append / response.create / conversation.item.create
  返す    : input_audio_buffer.speech_started / .committed / conversation.item.input_audio_transcription.completed /
            response.created / response.output_audio.delta / response.output_audio_transcript.done /
            response.function_call_arguments.done / response.done / error
            (★ 2026-10-10 Realtime と同じく response.* には response_id、response.created / done の response には id と
             頼みの metadata、断りの error には頼みの event_id を付ける。生成の途中の知らせ response.local_progress も出す)
"""
import asyncio
import base64
import io
import json
import os
import random
import re
import socket
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
import wave

import numpy as np

SR = 24000
FRAME = SR * 2 // 50          # 20ms (Boss.mic_loop と同じ区切り)


def _post(url, data, headers=None, timeout=60):
    req = urllib.request.Request(url, data=data, headers=headers or {})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def _is_timeout(e):
    """★ 2026-10-10 待ちの時間切れの失敗か (socket.timeout・URLError(timed out) 等。断られた・つながらない、とは分ける)。"""
    r = getattr(e, "reason", e)
    return isinstance(r, (TimeoutError, socket.timeout)) or "timed out" in str(e).lower()


def _llm_pick():
    """★ 2026-10-10 頭のモデルを選ぶ決まり (llm_pick.py。標準ライブラリだけなので start_local.sh 等の python3 からも使う)。"""
    try:
        import llm_pick  # noqa: PLC0415
    except ImportError:
        import sys  # noqa: PLC0415
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        import llm_pick  # noqa: PLC0415
    return llm_pick


# ★ 2026-10-10 部長の LLM の返事の掃除 (読み上げ・記録の前に、1 文ずつ)。今日の試合で部長が言った・書いたごみ:
#   ・道具の名前・引数: 「ちょっと丸テーブルの方へ行こうか。[walk_to]\n{"place": "丸テーブルの入口側"}」(JSON の中の日本語まで読んだ)、
#     「walk_to "入口正面"ちょっと考えてみるよ」→ 店長の耳には「ワーク、2、入り口正面」、「come_to_store_manager」→「カム、ツー、ストア…」
#   ・中国語: 「嗯，确实从入口看过去这里挺显眼的。不过如果让顾客…走到丸テーブル旁细细查看新商品…」(片仮名が混ざる文もある)
#   ・店長の台詞まで書く: 「…かもしれないな。店長: はい、その通りです。入口と丸テーブルで半分ずつ…」
#   道具の名前を書いた時は、その道具を本当に呼ぶ (部長は歩くつもりだった)。何も残らなければ繋ぎの一言 (FALLBACK_LINES)。
_IDENT = r"[A-Za-z][A-Za-z0-9]*(?:_[A-Za-z0-9]+)+"            # snake_case (walk_to / come_to_store_manager / tool_call)
TOOL_TOKEN = re.compile(r"[\[【<(`*]*\s*(?:functions\.)?(?P<name>" + _IDENT + r")\s*(?P<paren>\([^()]*\))?\s*[\]】>)`*]*"
                        r"(?:\s*[:：=]?\s*(?P<q>[\"「“『](?P<qv>[^\"」”』\n]{1,30})[\"」”』]))?")
CAMEL = re.compile(r"(?<![A-Za-z])[a-z]+(?:[A-Z][a-z0-9]+)+(?![A-Za-z])")     # walkTo 等
# 部長自身の役の名札 (文の頭) は外す。店長 (相手) の名札・会話の書式の印が出たら、そこから後は全部捨てる (店長の台詞を代わりに書いている)
ROLE_HEAD = re.compile(r"^\s*[「『]?(?:湯川部長|部長|ボス|Boss|boss|assistant|Assistant|AI)\s*[:：]\s*")
ROLE_ANY = re.compile(r"(?:湯川部長|部長)\s*[:：]\s*")
TURN_MARK = re.compile(r"(?:清水店長|店長|清水|ロボット|Manager|manager|User|user|ユーザー|Human|human)\s*[:：]|"
                       r"<\|im_(?:start|end)\|>|<\|eot_id\|>|<end_of_turn>|<start_of_turn>|[(（]\s*進行の指示")
# 日本語では使わない簡体字 (日本の字体と違うもの)
ZH_ONLY = set("们这个吗呢还让过说对时没为么嗯确实显从进产顾兴导细查许办吧啊给样经东车门问题该应开关见长发现觉认识怎谁圆")
HIRA = re.compile(r"[ぁ-ゟ]")
KATA = re.compile(r"[ァ-ヺー]")
HAN = re.compile(r"[一-鿿]")
# 小文字だけの英単語 (json / function / eah / 「しin」)。★ 2026-10-10 「wi-fi」のようなハイフンでつないだ語は 1 語として見る
#   (以前は wi と fi を別々に外して「- 」が残った)
ASCII_WORD = re.compile(r"(?<![A-Za-z0-9\-])[a-z][a-z']*(?:-[a-z0-9]+)*(?![A-Za-z0-9\-])")
# 日本語の台詞に小文字のまま混ざってよい英単語 (売り場・研修の話でよく出る)。★ 2026-10-10 sns / user が外されていた
ASCII_OK = {"iphone", "ipad", "android", "wifi", "wi-fi", "pop", "pops", "ok", "sns", "user", "users", "qr", "sale", "sales",
            "led", "pc", "tv", "app", "apps", "web", "line", "cm", "sd", "usb", "ai", "ec", "diy", "pr", "pos", "sku",
            "new", "off", "free", "cafe", "menu", "mail", "email", "instagram", "youtube", "tiktok", "pdf", "faq"}
ASCII_MIN = 2                                                   # 1 文字 (「x」等) は外さない (以前の正規表現と同じ)
# ★ 2026-10-10 中国語の読点・助詞 (漢字だけの文を中国語と見るのは、これか簡体字がある時だけ)
ZH_PARTICLE = re.compile(r"[吗呢吧嘛啊嗯，]|[了的][。！？!?]|的(?=[一-鿿])")


def is_chinese(s):
    """中国語の文か (ひらがなが無く簡体字か中国語の読点「，」がある。片仮名も無く漢字だけの長い文で中国語の助詞がある。
    またはひらがながごく少なく簡体字が多い)。
    ★ 2026-10-10 以前は「ひらがな無し・漢字 6 字以上」だけで中国語にしていて、「一週間様子見。」「入口正面、丸テーブル中央。」
    のような体言止めの日本語まで読まなかった。漢字の数で決めるのは、片仮名が無く、中国語の印がある時だけ。"""
    hira, kata, han = len(HIRA.findall(s)), len(KATA.findall(s)), len(HAN.findall(s))
    zh = sum(c in ZH_ONLY for c in s)
    if hira == 0 and (zh or "，" in s):
        return True
    if hira == 0 and kata == 0 and han >= 6 and ZH_PARTICLE.search(s):
        return True
    return zh >= 2 and hira / max(1, hira + kata + han) < 0.15


def _json_spans(s):
    """s の中の {…} (入れ子も) の位置。閉じていない「{…」は文の終わりまで。[(start, end, obj または None)]"""
    out, i = [], 0
    while True:
        j = s.find("{", i)
        if j < 0:
            break
        depth, k, in_str = 0, j, False
        while k < len(s):
            c = s[k]
            if c == '"' and (k == 0 or s[k - 1] != "\\"):
                in_str = not in_str
            elif not in_str and c == "{":
                depth += 1
            elif not in_str and c == "}":
                depth -= 1
                if depth == 0:
                    break
            k += 1
        end = min(len(s), k + 1)
        try:
            obj = json.loads(s[j:end])
        except Exception:  # noqa: BLE001
            obj = None
        out.append((j, end, obj))
        i = end
    # 閉じ括弧だけ残った断片 (「"place": "入口正面"}」= 前の文で { が始まった)
    m = re.match(r'^\s*"?[A-Za-z_]+"?\s*:\s*[^{}]*\}', s)
    if m:                                                        # (中に { が無いので、後の {…} とは重ならない)
        out.insert(0, (0, m.end(), None))
    return out


def _tool_args(name, schema, raw=None, value=None):
    """書かれた道具の呼び出しの引数を、道具の定義 (parameters) に合わせて作る。作れなければ None。"""
    props = (schema or {}).get("properties") or {}
    req = list((schema or {}).get("required") or props.keys())
    args = {}
    if isinstance(raw, dict):
        inner = raw.get("arguments", raw.get("parameters", raw)) if raw.get("name") in (name, None) else raw
        if isinstance(inner, str):
            try:
                inner = json.loads(inner)
            except Exception:  # noqa: BLE001
                inner = {}
        args = {k: v for k, v in (inner or {}).items() if k in props}
    elif isinstance(raw, str):                                   # walk_to(place="入口正面") / walk_to("入口正面")
        for k, v in re.findall(r"(\w+)\s*[=:]\s*[\"'「]([^\"'」]*)[\"'」]", raw):
            if k in props:
                args[k] = v
        if not args:
            mv = re.search(r"[\"'「]([^\"'」]+)[\"'」]", raw)
            value = mv.group(1) if mv else value
    if not args and value is not None and len(req) == 1:
        args = {req[0]: value}
    for k in req:
        if k not in args:
            return None
        enum = (props.get(k) or {}).get("enum")
        if enum and args[k] not in enum:
            return None
    return args


def clean_reply_sentence(sent, st, tools=None):
    """部長の返事の 1 文を、読み上げてよい形にする ('' = 読まない)。st は 1 回の返事の間の状態:
    stop (店長の台詞が始まった。以後は全部捨てる) / await (名前だけ書かれた道具。次の {…} を引数にする) /
    calls (書かれた道具の呼び出し [(name, args)]) / dropped (捨てた部分。記録用)。tools = {名前: parameters} (None なら呼ばない)。"""
    if st.get("stop"):
        st.setdefault("dropped", []).append(sent.strip())
        return ""
    drop = st.setdefault("dropped", [])
    calls = st.setdefault("calls", [])
    s = sent
    m = TURN_MARK.search(s)
    if m:                                                        # 店長の台詞・会話の書式: ここから後は捨てる
        drop.append(s[m.start():].strip())
        s, st["stop"] = s[:m.start()], True
    s = ROLE_HEAD.sub("", s)
    s = ROLE_ANY.sub("", s)

    def add_call(name, args):
        if tools is not None and name in tools and args is not None and all(n != name for n, _ in calls):
            calls.append((name, args))

    # {…} (道具の引数・JSON): 読まない。名前だけ前に書かれた道具があれば、その引数にする
    spans = _json_spans(s)
    for a, b, obj in reversed(spans):
        piece = s[a:b]
        drop.append(piece.strip())
        if isinstance(obj, dict) and tools is not None:
            nm = obj.get("name") if obj.get("name") in tools else st.get("await")
            if nm in tools:
                add_call(nm, _tool_args(nm, tools[nm], obj))
                if nm == st.get("await"):
                    st["await"] = None
        s = s[:a] + s[b:]

    # 道具の名前 (と、続けて書かれた引数)
    def tool_sub(mt):
        name = mt.group("name")
        known = tools is not None and name in tools
        if known:
            args = _tool_args(name, tools[name], mt.group("paren"), mt.group("qv"))
            if args is not None:
                add_call(name, args)
            elif not mt.group("paren"):
                st["await"] = name                              # 引数は次の {…} かも
        drop.append(mt.group(0).strip())
        if mt.group("q") and not (known and _tool_args(name, tools[name], None, mt.group("qv")) is not None):
            return mt.group("qv")                               # 引数でなかった「…」は話す文として残す
        return " "
    s = TOOL_TOKEN.sub(tool_sub, s)
    s = CAMEL.sub(lambda mm: mm.group(0) if mm.group(0).lower() in ASCII_OK else (drop.append(mm.group(0)), " ")[1], s)
    if HIRA.search(s) or KATA.search(s) or HAN.search(s):         # 日本語の文に混ざった小文字の英単語
        s = ASCII_WORD.sub(lambda mm: mm.group(0) if (mm.group(0).lower() in ASCII_OK or len(mm.group(0)) < ASCII_MIN)
                           else (drop.append(mm.group(0)), " ")[1], s)
    s = re.sub(r"\[\s*\]|【\s*】|「\s*」|\(\s*\)|（\s*）|``", "", s)
    s = re.sub(r"[ \t　]{2,}", " ", s)
    s = re.sub(r"[ \t　]+([。、！？!?…])", r"\1", s)            # 外した跡の空白 (「なるほど 。」)
    s = re.sub(r"([、。！？])[ \t　]+", r"\1", s)
    # 外した跡の頭の記号 (「」」は残す: 「何だろう？」って の「？」で文が切れて、次の文が「」」で始まる)
    s = re.sub(r"^[\s、,，:：;；。\]】\"'`*]+", "", s)
    if s.strip() and is_chinese(s):
        drop.append(s.strip())
        return ""
    return s.strip()


class LocalRealtime:
    SENT_END = re.compile(r"(.+?[。！？!?\n])")
    JUNK = re.compile("[\U0001F000-\U0001FAFF\u2600-\u27BF\u2B00-\u2BFF\uFE0F♡♥☆★♪～〜]+")
    JA = re.compile(r"[\u3040-\u30FF\u4E00-\u9FFF]")
    MAX_SENTENCES = 3      # これより後の文は話さない (ローカルのモデルは長く話しがちで、店長が割り込めず間が空く)
    # ★ 2026-10-10 LM Studio が固まると、urlopen の 120 秒の待ちの間ずっと response.done が出ず (131.68 に頼んで 251.79 に
    #   timed out)、Boss の response_active が立ったまま = 沈黙で一言も途中の話題も出ず、約 100 秒黙った。
    #   生成の締め切り (response.create を受けてから。STT 待ちも含む) を短くし、間に合わなければ短い繋ぎの一言を言う
    LLM_TIMEOUT_S = float(os.environ.get("AI_BOSS_LLM_TIMEOUT_S", "20"))
    # ★ 2026-10-10 繋ぎの一言は、迷う声 + 店長に話を返すだけにする (合意・締め・考えておく・反対・新しい話題に聞こえない言い方)。
    #   以前の「うーん…ちょっと考えさせて。で、どう思う?」を端末3 は「考えさせて」= 部長が歩み寄った (一段落) と受け取り、
    #   話し合いの最中に一段落の後の一手 (飲みのお誘い) を打った (runs/20261010_123129_impatient 2:47 → 3:13)。
    #   「ちょっと待ってね」は端末3 の案内を止める言葉 (待って)、「なるほどね」は受け止め (歩み寄り) に聞こえる。
    #   考えさせて/考えておく/持ち帰/いいね/わかった/それで/任せる/なるほど/賛成/納得/OK・待って・どうぞ/続けて は使わない。
    #   端末3 の合意の判定 (LiveDialogue._voice_agreement_heard 等) に当たらないことを tests/offline/t1010e/test_fallback_lines.py で確かめる
    FALLBACK_LINES = ["うーん、そうだなあ…。君はどう思う?", "ふむ…。もう少し詳しく聞かせてくれるかな?",
                      "うーん、そうだなあ…。店長はどう思う?", "ふむ…。店長ならどうする?"]

    # ★ 2026-10-10 選んだモデルが読み込まれていない時、試合の前に読み込ませる待ちの上限 (秒。_warm_up)
    WARMUP_S = float(os.environ.get("AI_BOSS_LLM_WARMUP_S", "120"))
    # ★ 2026-10-10 その待ちが時間切れの時 (LM Studio は裏で読み込みを続けている)、他のモデルに替える前に、読み込み済みに
    #   なるのをもう少し待つ秒数。web_panel.py の「最初の一言」の見張りは、読み込み中なら WARMUP_S + これだけ長く待つ
    WARMUP_EXTRA_S = float(os.environ.get("AI_BOSS_LLM_WARMUP_EXTRA_S", "60"))
    # ★ 2026-10-10 部長の頭 (LLM) の失敗 (繋ぎの一言・返事を作れなかった) が、続けて FAIL_STREAK 回、または
    #   FAIL_MIN 回以上かつ LLM の返事の FAIL_RATIO 以上になったら「部長の失敗」とし、BOSS_FAILED_MARK の行を 1 回出す。
    #   web_panel.py がこの行を見て試合を止め、採点 (OpenAI) をしない (run_series.py もそこで終わる)。
    #   以前は LM Studio が落ちても 5 分間「うーん…ちょっと考えさせて」を繰り返し、その試合を採点していた
    FAIL_STREAK = int(os.environ.get("AI_BOSS_FALLBACK_STREAK", "3"))
    FAIL_MIN = 3
    FAIL_RATIO = float(os.environ.get("AI_BOSS_FALLBACK_RATIO", "0.4"))
    BOSS_FAILED_MARK = "[local] ⚠ 部長の失敗:"          # web_panel.py の BOSS_FAILED_MARK と同じ文字 (変える時は両方)
    boss_failed = None                                   # 部長の失敗の理由 (_note_llm_reply が決める。None = 大丈夫)

    @staticmethod
    def resolve_model(llm_url, want="auto", log=print):
        """使う LLM の名前 (試合ごとに変えない。決まりは llm_pick.py):
        ① want (AI_BOSS_LLM_MODEL) があればそれ (LM Studio の一覧の名前の一部でもよい。1 つだけ合えばその名前)
        ② 無ければ LM Studio の一覧 (/api/v0/models) の、道具 (tool_use) を使える LLM だけから、優先の順 (AI_BOSS_LLM_PREFER。
           既定は qwen3.5 → qwen2.5-7b-instruct の順) で選ぶ。道具を使えるモデルがあれば、使えないモデルは選ばない。読み込み済みか
           どうかは同じ順位の中でだけ見る。読み込まれていなければ、試合の前に読み込ませる (_warm_up)
        ③ LM Studio 以外 (/v1/models だけ。llama-server 等) は、優先の順で 1 つ目。埋め込み用 (embeddings) は使わない。
        ★ 2026-10-10 以前は「読み込み済みの物を先に」で、道具を使えない google/gemma-2-9b を 3 試合選んだ (31〜59 点。すぐ折れる・
          道具の名前を読み上げる)。qwen2.5-7b-instruct-1m の 2 試合は 58〜70 点。
        ★ 2026-10-10 試合の前に確かめて、だめなら RuntimeError で始めない (部長が最初の一言の前に終わる → web_panel.py が端末3 を
          止め、採点しない): 頭のサーバーに届かない / 指定のモデル (①) が一覧に無い・いくつも合う / 読み込めない。
          以前は指定のモデルの時、サーバーを確かめずにその名前を返し、LM Studio が落ちていると 5 分の繋ぎの一言の試合を採点していた。
        どの場合も最後に「[local] 部長の頭のモデル: <名前>」を 1 行出す (run_series.py の --expect-boss-model・compare_runs.py が読む)。"""
        lp = _llm_pick()
        explicit = bool(want) and want != "auto"
        base = llm_url.rstrip("/")
        try:
            rows, kind = lp.server_models(base, timeout=5)
        except Exception as e:  # noqa: BLE001
            raise RuntimeError(f"部長の頭 (LLM のサーバー {base}) に届きません: {str(e)[:160]}。LM Studio を起動してから、"
                               "試合を始め直してください") from e
        llms = [n for n in map(lp.norm, rows) if n]
        if explicit:
            best, why = lp.find(rows, want)
            if best is None:
                raise RuntimeError(f"部長の頭のモデル AI_BOSS_LLM_MODEL={want} が {base} にありません ({why})。"
                                   "LM Studio でモデルを入れるか、AI_BOSS_LLM_MODEL を直してください")
            log(f"[local] {'LM Studio' if kind == 'v0' else base} のモデルを指定どおり使います: {best['id']} "
                f"(AI_BOSS_LLM_MODEL={want}。{why}{'・' + best['state'] if best.get('state') else ''})")
        elif kind == "v0":
            best, why = lp.pick(rows)
            if best is None:
                raise RuntimeError(f"LM Studio ({base}) に使える LLM がありません (LM Studio でモデルを入れてください)")
            log(f"[local] LM Studio のモデルを自動で選びました: {best['id']} ({why}。候補 {len(llms)} 個: "
                + ", ".join(n["id"] + ("" if n["tool"] else " (道具なし)") for n in llms) + ")")
        else:
            pool, _ = lp.rank(rows)
            if not pool:
                raise RuntimeError(f"LLM のサーバー ({base}) に使える LLM がありません")
            best = pool[0]
            log(f"[local] モデルを自動で選びました: {best['id']} (/v1/models。優先の順。候補 {len(pool)} 個)")
        mid = best["id"]
        if kind == "v0" and best.get("state") not in ("loaded", None):     # not-loaded (読み込み中も)
            mid = LocalRealtime._warm_up(base, best, None if explicit else rows, log)
        log(f"[local] 部長の頭のモデル: {mid}")
        return mid

    @staticmethod
    def _state_of(base, mid):
        """LM Studio の一覧 (/api/v0/models) での mid の読み込みの状態 ("loaded" / "not-loaded" 等。取れなければ None) と一覧。"""
        try:
            rows, kind = _llm_pick().server_models(base, timeout=5)
        except Exception:  # noqa: BLE001
            return None, None
        if kind != "v0":
            return None, None
        return next((r.get("state") for r in rows if isinstance(r, dict) and r.get("id") == mid), None), rows

    @staticmethod
    def _warm_up(base, best, rows=None, log=print):
        """★ 2026-10-10 読み込まれていないモデルを、試合の前に読み込ませる (1 字だけ書かせる。LM Studio は頼まれた時に読み込む)。
        最初の返事の時に読み込みを待つと、締め切り (LLM_TIMEOUT_S) に間に合わず繋ぎの一言になるため。
        ★ 2026-10-10 読み込みの頼みが時間切れなら (裏で読み込み中)、替える前にもう WARMUP_EXTRA_S 秒、読み込み済みになるのを待つ。
        それでも読み込めなければ、rows (自動で選んだ時の一覧) の読み込み済みの物に替える。替えるのも llm_pick の決まり
        (道具を使えるモデルが一覧にあれば、道具を使える物だけ。以前は道具を使えない google/gemma-2-9b に替わることがあった)。
        指定のモデル (rows=None) は替えない。替えられない・指定のモデルを読み込めない時は RuntimeError (試合を始めない)。"""
        mid, t0, wait = best["id"], time.monotonic(), LocalRealtime.WARMUP_S
        log(f"[local] {mid} はまだ読み込まれていないので、試合の前に読み込ませます (最大 {wait:.0f} 秒)")
        try:
            _post(base + "/chat/completions",
                  json.dumps({"model": mid, "messages": [{"role": "user", "content": "はい"}], "max_tokens": 1,
                              "stream": False}).encode(), {"Content-Type": "application/json"}, timeout=wait)
            log(f"[local] {mid} を読み込みました ({time.monotonic() - t0:.0f} 秒)")
            return mid
        except Exception as e:  # noqa: BLE001
            err = e
            log(f"[local] ⚠ {mid} を読み込めませんでした ({time.monotonic() - t0:.0f} 秒): {str(e)[:160]}")
        state, fresh = LocalRealtime._state_of(base, mid)
        if state != "loaded" and _is_timeout(err) and LocalRealtime.WARMUP_EXTRA_S > 0:
            extra = LocalRealtime.WARMUP_EXTRA_S
            log(f"[local] {mid} は LM Studio が裏で読み込み中かもしれないので、替える前にもう {extra:.0f} 秒待ちます")
            end = time.monotonic() + extra
            while state != "loaded" and time.monotonic() < end:
                time.sleep(min(2.0, max(0.05, end - time.monotonic())))
                state, f2 = LocalRealtime._state_of(base, mid)
                fresh = f2 or fresh
        if state == "loaded":
            log(f"[local] {mid} は読み込み済みになりました ({time.monotonic() - t0:.0f} 秒)")
            return mid
        if rows:
            alt, why = _llm_pick().loaded_alternative(fresh or rows, exclude=mid)
            if alt is not None:
                log(f"[local] ⚠ 代わりに、読み込み済みの {alt['id']} を使います ({why})")
                return alt["id"]
            raise RuntimeError(f"部長の頭のモデル {mid} を読み込めず、代わりもありません ({why})。LM Studio で読み込んでから"
                               f"始め直してください: {str(err)[:120]}")
        raise RuntimeError(f"指定の部長の頭のモデル {mid} を読み込めません。LM Studio で読み込んでから始め直してください: "
                           f"{str(err)[:120]}")

    @staticmethod
    def _tools_supported(llm_url, log=print):
        """道具 (関数) を渡してよいサーバーか。llama-cpp-python のサーバー (owned_by "me") は Qwen の道具の書式を扱えず、
        道具を渡すと「 Vinyl, {"name": …}」「eah,」のようなごみ混じりの返事になる (2026-10-08 自作PC)。その時は渡さない
        (部長の移動は ai_boss.py の自動の追従・よける動きで足りる)。AI_BOSS_LLM_TOOLS=0/1 で上書き。"""
        import os  # noqa: PLC0415
        v = os.environ.get("AI_BOSS_LLM_TOOLS", "").strip()
        if v in ("0", "1"):
            return v == "1"
        try:
            rows = json.loads(urllib.request.urlopen(llm_url.rstrip("/") + "/models", timeout=5).read()).get("data", [])
            if rows and all(r.get("owned_by") == "me" for r in rows):
                log("[local] llama-cpp-python のサーバーなので、道具 (歩く・身振り) は渡しません")
                return False
        except Exception:  # noqa: BLE001
            pass
        return True

    def __init__(self, llm_url="http://127.0.0.1:1234/v1", llm_model="auto",
                 stt_url="http://127.0.0.1:8771", tts_url="http://127.0.0.1:50021", speaker=13,
                 speed=1.1, vad_rms=300.0, log=print):
        self.llm_url = llm_url.rstrip("/")
        self.llm_model = self.resolve_model(self.llm_url, llm_model, log)
        self.send_tools = self._tools_supported(self.llm_url, log)
        self.stt_url, self.tts_url = stt_url.rstrip("/"), tts_url.rstrip("/")
        self.speaker, self.speed, self.vad_rms = int(speaker), float(speed), float(vad_rms)
        self.log = log
        self.q = asyncio.Queue()
        self.instructions = ""
        self.tools = []
        self.silence_ms = 900
        self.prefix_ms = 300
        self.history = []                 # chat の messages (system は毎回つける)
        self._buf = bytearray()           # 話している最中の声
        self._pre = bytearray()           # 話し始める前の 300ms
        self._speaking = False
        self._loud_run = 0
        self._quiet_ms = 0
        self._stt_tasks = set()
        self._closed = False
        # ★ 2026-10-10 返事 (LLM の返事・決まった台詞) は同時に 1 つだけ。以前は _busy を LLM の返事だけが見ていて、
        #   Boss の見張りが response_active を下ろした後の決まった台詞 (speak_exact) が、まだ作っている返事の声と重なり得た。
        #   LLM の返事は前の返事の最中なら断る (Realtime と同じ)。決まった台詞は前の返事が終わるのを待ってから言う
        self._turn = asyncio.Lock()
        self._exact_waiting = 0
        self._pre_pcm = {}                # ★ 2026-10-14 先に作っておいた台詞の音 (pregenerate_text。speak_exact が使う)
        self.stats = {"llm_s": [], "tts_s": [], "stt_s": []}

    # ── Boss から見た ws の形 ─────────────────────────────────────────
    async def send(self, raw):
        m = json.loads(raw) if isinstance(raw, str) else raw
        tp = m.get("type")
        if tp == "session.update":
            s = m.get("session", {})
            self.instructions = s.get("instructions", self.instructions)
            self.tools = [{"type": "function", "function": {
                "name": t["name"], "description": t.get("description", ""), "parameters": t.get("parameters", {})}}
                for t in s.get("tools", [])]
            td = ((s.get("audio") or {}).get("input") or {}).get("turn_detection") or {}
            self.silence_ms = int(td.get("silence_duration_ms", self.silence_ms))
            self.prefix_ms = int(td.get("prefix_padding_ms", self.prefix_ms))
        elif tp == "input_audio_buffer.append":
            self._feed(base64.b64decode(m["audio"]))
        elif tp == "response.create":
            asyncio.ensure_future(self._respond(m.get("response") or {}, m.get("event_id")))
        elif tp == "conversation.item.create":
            it = m.get("item") or {}
            if it.get("type") == "function_call_output":
                self.history.append({"role": "tool", "tool_call_id": it.get("call_id"), "content": str(it.get("output"))})

    def __aiter__(self):
        return self

    async def __anext__(self):
        if self._closed and self.q.empty():
            raise StopAsyncIteration
        item = await self.q.get()
        if item is None:
            raise StopAsyncIteration
        return item

    async def close(self):
        self._closed = True
        self.q.put_nowait(None)

    def _emit(self, ev):
        self.q.put_nowait(json.dumps(ev, ensure_ascii=False))

    @property
    def _busy(self):
        """返事を作っている・言っている最中か (決まった台詞の順番待ちも含む)。"""
        return self._turn.locked() or self._exact_waiting > 0

    def _new_response(self, metadata=None):
        """★ 2026-10-10 1 つの返事の始まり: response.created (id と頼みの metadata) を出す。Boss は返事の頼みの番号
        (metadata.boss_seq) と id を結び、途中の話題をその返事にだけ数える。見張りの時計もここで進む。"""
        rid = "resp_" + uuid.uuid4().hex[:12]
        md = dict(metadata or {})
        self._emit({"type": "response.created", "response": {"id": rid, "status": "in_progress", "metadata": md}})
        return rid, md

    # ── 耳: 音量で区切る ─────────────────────────────────────────────
    def _feed(self, pcm):
        a = np.frombuffer(pcm, dtype="<i2").astype(np.float32)
        loud = a.size > 0 and float(np.sqrt(np.mean(a * a))) > self.vad_rms
        ms = len(pcm) / 2 / SR * 1000
        if not self._speaking:
            self._pre += pcm
            keep = int(SR * 2 * self.prefix_ms / 1000)
            if len(self._pre) > keep:
                del self._pre[:len(self._pre) - keep]
            self._loud_run = self._loud_run + 1 if loud else 0
            if self._loud_run >= 3:                       # 60ms 続いたら話し始め
                self._speaking, self._quiet_ms = True, 0
                self._buf = bytearray(self._pre)
                self._emit({"type": "input_audio_buffer.speech_started"})
            return
        self._buf += pcm
        self._quiet_ms = 0 if loud else self._quiet_ms + ms
        if self._quiet_ms >= self.silence_ms or len(self._buf) > SR * 2 * 40:
            pcm_all, self._buf, self._pre = bytes(self._buf), bytearray(), bytearray()
            self._speaking, self._loud_run = False, 0
            item_id = "item_" + uuid.uuid4().hex[:12]
            self._emit({"type": "input_audio_buffer.committed", "item_id": item_id})
            t = asyncio.ensure_future(self._transcribe(item_id, pcm_all))
            self._stt_tasks.add(t)
            t.add_done_callback(self._stt_tasks.discard)

    async def _transcribe(self, item_id, pcm):
        t0 = time.monotonic()
        try:
            raw = await asyncio.to_thread(_post, self.stt_url + "/transcribe", pcm, None, 60)
            text = (json.loads(raw).get("text") or "").strip()
        except Exception as e:  # noqa: BLE001
            self.log(f"[local] 文字起こし失敗: {e}")
            text = ""
        self.stats["stt_s"].append(time.monotonic() - t0)
        if text:
            self.history.append({"role": "user", "content": f"店長: {text}"})
        self._emit({"type": "conversation.item.input_audio_transcription.completed", "item_id": item_id,
                    "transcript": text})

    # ── 口: VOICEVOX ─────────────────────────────────────────────────
    def _tts_sync(self, text):
        q = urllib.parse.quote(text)
        query = json.loads(_post(f"{self.tts_url}/audio_query?text={q}&speaker={self.speaker}", b"", timeout=30))
        query.update(speedScale=self.speed, outputSamplingRate=SR, outputStereo=False,
                     prePhonemeLength=0.05, postPhonemeLength=0.1)
        wav = _post(f"{self.tts_url}/synthesis?speaker={self.speaker}", json.dumps(query).encode(),
                    {"Content-Type": "application/json"}, timeout=60)
        with wave.open(io.BytesIO(wav)) as w:
            return w.readframes(w.getnframes())

    async def _synth(self, text):
        """文を音にする (まだ流さない)。読まない文・失敗は b""。"""
        text = re.sub(r"[（(][^）)]*[）)]", "", text).strip()     # 括弧書きの動作の説明は読まない
        if not re.sub(r"[\s、。！？!?…・「」]", "", text):
            return b""
        t0 = time.monotonic()
        try:
            pcm = await asyncio.to_thread(self._tts_sync, text)
        except Exception as e:  # noqa: BLE001
            self.log(f"[local] 読み上げ失敗: {e}")
            return b""
        self.stats["tts_s"].append(time.monotonic() - t0)
        return pcm

    async def _speak(self, text):
        self._emit_pcm(await self._synth(text))

    def _emit_pcm(self, pcm, rid=None):
        step = SR * 2 // 10
        for i in range(0, len(pcm), step):
            self._emit({"type": "response.output_audio.delta", "delta": base64.b64encode(pcm[i:i + step]).decode(),
                        **({"response_id": rid} if rid else {})})

    EXACT_WAIT_S = LLM_TIMEOUT_S + 40.0   # 決まった台詞が前の返事の終わりを待つ上限 (生成の締め切り + 合成の待ち)

    async def speak_exact(self, line, metadata=None):
        """決まった台詞をそのまま言う (モデルを通さない)。
        ★ 2026-10-10 呼んだ側 (Boss.reply_when_quiet) が店長の話し出しで取り消されると、以前は合成の途中で止まり
        response.done が出ず (Boss の response_active が見張りの 30 秒まで立ったまま)、冒頭の 2 つ目の台詞も言わなかった。
        今は台詞を別の仕事として最後まで言い (呼んだ側の取り消しは届かない)、どんな終わり方でも response.done を必ず出す。"""
        job = asyncio.ensure_future(self._speak_exact_job(line, metadata))
        await asyncio.shield(job)

    async def _speak_exact_job(self, line, metadata=None):
        rid, md, status = None, dict(metadata or {}), "completed"
        self._exact_waiting += 1
        got = False
        try:
            try:                                            # 前の返事 (LLM) が終わるまで待つ (声を重ねない)
                await asyncio.wait_for(self._turn.acquire(), timeout=self.EXACT_WAIT_S)
                got = True
            except asyncio.TimeoutError:
                self.log(f"[local] 前の返事が {self.EXACT_WAIT_S:.0f} 秒終わらないので、決まった台詞「{line[:20]}」は言いません")
                status = "cancelled"
                return
            finally:
                self._exact_waiting -= 1
            rid, md = self._new_response(md)
            pre = self._pre_pcm.pop(line, None)             # 先に作っておいた音 (無い・失敗なら今作る)
            pcm = (await pre) if pre is not None else b""
            if not pcm:
                pcm = await self._synth(line)
            self._emit_pcm(pcm, rid)
            self.history.append({"role": "assistant", "content": line})
            self._emit({"type": "response.output_audio_transcript.done", "transcript": line, "response_id": rid})
        except BaseException as e:  # noqa: BLE001  # 取り消し・失敗でも response.done は出す
            status = "cancelled" if isinstance(e, asyncio.CancelledError) else "failed"
            if not isinstance(e, asyncio.CancelledError):
                self.log(f"[local] 決まった台詞を言う途中で失敗: {e}")
            raise
        finally:
            self._emit({"type": "response.done", "response": {"id": rid, "status": status, "metadata": md}})
            if got:
                self._turn.release()

    PRE_TIMEOUT_S = 8.0

    async def pregenerate_text(self, extra, assume_user="はい", timeout=PRE_TIMEOUT_S):
        """★ 2026-10-14 冒頭の本題を先に作っておく (ローカル版だけ)。以前は店長の「はい」を聞いてから本題を生成・合成し、
        店長の「はい」から部長の本題まで約 6 秒黙った (採点の AI は「冒頭 6 秒の沈黙」を店長の返事の遅さと見た)。
        2 つ目の台詞を言った直後に、店長が extra の前に assume_user と答えたものとして本題を作り、音も合成しておく。
        返すのは話す文 (作れなければ "")。会話の記録・返事の数は変えない (言う時に speak_exact が記録に足す)。
        道具は渡さない (本題で歩くのは、後の返事に任せる)。"""
        self._pre_pcm.clear()
        msgs = ([{"role": "system", "content": self.instructions + self.STYLE_NOTE}] + list(self.history)
                + [{"role": "user", "content": f"店長: {assume_user}"},
                   {"role": "user", "content": f"(進行の指示。店長の発言ではありません) {extra}"}])
        body = {"model": self.llm_model, "stream": True, "temperature": 0.7, "max_tokens": 200,
                "messages": msgs, "reasoning_effort": "none", "chat_template_kwargs": {"enable_thinking": False}}
        parts, stop = [], threading.Event()

        def on_delta(d):
            parts.append(((d.get("choices") or [{}])[0].get("delta") or {}).get("content") or "")
        t0 = time.monotonic()
        fut = asyncio.get_running_loop().run_in_executor(None, self._llm_stream, body, on_delta, timeout, stop)
        try:
            await asyncio.wait_for(asyncio.shield(fut), timeout=timeout)
        except asyncio.TimeoutError:
            stop.set()
            self.log(f"[local] 本題を先に作るのが {timeout:.0f} 秒で終わりませんでした (後でいつもどおり作ります)")
            return ""
        except asyncio.CancelledError:
            stop.set()
            raise
        except Exception as e:  # noqa: BLE001
            self.log(f"[local] 本題を先に作るのに失敗: {e} (後でいつもどおり作ります)")
            return ""
        raw = "".join(parts)
        raw = re.sub(r"<think>.*?(</think>|$)|<tool_call>.*?(</tool_call>|$)", "", raw, flags=re.S)
        san, out = {}, []
        for sent in self.SENT_END.findall(raw + "\n"):
            clean = re.sub(r"(?<![A-Za-z0-9_])[（(][^）)]*[）)]", "", sent)
            clean = self.JUNK.sub("", clean_reply_sentence(clean, san, None)).strip()
            if clean and re.sub(r"[\s、。！？!?…・「」]", "", clean) and self.JA.search(clean):
                out.append(clean)
            if len(out) >= self.MAX_SENTENCES:
                break
        text = "".join(out)
        if not text:
            self.log("[local] 本題を先に作りましたが、話せる文がありませんでした (後でいつもどおり作ります)")
            return ""
        self.log(f"[local] 本題を先に作りました ({time.monotonic() - t0:.1f} 秒): {text[:60]}")
        self._pre_pcm[text] = asyncio.ensure_future(self._synth(text))
        return text

    # ── 頭: LM Studio ────────────────────────────────────────────────
    _merge_system = False      # system の役を受け付けないモデル (gemma 等): 指示を最初の発言にまとめて送る

    @staticmethod
    def _fold_system(body):
        msgs = list(body.get("messages") or [])
        if not msgs or msgs[0].get("role") != "system":
            return body
        sysm, rest = msgs[0]["content"], msgs[1:]
        if rest and rest[0].get("role") == "user":
            rest = [{**rest[0], "content": f"{sysm}\n\n---\n{rest[0]['content']}"}] + rest[1:]
        else:
            rest = [{"role": "user", "content": sysm}] + rest
        return {**body, "messages": rest}

    def _llm_stream(self, body, on_delta, timeout=None, stop=None):
        """timeout = 接続・1 行ごとの読みの待ち (秒。最初の文字が来るまでの待ちにもなる)。stop (threading.Event) が
        立ったら読むのをやめて接続を閉じる (LM Studio もそこで生成をやめる)。"""
        timeout = max(1.0, float(timeout if timeout is not None else self.LLM_TIMEOUT_S))
        if self._merge_system:
            body = self._fold_system(body)
        req = urllib.request.Request(self.llm_url + "/chat/completions", data=json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json"})
        try:
            r = urllib.request.urlopen(req, timeout=timeout)
        except urllib.error.HTTPError as e:
            msg = ""
            try:
                msg = e.read().decode("utf-8", "replace")
            except Exception:  # noqa: BLE001
                pass
            if "insufficient system resources" in msg or "Failed to load model" in msg:
                raise RuntimeError(f"LM Studio がモデル {body.get('model')} を読み込めません (メモリ不足。LM Studio で今のモデルを"
                                   f"外すか、小さいモデルを使ってください): {msg[:160]}") from e
            # 役 (system) や会話の並びを受け付けないテンプレートのモデル (gemma 等) だけ、指示を最初の発言にまとめて送り直す
            if e.code != 400 or self._merge_system or not re.search(r"role|system|template|alternate", msg, re.I):
                raise RuntimeError(f"LM Studio の失敗 ({e.code}): {msg[:200]}") from e
            self.log("[local] このモデルは system の指示を受け付けないので、最初の発言にまとめて送ります")
            self._merge_system = True
            body = self._fold_system(body)
            r = urllib.request.urlopen(urllib.request.Request(self.llm_url + "/chat/completions",
                                       data=json.dumps(body).encode(), headers={"Content-Type": "application/json"}),
                                       timeout=timeout)
        with r:
            for line in r:
                if stop is not None and stop.is_set():
                    break
                line = line.decode("utf-8", "replace").strip()
                if not line.startswith("data:"):
                    continue
                data = line[5:].strip()
                if data == "[DONE]":
                    break
                try:
                    on_delta(json.loads(data))
                except json.JSONDecodeError:
                    continue

    # ローカルのモデルは部下相手でも「〜ましょうか」「〜ですね」と丁寧語になりがちなので、口調を念押しする
    STYLE_NOTE = ("\n\n# 口調 (必ず守る)\n相手は部下の店長。部長として、くだけた口調で話す (〜だね、〜かな、〜しよう、〜してくれる?)。"
                  "「です」「ます」「ましょう」は使わない。1 回の発言は 1〜2 文で短く (長くても 3 文)。\n"
                  "括弧書きの動作の説明 (例: (うなずく)) は書かない。動作は道具 (関数) で行う。\n"
                  "店長がまだ言っていない店の事情 (見え方・客の流れなど) を先回りして言わない。店長の説明を聞いてから反応する。\n"
                  # ★ 2026-10-10 道具の名前・JSON・中国語・店長の台詞を台詞に書いた (今日の試合)
                  "書くのは部長の今の 1 回分の台詞だけ。必ず日本語で話す (中国語・英語は使わない)。「店長:」のような名札や、"
                  "店長の返事は書かない。道具の名前 (walk_to 等) や {…} は台詞に書かない (歩く・身振りは道具を呼ぶだけ)。")

    async def _respond(self, resp, event_id=None):
        # ★ 2026-10-10 Realtime と同じく、返事は同時に 1 つだけ。前の返事が終わる前の response.create は断る
        #   (LM Studio が固まった時、150.68 の 2 つ目の頼みが重なって、それも 120 秒待って timed out だった)。
        #   決まった台詞 (speak_exact) を言っている・待っている間も断る。断りには頼みの event_id を付ける (Boss がどの頼みか分かる)
        if self._busy:
            self._emit({"type": "error", "error": {"code": "conversation_already_has_active_response",
                                                   "message": "local: 前の返事を作っている最中です",
                                                   **({"event_id": event_id} if event_id else {})}})
            return
        async with self._turn:
            rid, md = self._new_response(resp.get("metadata"))
            noted = {"done": False}
            try:
                await self._respond_one(resp, rid, md, noted)
            except Exception as e:  # noqa: BLE001  # どんな失敗でも response.done は出す (Boss の response_active を下ろす)
                self.log(f"[local] 返事を作る途中で失敗: {e}")
                if not noted["done"]:
                    self._note_llm_reply(True, f"失敗: {e}")
                self._emit({"type": "response.done", "response": {"id": rid, "status": "failed", "metadata": md}})

    def _note_llm_reply(self, failed, why=""):
        """★ 2026-10-10 LLM の返事 1 回の結果 (failed = 繋ぎの一言になった・作れなかった)。失敗が FAIL_STREAK 回続いた、
        または FAIL_MIN 回以上で LLM の返事の FAIL_RATIO 以上になったら、BOSS_FAILED_MARK の行を 1 回だけ出す
        (web_panel.py がそれを見て試合を止め、採点しない)。決まった台詞 (speak_exact) は数えない。"""
        try:                                              # (返事の途中で呼ぶので、ここでは決して例外を出さない)
            st = self.stats
            st["llm_replies"] = st.get("llm_replies", 0) + 1
            st["llm_failures"] = st.get("llm_failures", 0) + (1 if failed else 0)
            st["fail_streak"] = st.get("fail_streak", 0) + 1 if failed else 0
            n, nf, streak = st["llm_replies"], st["llm_failures"], st["fail_streak"]
            if self.boss_failed is None and (streak >= self.FAIL_STREAK
                                             or (nf >= self.FAIL_MIN and nf / n >= self.FAIL_RATIO)):
                self.boss_failed = (f"繋ぎの一言 (部長の頭の失敗) が {streak} 回続きました" if streak >= self.FAIL_STREAK
                                    else f"LLM の返事 {n} 回のうち {nf} 回が繋ぎの一言 (部長の頭の失敗) でした")
                st["boss_failed"] = self.boss_failed
                self.log(f"{self.BOSS_FAILED_MARK} {self.boss_failed} (最後: {why[:80]})。部長の頭 (LM Studio) を確かめて"
                         "ください。この試合は採点しません")
        except Exception as e:  # noqa: BLE001
            try:
                self.log(f"[local] 失敗の数え方の途中で失敗: {e}")
            except Exception:  # noqa: BLE001
                pass

    async def _respond_one(self, resp, rid=None, md=None, noted=None):
        deadline = time.monotonic() + self.LLM_TIMEOUT_S   # 生成の締め切り (STT 待ちも含む)
        if self._stt_tasks:                                # 直前の店長の言葉が文字になるのを待つ
            await asyncio.wait(list(self._stt_tasks), timeout=min(5, self.LLM_TIMEOUT_S / 4))
        # Realtime は応答ごとの指示 (response.instructions = 全体の指示 + 追加の指示) を使えるが、chat のモデルは
        #   最後が利用者の発言でないと何も返さないことがある (記録が部長の発言で終わっている時: 沈黙で一言・冒頭の本題)。
        #   追加の指示は、最後の発言として渡す。
        system, extra = self.instructions + self.STYLE_NOTE, ""
        ri = resp.get("instructions") or ""
        if ri:
            extra = ri[len(self.instructions):].strip() if ri.startswith(self.instructions) else ri
        msgs = [{"role": "system", "content": system}] + self.history
        if extra:
            msgs.append({"role": "user", "content": f"(進行の指示。店長の発言ではありません) {extra}"})
        elif not self.history or self.history[-1]["role"] != "user":
            msgs.append({"role": "user", "content": "(進行の指示) 店長は話し終えています。部長として自然に続けてください。"})
        # ★ LM Studio は chat_template_kwargs.enable_thinking を無視する。考える文 (reasoning_content) に毎回 5〜6 秒・
        #   300 語以上を使い、max_tokens を使い切ると話す文が空 = 部長が黙る (2026-10-08 20261008_141603: 45 秒の沈黙)。
        #   reasoning_effort "none" だけが効く (返事 0.35 秒)
        body = {"model": self.llm_model, "stream": True, "temperature": 0.7, "max_tokens": 200,
                "messages": msgs, "reasoning_effort": "none",
                "chat_template_kwargs": {"enable_thinking": False}}
        if self.tools and self.send_tools and resp.get("tool_choice") != "none":
            body["tools"] = self.tools
        loop = asyncio.get_running_loop()
        t0 = time.monotonic()
        text, pending, calls, first = "", "", {}, None
        in_think = False
        tool_buf, text_calls = [], []
        # ★ 2026-10-10 以前は文ができるたびに読み上げて流していたので、次の文の生成・合成が遅れると 1 つの返事の
        #   途中に 12 秒の間が空いた (213.1〜217.5 に 1 文目、残りは 229.4〜237.5。275.7→283.9 も)。店長はその間を
        #   「部長が話し終えた」と取って話し出す。文ができたらすぐ合成を始め (生成と並行)、流すのは全部の文が揃ってから
        #   一気に (= 1 つの返事の音は途切れない)。返事は 3 文までで、Mac の LM Studio なら全文 2〜5 秒
        synth = []                                         # 文ごとの合成 (順番どおり)
        spoken = {"n": 0, "cut": False}
        stop = threading.Event()

        # ★ 2026-10-10 返事の掃除の状態 (道具の名前・JSON・中国語・店長の台詞を読まない。clean_reply_sentence)。
        #   書かれた道具の呼び出しは、道具を渡した返事の時だけ本当に呼ぶ
        san = {}
        tool_specs = ({t["function"]["name"]: t["function"].get("parameters") or {} for t in self.tools}
                      if self.tools and resp.get("tool_choice") != "none" else None)
        fb = {"used": False}

        def say(sent):                                     # 話す文を順番待ちに入れる (MAX_SENTENCES まで)
            nonlocal text
            # 括弧書きの動作の説明は読まない (道具の名前のすぐ後の「(place=…)」は道具の引数なので、掃除の方で読む)
            clean = re.sub(r"(?<![A-Za-z0-9_])[（(][^）)]*[）)]", "", sent)
            clean = clean_reply_sentence(clean, san, tool_specs)
            clean = self.JUNK.sub("", clean)               # 絵文字・♡・波線は読まない (小さいモデルが付ける)
            if spoken["cut"] or not re.sub(r"[\s、。！？!?…・「」]", "", clean) or not self.JA.search(clean):
                return                                     # 日本語の無い文 (「 }()」「mát」等のごみ) も読まない
            clean = clean.strip()
            text += clean
            synth.append(asyncio.ensure_future(self._synth(clean)))
            spoken["n"] += 1
            if spoken["n"] >= self.MAX_SENTENCES:
                spoken["cut"] = True

        async def run_stream(b):
            """1 回分の生成を受け取り、文ごとに say() へ。道具の呼び出しは calls に足す。"""
            nonlocal pending, first, in_think
            pending, in_think = "", False
            deltas = asyncio.Queue()
            left = deadline - time.monotonic()
            if left <= 0.5:
                timed["out"] = True
                return
            fut = loop.run_in_executor(None, self._llm_stream, b,
                                       lambda d: loop.call_soon_threadsafe(deltas.put_nowait, d), left, stop)
            def _ended(f):
                if not f.cancelled():
                    f.exception()                          # 締め切りで見捨てた後の失敗も「受け取った」ことにする (警告を出さない)
                loop.call_soon_threadsafe(deltas.put_nowait, None)
            fut.add_done_callback(_ended)
            while True:
                try:
                    d = await asyncio.wait_for(deltas.get(), timeout=max(0.05, deadline - time.monotonic()))
                except asyncio.TimeoutError:               # 締め切り: 読むのをやめる (読み手のスレッドは stop で抜ける)
                    stop.set()
                    timed["out"] = True
                    self.log(f"[local] LM Studio が {self.LLM_TIMEOUT_S:.0f} 秒以内に返事を書き終えませんでした (ここまでの文で返事)")
                    break
                if d is None:
                    break
                ch = (d.get("choices") or [{}])[0].get("delta") or {}
                for tc in ch.get("tool_calls") or []:
                    c = calls.setdefault(tc.get("index", 0), {"id": tc.get("id") or "call_" + uuid.uuid4().hex[:10],
                                                              "name": "", "arguments": ""})
                    f = tc.get("function") or {}
                    c["name"] += f.get("name") or ""
                    c["arguments"] += f.get("arguments") or ""
                piece = ch.get("content") or ""
                if not piece:
                    continue
                if first is None:
                    first = time.monotonic() - t0
                # 考えている途中の文 (<think>…</think>) と、文字で書かれた道具の呼び出し (<tool_call>{…}</tool_call>。
                #   llama-cpp-python 等で Qwen が書く) は話さない。道具の呼び出しは後で calls に入れる
                pending += piece
                while True:
                    if in_think:
                        end = "</tool_call>" if in_think == "tool" else "</think>"
                        j = pending.find(end)
                        if j < 0:
                            if in_think == "tool":
                                tool_buf.append(pending[:-12] if len(pending) > 12 else "")
                                pending = pending[-12:] if len(pending) > 12 else pending
                            else:
                                pending = pending[-8:]
                            break
                        if in_think == "tool":
                            tool_buf.append(pending[:j])
                            text_calls.append("".join(tool_buf))
                            tool_buf.clear()
                        pending, in_think = pending[j + len(end):], False
                        continue
                    jt, jc = pending.find("<think>"), pending.find("<tool_call>")
                    cand = [(j, k) for j, k in ((jt, "think"), (jc, "tool")) if j >= 0]
                    if cand:
                        j, kind = min(cand)
                        head = pending[:j]
                        pending = pending[j + (7 if kind == "think" else 11):]
                        in_think = True if kind == "think" else "tool"
                        for s in self.SENT_END.findall(head):
                            say(s)
                        continue
                    break
                if in_think:
                    continue
                while True:
                    mm = self.SENT_END.match(pending)
                    if not mm:
                        break
                    s = mm.group(1)
                    pending = pending[len(s):]
                    say(s)
            if fut.done():
                try:
                    fut.result()
                except Exception as e:  # noqa: BLE001
                    # error は Boss に送らない (送ると response_active が下りて、繋ぎの一言を流す前に沈黙の一言が重なる)
                    self.log(f"[local] LM Studio の失敗: {e}")
                    timed["err"] = str(e)
            if pending.strip() and not in_think and not timed["out"]:   # 締め切りで切れた書きかけの文は読まない
                say(pending)

        def take_text_calls():
            for name, args in san.get("calls") or []:      # ★ 2026-10-10 台詞の中に書かれた道具 (「[walk_to]{…}」等)
                if all(c["name"] != name for c in calls.values()):
                    calls[len(calls)] = {"id": "call_" + uuid.uuid4().hex[:10], "name": name,
                                         "arguments": json.dumps(args, ensure_ascii=False)}
                    self.log(f"[local] 台詞の中に書かれた道具を呼びます: {name} {args}")
            if san.get("calls"):
                san["calls"] = []
            for raw in text_calls:
                try:
                    j = json.loads(raw.strip())
                    args = j.get("arguments", j.get("parameters", {}))
                    calls[len(calls)] = {"id": "call_" + uuid.uuid4().hex[:10], "name": j.get("name", ""),
                                         "arguments": json.dumps(args, ensure_ascii=False) if not isinstance(args, str) else args}
                except Exception:  # noqa: BLE001
                    self.log(f"[local] 文字で書かれた道具の呼び出しを読めませんでした: {raw[:80]}")
            text_calls.clear()

        timed = {"out": False, "err": ""}
        await run_stream(body)
        take_text_calls()
        if calls and not text.strip() and "tools" in body and not timed["out"]:
            # ★ 小さいモデル (Mac の qwen2.5-7b 等) は道具を渡すと道具の呼び出しだけ返し、話す文が空か「 }()」のような
            #   ごみになる (2026-10-08)。道具の呼び出しは生かしたまま、道具なしでもう一度頼んで話す文を作る
            self.log("[local] 道具の呼び出しだけで話す文が無かったので、道具なしでもう一度頼みます")
            await run_stream({k: v for k, v in body.items() if k != "tools"})
            take_text_calls()
        stop.set()
        if san.get("dropped"):
            dropped = " | ".join(d for d in san["dropped"] if d)
            self.log(f"[local] 部長の返事から読まない部分を外しました: {dropped[:160]}")
            self.stats.setdefault("sanitized", []).append(dropped[:200])
        self.stats["llm_s"].append(first if first is not None else time.monotonic() - t0)
        why = ""
        if not text.strip() and not calls:
            # ★ 2026-10-10 固まった・失敗した・空だった: 黙らずに短い繋ぎの一言 (店長に話を振る)
            why = "締め切り" if timed["out"] else ("失敗: " + timed["err"][:80]) if timed["err"] else "空の返事"
            self.log(f"[local] 部長の返事が作れませんでした ({why}、{time.monotonic() - t0:.1f} 秒)。繋ぎの一言を言います")
            self.stats.setdefault("fallback", []).append(round(time.monotonic() - t0, 1))
            spoken["cut"] = False
            san.clear()
            fb["used"] = True
            say(random.choice(self.FALLBACK_LINES))
        if noted is not None:
            noted["done"] = True
        self._note_llm_reply(fb["used"], why)              # ★ 2026-10-10 失敗が続けば「部長の失敗」(試合を止める・採点しない)
        # ★ 2026-10-10 生成が終わった知らせ (Boss の見張りの時計を進める。この後は合成の残りを待って流すだけ)。
        #   以前は返事の音が全部揃うまで何も出さず、生成 (最大 LLM_TIMEOUT_S) + 合成が見張りの 30 秒を越えると、
        #   見張りが「届かない」と下ろして話題を「言えなかった」と書いた後に、その返事が鳴った
        self._emit({"type": "response.local_progress", "response_id": rid, "stage": "llm_done",
                    "llm_s": round(time.monotonic() - t0, 2), "sentences": len(synth)})
        pcms = [await f for f in synth]                    # 全部の文の音が揃ってから、続けて流す
        for pcm in pcms:
            self._emit_pcm(pcm, rid)
        text = text.strip()
        msg = {"role": "assistant", "content": text}
        if calls:
            msg["tool_calls"] = [{"id": c["id"], "type": "function",
                                  "function": {"name": c["name"], "arguments": c["arguments"] or "{}"}}
                                 for c in calls.values()]
        if text or calls:
            self.history.append(msg)
        else:
            self.log(f"[local] 部長の返事が空でした ({time.monotonic() - t0:.1f} 秒)")
        if text:
            # ★ 2026-10-10 local_fallback: 繋ぎの一言 (LLM の返事ではない)。Boss は途中の話題を「出した」と記録しない
            self._emit({"type": "response.output_audio_transcript.done", "transcript": text, "response_id": rid,
                        **({"local_fallback": True} if fb["used"] else {})})
        for c in calls.values():
            self._emit({"type": "response.function_call_arguments.done", "name": c["name"], "response_id": rid,
                        "arguments": c["arguments"] or "{}", "call_id": c["id"]})
        self._emit({"type": "response.done", "response": {"id": rid, "status": "completed", "metadata": md or {}}})
