# ADR-0003: Whisper 轉錄以 Colab 為主、A1 本機為備援

- 日期：2026-12-03
- 狀態：Accepted（使用者 2026-12-03 決定）

## 背景
ADR-0002 選擇讓 Gemini 直接聽音檔，並把 faster-whisper 列為備援。2026-11-22 起正式主機 A1 缺 ffmpeg，
排程改為強制走 Whisper：Colab T4 跑 faster-whisper large-v3 出逐字稿，再由 Claude Haiku 做文字分析
（見 HANDOFF「Whisper 備援通道已實作」）。這條路只依賴 Colab 一個外部服務，2026-11-25 到 12-03 之間出過兩種故障：

- cron 環境找不到 `colab` CLI，EP717–719 連續一週轉錄失敗且無人知曉。
- 補跑時 Colab 配置 T4 回 `Service Unavailable`，EP718 該輪失敗。

2026-12-03 在 A1（Oracle VM.Standard.A1.Flex，2 OCPU／12 GB，aarch64，無 GPU）實測 faster-whisper，
EP719 第 10–15 分鐘、CPU int8、2 執行緒、nice 19，參數與 Colab 相同：

| 模型 | 即時倍率（5 分鐘片段） | 峰值記憶體（片段） | 與 Colab 稿相似度 |
|---|---|---|---|
| large-v3-turbo | 1.14 | 2.5 GB | 0.946 |
| large-v3 | 4.13 | 5.2 GB | 0.966 |

上表是決策當時以片段量到的數字；large-v3-turbo 整集實測（0.97 倍、峰值約 3.83 GiB）見下方「整集實測」，以整集數字為準。

Colab T4 的 large-v3 約 0.19 倍（EP678 整集 53 分鐘轉錄 616 秒）。A1 的數字是單一 5 分鐘片段，整集時間為線性外推（已由下方整集實測取代）。

## 決策
Colab 維持為主要轉錄通道。Colab 轉錄失敗時，同一集改在 A1 本機用 large-v3-turbo 轉錄，之後的文字分析不變。

- 觸發條件：Colab 通道丟出任何例外，包含找不到 `colab`、`colab run` 回傳非零、逾時、逐字稿沒有時間戳行。
  逾時的情況要等 `colab stop` 做完（失敗重試一次，仍失敗則以 `colab sessions` 確認）才開始本機轉錄；
  無法確認 Colab session 已關閉時不啟動本機，該集記為失敗並告警。
- 啟用方式：`.env` 設 `GOOAYE_LOCAL_WHISPER_DIR` 指向本機轉錄目錄（內含 `venv/`、模型快取 `hf/`、互斥鎖檔）。
  未設定時行為與現在相同；目錄不完整（缺 venv、缺 `hf/` 或離線預檢不過）時也視為停用，並在 daily.log 印出原因。預設關閉，只在 A1 開啟。
- 隔離：本機轉錄由該目錄的獨立 venv 以子行程執行（`scripts/local_whisper_job.py`），專案 venv 不新增依賴，
  記憶體在子行程結束後釋放。模型只從本機快取載入，音檔由主行程用既有的下載程式取得，子行程不連外。
- 參數單一來源：`initial_prompt`、轉錄參數與繁體後處理由 Colab 工作與本機工作共用同一份定義。
- 資源保護：
  - `run_vm.sh` 整支以非等待式檔案鎖包住，上一輪還在跑時本輪直接略過並記一行日誌。
  - 本機轉錄以 `nice` 執行，並用本機轉錄目錄下的鎖檔互斥，gooaye 與 chu 共用同一個目錄，同時間只跑一個轉錄；
    子行程逾時從取得鎖之後起算。
  - 每輪排程最多 `GOOAYE_LOCAL_WHISPER_MAX` 集走本機（預設 2），超過的照舊記為失敗、留給下次排程。
- 可觀察性：
  - 走本機的集數，`episodes.json` 的 `via` 記 `whisper-local`，分析檔的 `analysis_source` 記 `whisper-local/<模型>+<文字模型>`。
  - 本機備援成功時也推一則 Telegram 通知（此通知不受推播視窗限制），附上 Colab 的失敗原因。Colab 長期故障不能只靠備援默默撐著。

## 理由
- 全面改用 A1：每集慢約 6 倍（約 1 小時），品質略降，每週有數小時 2 顆核心被吃滿；Colab 運算單位充足
  （一集約 0.2 單位，2026-11-22 結餘約 597），沒有成本上的理由。
- 只用 Colab：單點故障，這次已經漏掉一週。
- A1 用 large-v3：以 4.13 倍估一集約 3.4 小時、峰值 5.2 GB（片段數字），會撞上下一輪排程。
- 把 faster-whisper 裝進專案 venv：違反「只用標準庫」慣例，轉錄後記憶體也不會釋放。

## 後果
- A1 多一個需要維護的目錄（約 2 GB：venv 與 turbo 模型），兩個追蹤器共用。重建方式寫在 HANDOFF。
- 備援時該集摘要約晚一小時送達，逐字稿品質略低於 Colab large-v3（專有名詞錯字較多）。
- 備援期間 A1 的 CPU 被吃滿約一小時，對其他服務的影響沒有量過，只以 `nice` 緩解。
- `run_vm.sh` 加鎖後，執行超過排程間隔的那一輪會讓下一輪被略過，被略過的集數由再下一輪處理。
- 與 ADR-0002 的關係：0002 的主決策（Gemini 直接聽音檔）在 A1 上自 2026-11-22 起未使用，程式仍保留；
  本 ADR 規範的是 0002「後果」一節所說的 faster-whisper 備援在正式主機上的實際形態。
- chu-podcast-tracker 採同一設計，環境變數為 `CHU_` 前綴，`initial_prompt` 用它自己的版本。

## 整集實測（2026-12-03）
A1（Oracle ARM，2 核 12 GB，無 GPU）整集強制備援，UTC 05:37–06:27，cron 等效環境，假的 colab 執行檔一律回傳非零，
直接呼叫入口 `whisper_transcript`，EP719（音檔 3037 秒＝50.6 分）：

- 流程：Colab 路徑丟例外 → 進本機備援 → 下載音檔 0.4 秒（49 MB）→ 轉錄完成，結束碼 0；`info` 為 channel=local、model=large-v3-turbo。
- 總耗時 2942 秒（49 分 02 秒），即時倍率 0.97，比上表外推的 1.14 快。
- 峰值記憶體 4,013,728 kB（約 3.83 GiB），載入模型後 30 秒內達到；一般運轉約 1.4–1.6 GB。上表 2.5 GB 偏低，以此為準。
  備援期間同機其他服務（Hermes、Caddy、容器）受到的影響沒有量。
- CPU 約 175%；轉錄子行程全程 nice 19、`HF_HUB_OFFLINE=1`；鎖 `/home/chang/whisper-local/transcribe.lock` 由呼叫端行程持有。
- 品質：標頭格式與 Colab 版一致（只有模型名不同）；簡體特有字出現 0 次；與 Colab large-v3 版在三個 5 分鐘視窗的文字相似度 0.946／0.953／0.926；最後時間戳 50:30，涵蓋整集。
- 另一種失敗方式：`COLAB_BIN` 指向不存在的路徑時，`find_colab()` 仍回傳該值，進入 `whisper_transcript` 後丟 `FileNotFoundError`，同樣走本機備援，行為正確。
- 驗證後檢查：A1 的 repo `git status` 為空、仍是 584157d；沒有 `.last_fallback.json`／`.last_failed.json`；無殘留行程；
  真正的 `colab sessions` 無任何 session；沒有發出 Telegram。
- 沒有驗證：真正由 cron 觸發的排程（下一次 2026-12-05 週六 UTC 09:05）；「Colab 逾時後 stop／確認 session 關閉」路徑只有單元測試、沒有實機驗證。

## 已知差異與限制
- 分段粒度不同：本機版整集 104 個時間戳行（每行約 30 秒、近 200 字），Colab 版是 1869 行短句。標點多為半形。
  去時間戳後總字數相近（19669 對 20108），文字分析不受影響；但若有依行切分的用途，備援集數的粒度與 Colab 集數不同。
- 專有名詞偶有差異（抽到一處：「旺幽家居」對「旺優家居」）。
- 轉錄中途整個行程被 SIGTERM／kill 時，`/tmp/gooaye-local-*` 的暫存音檔（每集約 49 MB）不會被清掉（清理在 `finally`，被訊號直接終止時不執行）；
  鎖隨行程結束釋放，不殘留子行程。程式逾時（TimeoutExpired）是例外路徑，會正常清理。
- `find_colab()` 只要 `COLAB_BIN` 有值就回傳、不檢查檔案存在；失敗由後續呼叫的例外觸發備援（見上），不影響結果。
- `colab sessions` 輸出以子字串比對 session 名稱，名稱互為前綴時（例如 `chu-ep44` 對 `chu-ep442`）會偏保守：判成「無法確認已關閉」而不啟動本機備援（審查留下的 minor，未修）。
- 逾時設定：程式預設 `GOOAYE_LOCAL_WHISPER_TIMEOUT` 仍是 10800 秒。A1 的 `.env` 在 2026-12-03 設為 7200：
  全部 719 集中最長的是 EP488（3407 秒），主機空閒時約 55 分鐘，7200 約為其 2.2 倍。
  日後若出現 90 分鐘以上的集數，要調回較大的值。
