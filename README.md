# AI 部長テスター (DSLC8 練習用の相手役)

> **English summary:** A practice partner for the Dialogue System Live Competition 8 (DSLC8). An LLM plays the
> "area manager (部長)" in the MuJoCo store simulator, talks to your robot-store-manager program by voice for 5 minutes,
> walks and gestures through the simulator's boss-avatar port, and records/measures every match. It is a testing tool, not part of a competition entry.

対話システムライブコンペティション8 (DSLC8) の課題「ロボットの店長が、本社の部長を説得する」を練習するために作った、
**部長役を AI が演じる試験の道具**です。ロボット (店長) 側のプログラムを、人に部長役を頼まずに何度でも試せます。
本番の競技では使いません。ロボット側のプログラムとは別のフォルダ・別のプロセスで動き、ロボット側のコードには触れません。

![シミュレータでの練習試合の画面](docs/images/match_screen.jpg)

*練習試合の画面 (2026年10月8日、このときの部長は OpenAI 構成)。左: 店の全体、右: 店長の目・部長の目・上から、下: 会話。*
*A practice match in the simulator: whole store (left), robot / boss views and top view (right), live transcript (bottom).*

> **大会の物について:** シミュレータ・店の配置・部長の人形は大会の運営の配布物で、このリポジトリには含まれません (店の地点の座標だけ、配置に合わせた値をコードに持っています)。評価項目と冒頭の台詞は公式の文ではなく、このリポジトリの作者による言い換えです。
> *Not official: the simulator, store layout and boss avatar are distributed by the DSLC8 organizers and are not included here; the evaluation items and opening lines in this repository are our own paraphrases, not the official wording.*

## できること / What it does

> One-line: plays the boss by voice and body in the simulator, runs matches back-to-back, and records and scores them.

- **部長を演じる**: 声で話す (聞く → 考える → 話す)、シミュレータの部長の人形を歩かせる・店長の方を向かせる・身振り
  (うなずく・考え込む・両手を広げる・手を振る) をさせる。店長が歩き出せばついて行く。冒頭のあいさつは決まった 2 つの台詞を言う (大会の台本と同じ意味の、このリポジトリの言い回し)。
- **部長のバリエーション**: 性格 12 種類 × この回の状況 (事情・途中の話題・締め方・その日の調子) の組み合わせで、毎回違う部長になる (下の「数え方」)。
- **操作画面** (ブラウザ、`web_panel.py` + `panel.html`): 性格を選んで開始、5 分のタイマー、ロボット側の起動と停止、記録の一覧と再生。
- **続けて回す** (`run_series.py`): 何試合も自動で回す。A/B (ロボット側の環境変数を試合ごとに切り替え) もできる。
- **記録**: 試合ごとに会話 (経過時間つき)・二人の位置 (0.2 秒ごと)・両方の声の録音・設定・ロボット側の版を 1 つのフォルダに残す。録画 (いろいろな視点) もできる。
- **計測と比較** (`analyze_run.py`・`compare_runs.py`): 返事までの時間・沈黙・割り込み・距離などを記録から機械的に測る。版ごと・部長のタイプごとに比べる。
- **AI 採点 (任意)**: 評価項目に沿って LLM に 5 段階で付けさせる目安 (OpenAI、または LM Studio の「模擬採点」`mock_score.py`)。人の審査の代わりではない。
- **料金の守り**: 部長が知らないうちに OpenAI で動いていたら止める、採点の前に見積もりを出す、など (`api_cost.py`)。

![操作画面](docs/images/panel.png)

*操作画面 (`web_panel.py`)。性格を選んで「試合スタート」を押すと、5 分の試合が始まり、終わると記録・分析まで進みます。*
*Control panel: pick a personality, press start; the match runs for 5 minutes and is recorded and analysed.*

![記録から描いた試合の上面図](docs/images/match_topview.jpg)

*記録 (0.2 秒ごとの位置) から描いた試合の上面図 (2026年10月14日、2分1秒の時点)。緑＝店長、青＝部長、扇形＝店長のカメラの視野、線＝直前 8 秒の道すじ。この図を描くスクリプトはこのリポジトリには含まれません。*
*Top view drawn from a match record (positions every 0.2 s). Green: robot manager, blue: AI boss, fan: robot camera field of view. The drawing script is not part of this repository.*

## 構成 / Architecture

> One-line: the simulator and your robot program run as usual; this tool drives the boss avatar and swaps the robot's audio to the AI boss.

![構成図](docs/images/architecture.png)

<details><summary>文字の構成図 (ポートと端末の番号つき)</summary>

```
 ┌──────────── Linux の PC (Ubuntu + PipeWire、GPU 推奨) ─────────────────────────────────────────┐
 │                                                                                                  │
 │  [ターミナル1・2] 主催者のシミュレータ (MuJoCo、別に入手)                                         │
 │        ▲ UDP 5572: 部長の人形を動かす (歩く・向く・身振り・止まる)   ← AI 部長だけが使う            │
 │        │ ZMQ 5560/5564: 店長と部長の位置 (読むだけ)  ZMQ 5555: 店長の一人称カメラ (録画だけ)        │
 │        │                                                                                         │
 │  [ターミナル4] AI 部長テスター (このリポジトリ)                                                    │
 │     web_panel.py ── 操作画面 http://localhost:8765/                                               │
 │       └ ai_boss.py ── 部長の頭・耳・声                                                             │
 │            ├ ローカル構成: local_realtime.py → LLM (LM Studio / llama.cpp, :1234)                  │
 │            │                                  耳 faster-whisper (local/stt_server.py, :8771)       │
 │            │                                  声 VOICEVOX エンジン (:50021)                        │
 │            └ OpenAI 構成: OpenAI Realtime API (料金がかかる)                                       │
 │       └ video_recorder.py / analyze_run.py / compare_runs.py ── 録画・計測・比較                   │
 │        │                                                                                         │
 │        │ 音声: PipeWire の仮想デバイス (setup_audio.sh)                                           │
 │        │   部長の声 → ai_boss_mic (ロボットのマイク)   ロボットの声 → robot_to_ai_boss (部長の耳)   │
 │        ▼                                                                                         │
 │  [ターミナル3] ロボット (店長) 側の対話プログラム (各チームの物。このリポジトリには入っていない)       │
 └──────────────────────────────────────────────────────────────────────────────────────────────────┘
        ▲ ssh (任意): Mac から操作画面を開き、声を聞き、記録を取ってくる (terminal4_mac.sh)
```

</details>

## 必要なもの / Requirements

> One-line: the official DSLC8 simulator (not included), a robot program that uses the default audio device, Linux + PipeWire, Python 3.

| 物 | 用途 | 備考 |
|---|---|---|
| **主催者のシミュレータ** (DSLC8 の参加者向け配布物) | 店・ロボット・部長の人形 | **このリポジトリには入っていません。別に入手が必要です。** 部長の人形の操作口 (UDP 5572) と位置の配信 (ZMQ 5560/5564) を使います |
| ロボット (店長) 側の対話プログラム | 試される側 | 各チームの物。入っていません。下の「ロボット側との接続」 |
| Linux (Ubuntu で確認) + PipeWire (`pactl`・`parec`) | 音声のつなぎ替え | Windows の WSL でも動かした (`local/own_pulse.sh`) |
| Python 3.10 以上 + `requirements.txt` | 本体 | 録画をしないなら mujoco などは不要 |
| (ローカル構成) LM Studio か llama.cpp、faster-whisper、VOICEVOX エンジン | 部長の頭・耳・声 | NVIDIA GPU 推奨。開発時は Qwen3.5-35B-A3B (LM Studio)・faster-whisper large-v3-turbo・VOICEVOX (CPU 版、Docker) |
| (OpenAI 構成) OpenAI の API キー | 部長の頭・耳・声、AI 採点、改善依頼書 | **料金がかかります** |
| (任意) Mac | 離れた所から操作・声を聞く | `terminal4_mac.sh`。`sounddevice` が要る |

## 置き場所と設定

```bash
git clone <このリポジトリ> ~/dslc8/ai_boss_tester        # スクリプトの一部はこの場所を前提にしています
cd ~/dslc8/ai_boss_tester
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
cp ai_boss.env.example ai_boss.env                          # 使う行の # を外して値を書く (ai_boss.env は公開しない)
set -a && . ./ai_boss.env && set +a
```

主な設定 (全部 `ai_boss.env.example` にあります):

- `T3_DIR`: ロボット側のリポジトリ (既定 `~/dslc8/robot`)。録画の店のモデル (シミュレータの XML)、什器を避ける道の計算
  (`src/mjlab_ctrl/mjlab_move.py`、無ければ部長は一直線に歩く)、OpenAI のキー (`configs/config.yaml` の `openai.api_key`) をここから読みます。
- `AI_BOSS_PY`: 操作画面を動かす Python (既定 `~/dslc8/robot/.venv/bin/python`。上で作った `.venv/bin/python` を指定するとよい)。
- `AI_BOSS_ENGINE`: `local` か `openai`。**必ず指定します** (`ai_boss.py` は指定が無いと起動しません。`terminal4.sh` は、指定が無くてもローカルの部品があれば `local` にします)。
- `AI_BOSS_REMOTE`: Mac から使う時の、Linux の PC (`user@host`)。

## 起動のしかた / How to run

> One-line: start the simulator and your robot program, then `AI_BOSS_ENGINE=local bash terminal4.sh` and open http://localhost:8765/.

### ローカル構成 (OpenAI 不要・API 代なし)

1. 部品を用意する (一度だけ):
   - 頭: LM Studio と `lms` コマンド (`~/.lmstudio/bin/lms`)。道具 (関数呼び出し) を使えるモデルを入れる。
     モデルは `AI_BOSS_LLM_MODEL` で指定するか、`llm_pick.py` の優先の順 (`AI_BOSS_LLM_PREFER`、既定 qwen3.5 → qwen2.5-7b-instruct …) で選ばれます。
     LM Studio が無ければ `~/ai_boss_local/models/*.gguf` を llama.cpp の `llama-server` で動かします。
   - 耳: `python3 -m venv ~/ai_boss_local/stt-venv && ~/ai_boss_local/stt-venv/bin/pip install faster-whisper`
   - 声: Docker があれば `local/start_local.sh` が `voicevox/voicevox_engine:cpu-latest` を起動します (無ければ `~/ai_boss_local/voicevox` に置いた VOICEVOX エンジン)。
2. シミュレータ (ターミナル1・2) とロボット側 (ターミナル3) をいつもどおり起動する。
3. 操作画面を起動する:
   ```bash
   AI_BOSS_ENGINE=local bash terminal4.sh       # local/start_local.sh が頭・耳・声を起動・確認してから操作画面を開く
   ```
   ブラウザで http://localhost:8765/ を開き、性格を選んで「開始」。部長の最初の一言から 5 分で止まります。Ctrl-C で終了 (音声は元に戻ります)。
4. 練習モード (採点しない・記録は `runs_practice/`): `AI_BOSS_PRACTICE=1 AI_BOSS_ENGINE=local ... python -u web_panel.py --port 8766`。
5. 続けて回す: `python3 run_series.py --panel http://127.0.0.1:8765 standard stubborn --repeat 2`
   (部長が OpenAI で動いていたら止まります。`--expect-boss-model <名前>` でモデルの名前も確かめられます)。

注意: Windows の WSL で Windows 側の LM Studio を使う時、`local/start_local.sh` は GPU を空けるために
**その LM Studio に読み込まれているモデルを全部外します** (`lms unload --all`)。他の人と共用の LM Studio では使わないでください
(頭を別の PC にした時の取り外しだけは `AI_BOSS_UNLOAD_WIN_LMS=0` で止められます)。

### OpenAI 構成 (料金がかかる)

```bash
AI_BOSS_ENGINE=openai bash terminal4.sh
```

- 部長は OpenAI Realtime API (`gpt-realtime-2.1`、声 `ash`) で話します。キーは `$T3_DIR/configs/config.yaml` の `openai.api_key`、無ければ `OPENAI_API_KEY`。
- AI 採点 (`analyze_run.py`、既定 `gpt-5.5`) と改善依頼書 (`improve_request.py`) も OpenAI を使います。改善依頼書は送る前に見積もりを出し、
  `--yes` か確認で y と答えた時だけ送ります。採点をしないなら `analyze_run.py --metrics-only` (OpenAI を使わない)。
- 開発時の目安: 部長を OpenAI にすると部長の分だけで 1 試合 約 0.3〜0.5 ドルでした (2026年10月の実測。料金は変わります)。

### Mac から使う (任意)

```bash
AI_BOSS_REMOTE=user@host bash terminal4_mac.sh      # Linux の PC で操作画面を起動し、この Mac のブラウザで開く。声は Mac から鳴る
```

`AI_BOSS_BRAIN=mac` / `mac_llm` で、頭 (と耳・声) をこの Mac の LM Studio に任せることもできます (`local/start_mac_brain.sh`)。
`listen_mac.sh` (声だけ聞く)・`tunnel_mac.sh` (画面の転送だけ)・`fetch_runs_mac.sh` (記録を取ってくる) も `AI_BOSS_REMOTE` を使います。

## ロボット側との接続 / Connecting your robot

> One-line: no code changes on the robot side; your program only needs to use the system default mic/speaker (or the PipeWire targets).

- **主催者のシミュレータが別途必要です。** 部長の人形を動かすのは、シミュレータの部長操作口 (UDP 5572) です。AI 部長はシミュレータの位置の配信
  (ZMQ 5560 / 5564) を読むだけで、ロボット側の接続には触れません。
- **音声だけでつながります。** 部長の回の間だけ、PC の既定のマイク・スピーカーを仮想デバイス (`ai_boss_mic` / `robot_to_ai_boss`) に
  切り替えます (`setup_audio.sh`)。ロボット側のプログラムが既定の音声デバイスを使っていれば、起動済みでもそのままつながります。
  回が終わると元に戻ります。
- 操作画面からロボット側を起動・停止する機能は、開発したチームの置き方 (`$T3_DIR/.venv/bin/python src/mjlab_ctrl/voice_dialogue.py`) を
  前提にしています。違う置き方なら、ロボット側は手で起動してください (`run_terminal3.sh` は仮想デバイスを直接指定して起動する例)。
- 記録 (`meta.json`) には、ロボット側の版 (ブランチ・コミット・主なファイルの md5) を残します。ロボット側の設定ファイル
  (`configs/config.yaml`) は API キーを含むので、中身は複製しません (md5 と `realtime_model:` の値だけ読みます)。

## 部長のバリエーションの数え方 / Counting boss variations

> One-line: 12 personalities × 12 motives × C(24,3)=2,024 topic sets × 8 endings × 6 moods = 13,989,888 combinations.

| 決めること | 種類 | 選び方 | ファイル |
|---|---|---|---|
| 性格 | 12 | 人が選ぶ | `styles.json` |
| 部長の事情 (案の根拠) | 12 | 試合ごとにランダム | `scenarios.json` の `angle` |
| 途中で出す話題 | 24 から 3 つ = 2,024 通り | ランダム (出す時刻も範囲の中でランダム、40 秒以上あける) | `topics` (`AI_BOSS_TOPICS` で数を変更) |
| 締め方 | 8 | ランダム | `ending` |
| その日の調子 | 6 | ランダム | `mood` |

![性格ごとの振る舞いの違い](docs/images/personas.png)

*性格による振る舞いの違い (4 種類の例)。各軸は、研究室のローカル LLM (Qwen3.5-35B-A3B) で動かした 132 試合の中で、その性格の値 (中央値) が何パーセントの位置か。緑＝その性格、茶色の線＝標準。試合の数が少ない性格 (3〜11 試合) もあります。*
*How personalities differ (4 examples): each axis is the personality's median as a percentile among 132 matches run with the local LLM. Green: this personality, brown line: standard.*

12 × 12 × 2,024 × 8 × 6 = **13,989,888 通り (約 1,400 万通り)**。話題の順番は時刻で決まるので数えていません。
性格の 1 つ (「締めを言う」) は練習用です。数は「指示の組み合わせ」の数で、振る舞いがそれだけ違うことを確かめた数ではありません。

## 制約 / Limitations

> One-line: whether the AI boss behaves like a human boss has not been verified; AI scores are a rough guide, not human judging.

- **AI 部長が人の部長と同じように振る舞うかは確かめていません。** AI は指示した性格どおりに振る舞わないこともあります
  (開発時、せっかちな部長の口癖が出たのは 13 試合中 2 試合)。
- 部長の指示文には、競技の場面と、部長が出す話題の型が書いてあります。折衷案などへの着地も指示どおりです。部長に勝てたことを、
  そのまま人の部長を説得できる証拠にはできません。
- AI 採点は人の審査ではありません。同じ版でも試合ごとに点がぶれます (開発時は 12.5 点)。LM Studio の模擬採点は甘く付くので、変更の前後の比べ合いにだけ使ってください。
- 冒頭の台詞は、公開にあたって大会の台本と同じ意味の言い回しに替えました。開発中の試合は台本どおりの文で行ったので、この言い回しでの試合はしていません。ロボット側が台本の文を聞き取って冒頭の応答をする作りなら、合わせて確かめてください (`ai_boss.py` の `LINE1`・`LINE2` と `boss_prompt.txt`)。
- 開発したチームの環境 (Ubuntu の GPU サーバー、Windows + WSL の PC、Mac) でだけ動かしています。スクリプトには、その環境に合わせた分かれ道が残っています。
- ローカル構成の返事は、LLM の速さに左右されます。返事が 20 秒 (`AI_BOSS_LLM_TIMEOUT_S`) を過ぎると、短いつなぎの一言で返します。
  つなぎが続くなど部長が失敗した試合は止めて、採点しません。
- 手元テスト (`tests/offline`) は外部のサービスなしで動く範囲を確かめるもので、シミュレータ・ロボット側・本物の LLM とつないだ試験ではありません。

## テスト / Tests

> One-line: `bash tests/offline/run_all.sh` runs offline tests with fake servers only (no network, no OpenAI, no real LM Studio/VOICEVOX).

```bash
PY=.venv/bin/python bash tests/offline/run_all.sh
```

試合の記録 (`runs/`) が無い所では、記録を読むテストは飛ばします (SKIP)。ロボット側のコードを読むテストは `T3_DIR` が無ければその部分だけ飛ばします。

## もっと詳しく

- `docs/MANUAL_ja.md`: 開発中に書いた詳しい運用メモ (記録のファイルの中身、録画、分析、料金の守り、A/B、困った時)。
- `tests/offline/README.md`: 手元テストの中身。

## クレジット / Credits

- 部長の声 (ローカル構成の既定、話者 ID 13): **VOICEVOX:青山龍星**。
  VOICEVOX と各キャラクターの利用規約に従ってください。合成した声を公開する時は、このクレジットを付けてください。
- 音声認識: [faster-whisper](https://github.com/SYSTRAN/faster-whisper)。LLM の実行: LM Studio / llama.cpp。
- DSLC8 の課題の設定・シミュレータは大会の運営によるものです。このリポジトリは大会の公式の物ではありません。

## ライセンス

MIT License (`LICENSE`)。Copyright (c) 2026 Reo Hamada
