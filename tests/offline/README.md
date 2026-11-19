# 手元テスト (tests/offline)

AI 部長テスター (ターミナル4) の手元テスト。**ネット・OpenAI・本物の LM Studio / VOICEVOX / 端末3 / sim は使わない**
(偽のサーバーは 127.0.0.1 の空いている番号)。**runs/ logs/ improvements/ には書かない** (run_all.sh が前後で中身を比べる)。

## 動かし方

```bash
bash tests/offline/run_all.sh                  # 全部 (数分)。最後に表。1 つでも失敗なら終了コード 1
bash tests/offline/run_all.sh -k panel         # 名前の一部で絞る (--list で一覧だけ)
PY=/path/to/python bash tests/offline/run_all.sh
bash tests/offline/run_all.sh --live           # + live/ (本物の LM Studio が要る物。既定では動かさない)
```

- python の既定は `$T3_DIR/.venv/bin/python` (T3_DIR の既定 `~/dslc8/robot`)、無ければ `python3`。numpy・yaml・zmq・websockets が要る
- 1 本だけ: `$PY tests/offline/t1010d/test_panel_watch.py` (どこからでも)。シェルの物: `PY=$PY bash tests/offline/t1010c/shtest/harness.sh`
- 結果: PASS / FAIL / SKIP (終了コード 77。runs/ が無い時など) / TIMEOUT (`TEST_TIMEOUT` 秒、既定 600)。
  記録は `LOG_DIR` (既定は一時の場所。最後に場所を出す)。`KEEP_TMP=1` でテストの一時の場所を残す

## テストを足す時の決まり

- 最初に `import _offline` (サブフォルダの物は先に `sys.path.insert(0, str(Path(__file__).resolve().parents[1]))`)。
  リポジトリの根を sys.path に入れ、ネットを止める: 127.0.0.1 の、そのプロセスが開いた番号 (偽のサーバー) 以外には繋がない
  (止めると「[offline-guard]」を出し、表に回数が出る)。`AI_BOSS_*`・OpenAI の鍵の環境変数は消す
- 書く物は `_offline.tmpdir()` へ。runs/ は `_offline.runs_dir()` で読むだけ (無ければ `_offline.skip()`)。写して動かす時は `_offline.copy_run()`
- 「PASS …」「FAIL …」の行と終了コード (0 / 1)。名前が `test_*.py`・`verify_*.py`・`review_*.py`・`br_test.py`・`harness*.sh` なら run_all.sh が拾う

## 中身

| ファイル | 確かめること |
|---|---|
| `test_offline_guard.py` | ネットよけ自体 (偽のサーバーには繋がる・OpenAI / LAN / 本物の LM Studio・VOICEVOX の番号は止める・環境変数を消す) |
| `../../test_local_realtime.py` (リポジトリの根) | local_realtime: LM Studio が固まった時の締め切りと繋ぎの一言・音が途切れない・返事は同時に 1 つ・返事の掃除 (run_all.sh がネットよけを付けて動かす) |
| `test_t3_motions_check.py` | 端末3 の置き場に身振りの動作データ (data/motions) が無ければ試合を始めない (偽の置き場は見ない) |
| `test_auto_gesture.py` | 部長の自動の身振り (うなずく・考え込む・両手を広げる・手を振る) の条件・間隔・上限 |
| `test_boss_fixes.py` | 話題は実際に言えた時だけ記録 / 歩き回りは 3 秒静かになってから / 店長がこちらへ来るなら待つ / LINE2 の取り消し / 回り道の行は 1 回 / 返事待ちの見張り |
| `review_cancel_check.py` | 決まった台詞を呼んだ側を取り消しても response.done が出る |
| `review_clean_check.py` | 返事の掃除の例文 (日本語・小文字の英単語は残す、店長の台詞・名乗りは落とす)。runs/ があれば全発言の結果も出す (見る用) |
| `br_test.py` | runs/ の全試合で body_reaction (部長の身体動作と店長の反応) が作れる |
| **t1010c/** | 10/10 の沈黙の持ち主・部長のモデル選び・端末3 の A/B |
| `test_model_pick.py` | llm_pick の選び方・resolve_model (偽の urlopen) |
| `test_owner_new_engine.py` | 新しいローカル版の記録の形で、部長側の不調の区間・沈黙の持ち主 |
| `test_panel_env.py` | 操作画面: A/B で端末3 に渡す環境変数・meta.json・`/api/matchstop` (analyze=false) |
| `test_series_fake_panel.py` | run_series.py の A/B・部長のモデルが違えば止める (偽の操作画面) |
| `test_series_units.py` | run_series と web_panel の環境変数の決まり・部長のモデルの読み取り (runs/ があれば本物の boss_stdout.log も) |
| `verify_silence.py` | runs/ の試合で、前の版 (baselines/) と数値が同じ (新しい欄の他) か・採点に渡す数値が同じか。refresh_metrics は写しで。★ 10/10: 前の版にも、鳴らさなかった店長の返事を除き・括弧書きの「店長> (…)」の行を数えない写しを渡して比べる (違いはその 2 つだけ) |
| `verify_compare.py` | compare_runs.py の A/B・部長のモデル・沈黙の欄 (runs/ の写し + 作った A/B の 3 試合) |
| `shtest/harness.sh`・`harness2.sh` | local/start_local.sh のモデルを選んで読み込む部分 (自作PC の WSL / GPUサーバー) を偽の lms で。試す行は毎回 start_local.sh から切り出し、llm_pick.py はリポジトリの物を使う (`common.sh`) |
| **t1010d/** | 10/10 のレビューの修正 |
| `test_panel_watch.py` | 試合の見張り (部長が最初の一言の前・途中で終わる・失敗の印・準備がだめ…)。採点しない試合も料金は数える |
| `test_panel_http.py` | 試合の終わり → 分析の切れ目・`/api/run` の state・POST の CSRF よけ |
| `test_resolve_and_fallback.py` | 頭のモデルの決め方 (偽の LM Studio)・部長の失敗の印 |
| `test_preflight.py` | 端末3 を起動する前の、部長の頭・耳・声の確かめ |
| `test_series_stop.py` | run_series の止め方・待ち方・Ctrl-C |
| `test_env_allowlist.py` | 端末3 に渡せる環境変数 (端末3 のコードは `$T3_DIR` から読むだけ。無ければその確かめだけ飛ばす) |
| `test_mac_scripts.py` | local/start_mac_brain.sh・terminal4_mac.sh の BRAIN の部分 (偽の curl / lms。HOME は一時の場所。ssh はしない) |
| `test_t3_idle_stop.py` | 部長だけ止めた後の端末3 の自動停止・「改善に回す」ボタン (--yes) |
| `test_improve_request.py` | improve_request.py の飛ばす試合・確かめ・見積もり (偽の OpenAI) |
| `panel_harness.py`・`fake_lms.py` | 上のテストの部品 (偽のプロセス・偽の LM Studio) |
| **t1010e/** | 10/10 の試合 (20261010_123129_impatient) で見つかった、部長の繋ぎの一言と採点に渡す店長の文 |
| `test_fallback_lines.py` | 部長の繋ぎの一言 (local_realtime の FALLBACK_LINES) が、端末3 の本物の判定 (`$T3_DIR` の LiveDialogue を import。無ければその確かめだけ飛ばす) で合意・考えておく・締め・反対・新しい話題・止まって・歩いて等に当たらない |
| `test_robot_playback.py` | 端末3 が作ったが鳴らさなかった店長の返事 (analyze_run.robot_playback) を、画面の出力の形ごと (偽の記録) と runs/ の 2 試合の写しで。会話・数値・言い間違えの比べ・字幕・report.md と、前の版 (baselines/) との違いがその文だけか |

- **runs/ を読む物** (br_test・review_clean_check・test_series_units・verify_silence・verify_compare・test_local_realtime・test_robot_playback の 8): runs/ があれば読むだけ、無ければ飛ばす
- **baselines/**: 10/10 の修正の前の版のコード。比べるテストだけが使う。`analyze_run_before_1010c.py` (verify_silence。無ければ丸ごと飛ばす)・
  `web_panel_before_1010d.py` (test_panel_http の「前のコードには切れ目があった」)・`run_series_before_1010d.py` (test_series_stop の S6)。
  analyze_run.py の数値をわざと変えた時は verify_silence が違いを知らせる (baselines を新しくするか、そのテストをやめる)

## LM Studio が要る物 (既定では動かさない)

- `live/real_leak_check.py`: この PC の本物の LM Studio (`http://127.0.0.1:1234/v1`、`qwen2.5-7b-instruct-1m`。`LIVE_LLM_URL`・`LIVE_LLM_MODEL` で替えられる) に、
  本物の部長の指示と道具で 6 回返事を作らせ、掃除の結果を出す (見る用)。`bash tests/offline/run_all.sh --live` か直接動かす。届かなければ SKIP。OpenAI は使わない
- `test_local_realtime.py --real` も本物の LM Studio を使う (run_all.sh は付けない)
