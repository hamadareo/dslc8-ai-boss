# AI 部長テスター 詳しい使い方 (開発時の運用メモ)

> 開発中 (2026年10月) に書いた運用メモをそのまま載せています。「GPUサーバー」は操作画面と sim を動かした研究室の Linux PC、
> 「自作PC」は Windows + WSL の PC、「Mac」は操作する人の Mac です。日付つきの項目は当時の変更の記録です。
> 最初に読むのは リポジトリの根の README.md です。

端末3 (清水店長) を試すための **部長役を AI が演じる** 道具。**本番では使わない。**
端末3 とは別のフォルダ・別のプロセスで、端末3 のコード・設定・起動方法は変えない。

| ターミナル | 中身 | 音声 |
|---|---|---|
| 1・2 | シミュレータ (sim + g1_ctrl) | — |
| 3 | いつもの `voice_dialogue.py` (本番と同じ起動) | ふだんはヘッドセット |
| 4 | **AI 部長役 (このフォルダ)** | 動いている間だけ、端末3 の声 ↔ AI 部長 につなぎ替え。終わればヘッドセットに戻る |

## 使い方 (この Mac から)

1. GPUサーバー でターミナル1〜3 をいつもどおり起動する (端末3 はヘッドセットのまま)。
2. この Mac のターミナルで:
   ```
   AI_BOSS_REMOTE=user@host bash ~/dslc8/ai_boss_tester/terminal4_mac.sh
   ```
   ブラウザに操作画面 (http://localhost:8765/) が開く。声はこの Mac のスピーカーから (ターミナル4 を開いている間)。
3. 画面で性格パターン・声・長さを選んで「開始」。部長が店長の前まで歩き、冒頭の決まった台詞 (`ai_boss.py` の `LINE1`) から話す。
   - **5分タイマー**: 部長の回は部長の最初の台詞で自動スタート、時間になると部長を止める。人が部長役の時も手動で使える。
   - **⌫ バックスペース**: シミュレータのシステムリセット (ビューアで Backspace と同じ)。新しい試合は端末3 も起動し直す。
   - 部長の回の間だけ、端末3 の音声が AI 部長につながる。回が終われば (停止・時間切れ) ヘッドセットに戻る。
4. 終わる時はターミナル4 で Ctrl-C (ウィンドウを閉じても同じ)。

GPUサーバー の画面で直接動かす時は `bash ~/dslc8/ai_boss_tester/terminal4.sh` → GPUサーバー のブラウザで http://localhost:8765/ (声は Mac には来ない)。

## 部長の性格パターン (`styles.json`。書き換えると次の「開始」から反映)

標準 / 頑固 / 物わかりが良い (早めに合意) / 口数が少ない / 歩き回る / せっかち・短気 / 理詰め (数字・根拠重視) /
気さく (雑談好き) / 優柔不断 (話が戻る) / 聞き取りにくい (言いよどみが多い) の 10 パターン。

## 記録 (試合ごとに全部残す)

「スタート」(または「部長だけ開始」) ごとに `~/dslc8/ai_boss_tester/runs/<日時>_<性格>/` (GPUサーバー) を作る:

| ファイル | 中身 |
|---|---|
| `meta.json` | 設定・性格パターン・端末3 の版 (ブランチ/コミット/未コミット/主要ファイルの md5)・モデル・開始/終了時刻・終わった理由 |
| `panel_events.jsonl` | 操作画面の出来事 (スタート・位置リセット・端末3 起動/停止・部長開始/停止・時間切れ) |
| `conversation.txt` / `.jsonl` | 店長・部長の発言と部長の動き (経過時間つき) |
| `boss_voice.wav` / `robot_voice.wav` | 部長の声 / 店長の声 (切れ目なく。24kHz) |
| `both_L_boss_R_robot.wav` | 聞く用: 左 = 部長、右 = 店長 |
| `positions.csv` | 店長・部長の位置と向き (1 秒に 5 回)、部長の動き・話しているか |
| `boss_realtime_events.jsonl` | AI 部長と Realtime API のやりとり全部 (指示文を含む。音声の中身は長さだけ) |
| `boss_stdout.log` | AI 部長の画面の出力 |
| `terminal3_screen.log` | 端末3 の画面の出力 (この画面から起動した時) |
| `terminal3_experiment/` | 端末3 が自分で作る記録 (turns.jsonl・events.jsonl・usage.json・session.json) の複製 |
| `snapshot_styles.json` / `snapshot_boss_prompt.txt` | その時の部長の指示 |

全試合の一覧: `runs/index.csv`。この Mac へ取ってくる: `bash ~/dslc8/ai_boss_tester/fetch_runs_mac.sh`。
含まないもの: ターミナル1 (sim) の画面の出力 (位置は positions.csv にある)、`config.yaml` (API キーを含むため)。
端末3 をターミナル3 で手で起動した時は、端末3 の画面の出力はこの記録に入らない (experiments の記録は入る)。

## 録画 (試合ごと・いろいろな視点)

試合のあいだ `video_recorder.py` が録画し、終わると `finalize_videos.py` が音声・字幕を付ける (操作画面が自動で行う)。

| ファイル | 視点 |
|---|---|
| `video_all.mp4` | 見やすい 1 本 (左に店内全体を大きく、右に店長の視点・部長の視点・俯瞰視点) + 字幕 (部長・店長の発言・部長の動き) + 経過時間 + 音声 |
| `video_ego.mp4` | 店長の視点 (ロボットの一人称カメラ。sim の配信をそのまま) |
| `video_boss.mp4` | 部長の視点 (部長の頭の位置・向きから) |
| `video_follow.mp4` | 俯瞰 (二人が入るように、真上近くから見下ろして追う) |
| `video_overview.mp4` | 店内全体 (高い所から) |
| `video_subtitles.ass` | 字幕 (ほかのプレイヤー用) |

- **動画は 1 か所にまとめる**: `~/dslc8/ai_boss_tester/videos/日付_時刻_部長の性格_視点.mp4` (視点 = まとめ / 店長の視点 /
  部長の視点 / 俯瞰視点 / 店内全体)。ターミナル4 を動かしている Mac にも同じ名前で保存される (Mac の試合フォルダには動画を置かない)。
  GPUサーバー の試合フォルダの動画は操作画面の再生用で、videos/ と同じデータ (ハードリンク) なので容量は増えない。
- 操作画面の試合レポートで再生できる (視点を切り替え)。録画する視点は「詳しい設定」で選べる。
- 描画は GPUサーバー ではソフトウェア (影・映り込みを切って 1 コマ約 0.1 秒)。描く視点は 1 秒に 5 回描き、動画は 10fps
  (間は直前の絵)。`AI_BOSS_RENDER_FPS` で変えられる。sim とは別のプロセスで、姿勢を読むだけ (sim には送らない)。
- 録画にはテスター専用の Python (`~/dslc8/ai_boss_tester/.venv`: mujoco・opencv・imageio-ffmpeg) を使う。端末3 の環境は変えない。
- 大きさの目安: 5 分の試合で 20〜40MB。

## 記録を活かす (分析・採点・比較)

試合が終わると、操作画面が裏で自動で分析する (1 分ほど)。結果は操作画面の「記録と分析」で見られる。

- **試合ごと** (`analyze_run.py` → 試合フォルダの `report.md` / `metrics.json` / `evaluation.json`):
  - 数値 (記録から機械的に): 返事までの時間 (2 つの録音の声の区間から)・5 秒以上の沈黙・話の重なり (割り込み)・
    1 回の発話の長さ・ほぼ同じ文の繰り返し・二人の距離と歩いた距離・端末3 の判断の回数 (一段落の一言・無視・繰り返しの除去 等)・エラー
  - 採点 (AI `gpt-5.5` による目安): 大会の評価の観点を言い換えた 12 項目 Q1〜Q12 を 5 段階、総合 (第1部 50% + 第2・3部 50%) を 100 点換算
  - **直すべき点**: 時刻・実際の発言を引用し、どこを (プロンプト / 返事の処理 / 身振り / 移動 / テンポ) どう直すか。重要な順に最大 7 個
- **全試合** (`compare_runs.py` → `runs/summary.md` / `summary.csv`):
  - 端末3 の版ごと (ブランチ + コミット + live_dialogue.py と prompt の指紋) の平均点 → 変更で良くなったか悪くなったか
  - 部長のタイプごとの平均点 → どの相手が苦手か
  - よく出る直すべき点 (分類ごとの件数と最近の例) → 次に何を直すか

- **改善に回す** (操作画面の「分析して改善に回す」 / `improve_request.py` → `improvements/<日時>_改善依頼.md`):
  まだ回していない試合 (分析していなければ先に分析) をまとめ、AI が優先順の「改善依頼書」を作る。各項目に 根拠 (試合と時刻)・
  直す場所・直し方 (文案や条件)・確かめ方 (どの部長タイプで、どの数値/項目がどうなれば OK か)・注意 (悪くなりうること)・確度。
  テスト道具 (AI 部長) 側の問題は別に分ける。「コピー」で Claude Code / Codex に貼って直してもらう。回した試合は
  `improvements/handoffs.json` に残り、次は新しい試合だけが対象 (「全試合で作り直す」で全部)。依頼書は AI の案なので、
  直す前に端末3 のコードとログで確かめること。

使い方の例: ①同じ版で何種類かの部長と試合 → ②まとめで低い項目とよく出る直すべき点を見る → ③端末3 を直す →
④同じ部長でまた試合 → ⑤まとめの「版ごと」で点が上がったか確かめる。
分析し直す: 操作画面で試合を開いて「分析し直す」、またはコマンド `python3 analyze_run.py runs/<試合>`。

## 仕組み

- 声: OpenAI Realtime (`gpt-realtime-2.1`、声 `ash`) が部長として話す。API キーは端末3 の `configs/config.yaml` を読むだけ。
- 音のつなぎ: PipeWire の仮想デバイス (`setup_audio.sh`)。ターミナル4 の間だけ既定の入出力を
  `ai_boss_mic` / `robot_to_ai_boss` にする。端末3 は既定 (default) を使うので、起動済みでも切り替わる。
  両方の声は `ai_boss_listen` に集め、Mac へは ssh で送る (`mac_play.py`)。
- 動き: シミュレータの部長操作口 (UDP 5572) で歩く・店長を見る・身振り。店長が歩き出せばついて行く。
  位置は sim の ZMQ (5560 / 5564) を読むだけ。端末3 の接続には触れない。
- 冒頭の 2 つの台詞 (`ai_boss.py` の `LINE1`・`LINE2`。大会の台本と同じ意味の、このリポジトリの言い回し) は一字一句この通りに言わせる。
- 店長の相づち (「はい」「なるほど」) には返事をしない。

## 自動で 1 回まわす (人が見ていない時)

`bash run_test.sh --style agree_early` (GPUサーバー)。端末3 もこのスクリプトが仮想デバイス直指定で起動・終了する
(ターミナル3 を別に起動していない時だけ使う)。

## ローカル版の部長 (API 代なし) と OpenAI の料金 (2026-10-09)

- 部長の動かし方は **必ず指定する**: `AI_BOSS_ENGINE=local` (LM Studio + faster-whisper + VOICEVOX) か `openai` (Realtime、API 代がかかる)。
  指定が無いと `ai_boss.py` は起動しない。`terminal4.sh` は部品があれば local にし、起動時に「AI 部長: ローカル版 / OpenAI Realtime」と表示する。
- 自作PC (Windows + WSL): 部長の頭は Windows の LM Studio (`lms.exe`、0.0.0.0:1235。GPU の空きに載るモデルを自動で選ぶ)、耳は faster-whisper
  (CUDA)、声は VOICEVOX GPU 版、音声は専用の PulseAudio (`local/own_pulse.sh`)、録画の圧縮は NVENC (`video_codec.py`)。起動は `local/start_local.sh`。
- `run_series.py <タイプ…>`: 何試合かを続けて回す。部長が OpenAI なら始めない・止める (`--allow-openai-boss`)、残高切れ・採点の失敗・
  予想外の料金でも止める (`--ignore-cost-alerts`)。
- 料金 (`api_cost.py`): 試合ごとに `runs/<試合>/cost.json` (端末3・採点・部長、OpenAI が返した使用量から見積もり) と `runs/api_costs.jsonl`。
  管理画面の「OpenAI の料金と残高」に残高 (Billing の数字) を入れると、そこから引いた残高 (見積もり) を出す。予想外 (1 試合 > $0.8・部長が
  OpenAI・残高 < $3) は赤字と Mac の通知 (`terminal4_mac.sh`)。admin key を `~/.config/ai_boss/openai_admin_key` に置けば OpenAI の実際の料金とも比べる。
- 状況のばらつき (`scenarios.json`): 根拠・話題 (1 試合 3 つ)・締め方・今日の調子を試合ごとに選ぶ。部長は `auto_walk_s` 秒ごとに自分から歩く。
- 言い間違え: `misspeak_candidates.json` (言うつもりの文と部長の耳の聞き取りを読みで比べる) と採点の misspeaks を `improvements/misspeaks.jsonl` に溜める。
- 録画はまとめ (`video_all.mp4`) だけ残す (`AI_BOSS_KEEP_VIEWS=1` で視点ごとも)。

## 2026-10-13 練習モード (料金ゼロの練習試合)

- 端末3 のローカルの頭・耳・声 (ロボット側 `src/mjlab_ctrl/local_brain_server.py`、`scripts/core/start_local_brain.sh`。`VOICE_BRAIN=local`) と組で使う。
- 起動: `AI_BOSS_PRACTICE=1 AI_BOSS_ENGINE=local AI_BOSS_LLM_MODEL=qwen3.5-35b-a3b T3_DIR=~/dslc8/robot python -u web_panel.py --port 8766`
  (本物の画面 8765 とは別に立てる)。記録は `runs_practice/` (本物の `runs/` と混ぜない)。この画面が起動する端末3 には `VOICE_BRAIN=local` が渡る。
- 採点 (OpenAI) は **しない** (meta.json の `analysis.why` = 「練習 (採点しない)」、状態は skipped)。`api_costs.jsonl` にも書かない。
  実測だけ出すなら `analyze_run.py <試合> --metrics-only`。合否は ロボット側 `scripts/test/practice_gate.py runs_practice --style standard`。
- 回す: `run_series.py --panel http://127.0.0.1:8766 standard standard … --expect-boss-model qwen3.5-35b-a3b`。
- `/api/status` の `features` に `practice`、`save_note` の先頭に「練習 (採点しない): 」が付く。

## 2026-10-10 の変更 (操作する人向け)

**入れ替える時は一式で** (版がずれると動かない・料金の守りが外れる): `web_panel.py`・`panel.html`・`local_realtime.py`・`llm_pick.py`・
`run_series.py`・`ai_boss.py`・`analyze_run.py`・`compare_runs.py`・`api_cost.py`・`improve_request.py`・`terminal4.sh`・`terminal4_mac.sh`・
`local/*.sh` を同時に複製する (例: `run_series.py` は `web_panel.py` の決まりを読む・「部長の失敗」の印の文字は `local_realtime.py` と
`web_panel.py` で同じ・操作画面は `improve_request.py --yes` を呼ぶ・モデルの選び方は `llm_pick.py` を皆で使う)。

### 部長の頭 (LLM)・身振り
- `AI_BOSS_BRAIN=mac_llm bash ~/dslc8/ai_boss_tester/terminal4_mac.sh` (`AI_BOSS_REMOTE=…`・`WSL=…` は今までどおり): 頭 (LLM) だけこの Mac の LM Studio (LAN に公開した
  :1234)、耳・声は相手の PC。相手の PC の GPU の取り合いで部長の返事が 5〜29 秒かかった時用 (Mac の qwen2.5-7b は 2〜6 秒)。
  Mac の LM Studio に届かなければ、相手の PC の頭のまま始める。
- モデルは試合ごとに変えない (`llm_pick.py`): `AI_BOSS_LLM_MODEL` (同じ名前か、名前の一部が 1 つだけ合う物) → 無ければ道具を使える
  モデルだけから `AI_BOSS_LLM_PREFER` の順 (既定 `qwen3.5,qwen2.5-7b-instruct,qwen2.5,qwen3,qwen`)。`local/start_local.sh`・
  `local/start_mac_brain.sh`・`terminal4_mac.sh` (mac_llm) が選んだ物を読み込み、その操作画面の全試合で同じ名前を使う。指定のモデルが
  無ければ試合を始めない。boss_stdout.log に毎試合「[local] 部長の頭のモデル: …」。`run_series.py … --expect-boss-model qwen2.5-7b-instruct`
  (か `AI_BOSS_EXPECT_MODEL`): 名前がそれを含まなければ、その試合を止めて (採点しない) シリーズを終える。
- 返事の締め切り `AI_BOSS_LLM_TIMEOUT_S` (20 秒。文字起こしの待ちを含む): 過ぎたらそこまでの文で返事。何も無ければ短い繋ぎの一言
  (「うーん、そうだなあ…。君はどう思う?」等。合意・保留・反対に取られない言い方にしてある (2026-10-10: 旧「考えさせて」を店長が保留＝一段落と取り、商談の途中で合意の後の一言が出た)。下の「部長の失敗」に数える)。
- 部長の自動の身振り (`ai_boss.py`): 部長自身の発言から うなずく・考え込む・両手を広げる (2 回まで)・帰り際に手を振る、店長の長い説明の
  間に考え込む。手を振る以外は 1 試合 6 回まで・12 秒あける・歩いている間はしない。`AI_BOSS_AUTO_GESTURE=0` で止める
  (性格ごとに styles.json の `auto_gesture` / `auto_gesture_max` / `auto_gesture_gap_s`)。

### 試合を止める・採点しない (OpenAI の料金を守る)
- 始める前の確かめ (ローカル版): 頭のサーバー・モデル・耳 (`/health`)・声 (`/version`)・`local_realtime.py`・`llm_pick.py` が揃わなければ、
  端末3 を起動せず、試合の記録も作らない。
- 最初の一言の見張り: 端末3 の起動 (手で起動した端末3 なら部長の起動) から `AI_BOSS_FIRST_LINE_S` (90 秒) たっても部長の最初の台詞が
  無ければ止める (頭のモデルを読み込み中なら、その待ちの分 (既定 +195 秒) だけ長く待つ)。
- 部長の失敗: 繋ぎの一言が `AI_BOSS_FALLBACK_STREAK` (3) 回続く、または 3 回以上で LLM の返事の `AI_BOSS_FALLBACK_RATIO` (0.4) 以上
  → 「[local] ⚠ 部長の失敗:」の行 → 操作画面が部長とこの画面の端末3 を止める。部長が途中で終わった・この画面の端末3 が終わった時も同じ。
  手で起動した端末3 は止められないので、画面とターミナル4 に「ターミナル3 で Ctrl-C」と出る。
- 止めた試合は採点しない (OpenAI を使わない。端末3 の料金は手元の記録から数える): 部長の失敗・部長が一言も話していない・
  `/api/matchstop` の `{"analyze": false}`・画面を閉じた・下の自動停止。印は meta.json の `analysis` (`skipped` / `why` / `boss_failed`)。
  採点するなら試合を開いて「分析し直す」。
- 試合の状態: `GET /api/run/<試合>` の `state` = running / closing / costing / analyzing / done / failed / skipped (+ `why`)。
  run_series.py はこれで採点の終わりを待つ。
- 「部長だけ停止」(`/api/stop`) は部長だけを止め、この画面が起動した端末3 (OpenAI に接続中) は残す (部長を始め直す・人が続ける時用)。
  部長もタイマーも止まったまま `AI_BOSS_T3_IDLE_STOP_S` (60 秒。0 = すぐ) たつと、端末3 を止めて試合を締める (採点しない)。その間は画面の
  上に赤い帯と残り秒数 (`/api/status` の `t3_idle_stop`。帯の「今すぐ端末3 を止める」もある)。「部長だけ開始」かタイマーの「▶ 再開」で
  取り消し (また一時停止すれば数え直し)。手で起動した端末3 の時は今までどおり、すぐ試合を締める。
- `improve_request.py` を手で動かす時: 採点しない印の試合・終わっていない試合・部長が一言も話していない試合は飛ばして理由を出す
  (入れるなら `--include-skipped`。採点されていなければ先に採点 = 料金)。OpenAI に送る前に見積もり (先に採点する試合数・依頼書の
  トークン数・料金) を出し、`--yes` か、端末で y と答えた時だけ送る (端末でなければ送らずに終わる。終了コード 2)。操作画面の
  「分析して改善に回す」は `--yes` を付ける (見積もりは `improvements/last_run.log`。記録中・分析中の試合は渡さない)。

### 端末3 の A/B・操作画面の API・分析
- `run_series.py standard stubborn --repeat 2 --ab VOICE_LULL_PLAYFUL=0`: A (既定) と B (上書き) を交互。`--t3-env KEY=VAL` は全試合に。
  操作画面が試合ごとに端末3 を起動する (手で起動した端末3 は止めておく。動いていれば断る)。渡せるのは `web_panel.py` の `T3_ENV_ALLOW`
  にある VOICE_ の設定だけ (0/1 の切り替え・`VOICE_LULL_PLAYFUL`・範囲つきの数。16 個まで)。モデル・料金が増える物・送り先・
  音声の機器は不可。記録は meta.json の `terminal3.env_overrides` / `launch` / `ab` と summary.md の A/B の表。
- POST は `Content-Type: application/json` が要る (よそのページからの操作よけ。無いと 403)。Origin を付けるなら localhost / 127.0.0.1 で
  Host と同じ。curl の例 (試合を止める・採点しない): `curl -X POST -H 'Content-Type: application/json' -d '{"analyze": false}' http://localhost:8765/api/matchstop`。
- 沈黙の持ち主 (`analyze_run.py`。採点の AI には渡さない): 5 秒超の沈黙ごとに 店長の番 / 部長の番 / 歩き と、部長側の不調と重なったか
  (metrics.json の `timing.silences_over_5s[i].owner`・`boss_failure`、まとめは `silence_owner`)。summary.md の試合一覧に「店長の番の沈黙」
  「部長の番の沈黙」「部長のモデル」「端末3 の環境」の欄。前の試合にも付ける: `python3 analyze_run.py --metrics-only runs/<試合>`
  (OpenAI も VOICEVOX も使わない) → `python3 compare_runs.py`。

## 困った時

- GPUサーバー の音がヘッドセットに戻らない: `bash ~/dslc8/ai_boss_tester/terminal4.sh` を起動してすぐ Ctrl-C (戻す処理が走る)、
  または `pactl set-default-sink <ヘッドセット>` / `pactl set-default-source <ヘッドセット>`。
- 仮想デバイスを消す: `bash setup_audio.sh down`。
