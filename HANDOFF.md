# HANDOFF — gooaye-tracker

## Whisper 轉錄加 A1 本機備援，已部署並整集實測（2026-12-03，Claude Code）
- 做了什麼：Colab 轉錄失敗時，同一集改在 A1 本機用 faster-whisper large-v3-turbo（CPU int8）轉錄，文字分析不變。決策見 `docs/adr/0003-colab-whisper-with-a1-local-fallback.md`（含整集實測與已知差異），設定見 AGENTS.md「轉錄通道」。commit 584157d；`run_vm.sh` 整支加非等待式鎖 `/tmp/gooaye-tracker-run.lock`。
- 部署現況：584157d 已 push，A1 的 repo 在此版（驗證後 `git status` 為空）。備援預設關閉，A1 `.env` 已啟用。chu-podcast-tracker 已移植（本機 commit cb73383）但尚未 push、尚未部署，見其 HANDOFF。
- A1 設定（`/home/chang/gooaye-tracker/.env`，不入版控）：
  - `GOOAYE_LOCAL_WHISPER_DIR=/home/chang/whisper-local`。
  - `GOOAYE_LOCAL_WHISPER_TIMEOUT=7200`（12-03 加；程式預設 10800。依據：719 集最長 EP488 為 3407 秒，主機空閒時約 55 分鐘，7200 約 2.2 倍；日後若有 90 分鐘以上集數要調大）。
  - `.env` 備份在 repo 外：`/home/chang/fallback-verify/gooaye.env.bak-20261203`、`gooaye.env.bak-20261203b`。
- A1 目錄（皆 chang 所有，repo 外）：
  - `/home/chang/whisper-local`（1.8 GB，兩個追蹤器共用）：`venv/`（266 MB）、`hf/`（1.6 GB，`HF_HOME` 指向此處）、`transcribe.lock`（互斥鎖，由呼叫端行程持有）、`install.log`、`offline_test.py`、`test.log`。
  - `/home/chang/fallback-verify`（244 KB）：驗證產出。`EP719-local-A.md`（本機版逐字稿）、`EP719-colab-refactor.md`（Colab 版）、`A-driver.log`、`A-time.txt`、`A-monitor.log`、`fv_driver.py` 等。
  - `/home/chang/whisper-bench`（4.7 GB）：先前的效能實測，是否刪除待使用者決定。
- `/home/chang/whisper-local` 重建方式（依 A1 實查：`install.log`、`/tmp/wb_setup.sh`、`pyvenv.cfg`、`uv pip freeze`；以 chang 身分在 A1 上做；ARM 的 uv 是 `/usr/local/bin/uv`，不要用 `~/.local/bin` 的 uv、python3.11、python3.12，那些是 x86 版會 segfault）：
  1. `mkdir -p /home/chang/whisper-local && cd /home/chang/whisper-local`
  2. `/usr/local/bin/uv venv --python 3.11 venv`（現有 venv 是 uv 0.13.6 建的 CPython 3.11.18 aarch64）
  3. `/usr/local/bin/uv pip install --python venv/bin/python faster-whisper opencc-python-reimplemented`
     現有版本：faster-whisper 1.2.1、ctranslate2 4.9.1、av 18.1.1、opencc-python-reimplemented 0.1.7、onnxruntime 1.32.0、tokenizers 0.23.3、huggingface-hub 2.5.0（共 24 個套件，`install.log` 有全表）。要完全重現可指定這些版本。
  4. 模型快取放 `hf/`：目錄 `hf/hub/models--mobiuslabsgmbh--faster-whisper-large-v3-turbo/`，snapshot 內有 `config.json`、`model.bin`、`preprocessor_config.json`、`tokenizer.json`、`vocabulary.json`（約 1.6 GB）。**當初的下載指令未查到**；依 faster-whisper 的做法，在可連網時以 `HF_HOME=/home/chang/whisper-local/hf` 執行 `venv/bin/python -c 'from faster_whisper import WhisperModel; WhisperModel("large-v3-turbo", device="cpu", compute_type="int8")'` 應會下載同一個模型（此指令未實跑驗證）。
  5. 驗證：現有 `offline_test.py` 是離線載入模型並轉 EP719 的 30 秒片段（讀 `/home/chang/whisper-bench/EP719.mp3`，刪 whisper-bench 前要先改路徑），以 `HF_HOME=/home/chang/whisper-local/hf HF_HUB_OFFLINE=1` 執行；`test.log` 記錄當時結果（載入 3.0 秒、轉錄 53.4 秒、峰值 1669 MB）。程式自己也有離線預檢，不通過時備援停用，原因印在 daily.log。
- 實測（A1 整集強制備援，EP719 音檔 3037 秒，UTC 05:37–06:27，cron 等效環境，假 colab 一律非零，直接呼叫 `whisper_transcript`）：
  - 結果：Colab 路徑丟例外 → 進本機備援 → 下載音檔 0.4 秒（49 MB）→ 轉錄完成，結束碼 0；`info` 為 channel=local、model=large-v3-turbo。
  - 總耗時 2942 秒（49 分 02 秒），即時倍率 0.97（ADR 原以 5 分鐘片段外推為 1.14）。
  - 峰值記憶體 4,013,728 kB（約 3.83 GiB，載入模型後 30 秒內到達），一般運轉約 1.4–1.6 GB（ADR 原以片段量到 2.5 GB，偏低）。CPU 約 175%；子行程 nice 19、`HF_HUB_OFFLINE=1`；鎖由呼叫端行程持有。
  - 品質：標頭格式與 Colab 版一致（只有模型名不同）；簡體特有字 0 次；與 Colab large-v3 版在三個 5 分鐘視窗相似度 0.946／0.953／0.926；最後時間戳 50:30，涵蓋整集。
  - `COLAB_BIN` 指向不存在路徑時：`find_colab()` 不檢查檔案存在，仍進入 `whisper_transcript`，丟 `FileNotFoundError` 後走本機備援，行為正確。
  - 驗證後檢查：A1 repo `git status` 為空、仍是 584157d；沒有 `.last_fallback.json`／`.last_failed.json`；無殘留行程；真正的 `colab sessions` 無任何 session；沒有發出 Telegram。
- 審查：當天審查 MCP（codex-bridge）故障，改用 Codex CLI 唯讀審查（`codex exec -s read-only`，提示檔含審查要求、ADR 與固定 diff）。gooaye 四輪後通過（基準 068d428）；chu 一輪通過。審查工具之後已改為本機修補版，說明在 `C:/CLAUDE/ops/13-review-tools.md`。留一項 minor 未修：以子字串比對 `colab sessions` 輸出中的 session 名稱（例如 `chu-ep44` 對 `chu-ep442`），結果偏保守，判成「無法確認已關閉」而不啟動本機備援。
- 已知差異與未處理：
  - 本機版分段很粗：104 個時間戳行（約 30 秒、近 200 字一行），Colab 版 1869 行短句；標點多為半形；抽到一處專有名詞差異（「旺幽家居」對「旺優家居」）。去時間戳後總字數相近（19669 對 20108），文字分析不受影響；依行切分的用途在備援集數上粒度不同。
  - 轉錄中途整個行程被 SIGTERM／kill 時，`/tmp/gooaye-local-*` 暫存音檔（約 49 MB／集）不會清掉（清理在 `finally`，被訊號直接終止時不執行）；鎖隨行程結束釋放、不殘留子行程。TimeoutExpired 屬例外路徑，會正常清理。
  - 備援期間 A1 其他服務受到的影響沒有量。
- 尚未驗證：真正由 cron 觸發的排程（下一次 2026-12-05 週六 UTC 09:05）；「Colab 逾時後 stop／確認 session 關閉」路徑只有單元測試；chu 的備援尚未部署。
- 下一步：12-05 排程後看 A1 `data/daily.log` 與 `colab sessions`，確認第一次 cron 觸發的一輪正常（含 `run_vm.sh` 的鎖不誤略過）；若走了備援，確認 Telegram 通知與 `episodes.json` 的 `via=whisper-local`。chu 部署步驟見其 HANDOFF。

## A1 排程找不到 colab、延遲集數漏推播已修（2026-12-03，Claude Code）
- 現況：語料到 EP719，EP710–EP719 的摘要都已推到 Telegram；A1 排程照常（台北週三／六 17:05、20:05）。
- 事故：A1 cron 的 PATH 只有 `/usr/bin:/bin`，`colab` 在 `~/.local/bin`，`find_colab()` 只查 `COLAB_BIN` 與 PATH，所以 11-25 起 EP717、EP718、EP719 每次排程都印「找不到 colab CLI」（daily.log 共 12 次），沒有任何告警，使用者一週後才發現。11-22 的驗證是用完整路徑跑 `colab whoami`，沒測到 `shutil.which`。
- 另一個洞：`daily.py` 只推播發布日 5 天內的集數，11-22 補跑的 EP710–EP714 因此從未推播。
- 修法：
  - 程式（commit 57999e6）：`find_colab()` 加 `~/.local/bin/colab` 後援；推播視窗改為 `NOTIFY_WINDOW_DAYS = 30`；`analyze.py` 把最終失敗的集數寫到 `data/analyses/.last_failed.json`（已 gitignore），`daily.py` 讀後發一則 Telegram 告警並刪檔，告警失敗不中斷後續流程。
  - 主機：chang 的 crontab 頂端加 `COLAB_BIN=/home/chang/.local/bin/colab`（原 crontab 備份 `~/crontab.bak-20261202`）。程式已有後援，這行是雙保險；chu-podcast-tracker 尚未改程式，目前靠這行找到 colab。
  - 不要把 `~/.local/bin` 加進 cron 的 PATH：該目錄的 `uv`、`python3.11`、`python3.12` 是 x86 版，在 A1 上會 segfault。
- 驗證（都在 A1，以 `env -i HOME=… PATH=/usr/bin:/bin` 模擬 cron）：
  - 帶 `COLAB_BIN` 跑 `run_vm.sh`：EP719、EP717 完成（commit 4681312）；EP718 該次遇 Colab 配置 T4 回 `Service Unavailable`，屬 Colab 端暫時性錯誤。
  - 拉到 57999e6 後、**不帶** `COLAB_BIN` 跑 `run_vm.sh`：EP718 完成並自動推播（commit ccec79d）；`find_colab()` 回 `/home/chang/.local/bin/colab`。
  - 手動補推：`notify.py EP710 EP711 EP712 EP713 EP714`、`notify.py EP717`，皆回「已推播」。
  - 告警通道：在 A1 放一份假的 `.last_failed.json` 呼叫 `daily.alert_failures()`，實發一則測試訊息、檔案隨後被刪。
  - 每次跑完 `colab sessions` 皆無活動 VM。
- 未在 A1 實測的部分：30 天視窗（EP718 剛好落在舊的 5 天內）與 `analyze.py` 寫 `.last_failed.json`（這次重跑沒有失敗），這兩項只有本機假資料測試與讀碼。
- 後續（同日）：commit 7e62793 讓 `alert_failures()` 刪除告警標記失敗時不中斷主流程（Codex 審 chu 同一段時指出）。chu-podcast-tracker 已套用同一修補（該 repo 8b8f06a）並補推完成，見其 HANDOFF。
- 待辦：`analyze.py` 的 `if "429" in str(e) ...: break` 只看原始例外、不看 Whisper 備援的例外，備援被限流時不會停批（既有邏輯，Codex 審查指出；A1 強制 Whisper 模式不走這條路）。

## Whisper 備援通道已實作（2026-11-22，Claude Code）

### A1 已切為 Whisper 模式並補跑完成（2026-11-22 深夜）
- A1 `.env` 設 `GOOAYE_TRANSCRIBER=whisper`（ffmpeg 缺失、使用者決定不裝，只走 Whisper＋Haiku）。
- 補跑 EP710–EP716 共 7 集全部 ✅（whisper-colab/large-v3+claude-haiku-5-5），commit 15b1ed3；chu 同批 9 集亦完成。
- Colab 結餘 597.81 units（補跑前 599.02，7＋9 集約 1.2 units）；`colab sessions` 無活動 VM。
- 抽查 EP715：只抓到 1 檔標的（NVDA），逐字稿 1278 行、主題與原音相符（Jensen 不在的第一次 Earnings Call）；Whisper 輸出為簡體中文，Haiku 分析仍是繁體，可接受。
- 新增 `scripts/transcribe_whisper.py`（本機呼叫 `colab run --gpu T4`）、`scripts/colab_whisper_job.py`（Colab 端 faster-whisper large-v3，含三個 Colab 環境修補）；`analyze.py` 加 `GOOAYE_TRANSCRIBER`／`GOOAYE_WHISPER_FALLBACK`、`analyze_via_whisper()`，gemini 通道遇 429／RESOURCE_EXHAUSTED／403／PERMISSION_DENIED／billing 自動備援。設定說明見 AGENTS.md「轉錄通道」與 `.env.example`。
- EP678 驗證：53 分鐘音檔 T4 轉錄 616 秒、全程 685 秒、約 0.2 運算單位；漢字數 19228（Gemini 音訊版 19614），內容一致。
- ✅ **A1（Oracle VM）colab CLI 已安裝並完成認證（2026-11-22 14:30 UTC）**：chang 帳號 `~/.local/bin/colab` 0.8.0；token 存 `~/.local/share/python_keyring/keyring_pass.cfg`（600，明文）；`PYTHON_KEYRING_BACKEND=keyrings.alt.file.PlaintextKeyring` 已加到 `~/.bashrc` 與 crontab 頂端（原 crontab 備份 `~/crontab.bak-20261122`）。以 `env -i` 模擬 cron 環境執行 `colab whoami` 可直接認證。~~A1 的自動備援自此生效。~~（2026-12-03 更正：這次驗證用的是完整路徑，cron 下 `find_colab()` 其實找不到 colab，排程到 12-03 修復後才真正生效，見最上方段落。）
  - 雷：chang 的 `~/.local/bin/uv` 是 x86-64 二進位，在 aarch64 上 segfault；A1 上 uv 一律用 `/usr/local/bin/uv`。
  - 若 token 失效需重登：`sudo -u chang env PYTHON_KEYRING_BACKEND=keyrings.alt.file.PlaintextKeyring colab sessions`，印出授權網址後任何瀏覽器登入，把授權碼貼回同一個終端（複製貼上流程，不需 gcloud 或本機瀏覽器）。
  另：transcribe_whisper 已固定 session 名 `gooaye-<key>` 並在 finally 補 `colab stop`，本機程序被殺不會留 VM（2026-11-22 測試時曾因中止 colab run 留下一台 T4，手動關閉）。未完成前 A1 的 Whisper 備援不會生效（colab_available() 為 False 時維持原本 429 停批行為）。
- Vertex 到期切換程序：A1 的 `.env` 加 `GOOAYE_TRANSCRIBER=whisper`；或刪 `vertex-sa.json` 讓自動備援接手（免費層 429 時改走 Whisper）。文字分析預設用 `GOOAYE_GEMINI_KEY`（有 vertex-sa.json 則走 Vertex）。
- 文字分析已對真實 API 驗證（2026-11-22，A1 上走 Vertex 通道）：`analyze.py --ep EP678 --from-transcript` 11.8 秒回傳合法 JSON，欄位齊全、無 transcript 殘留；tickers 7 檔（ADI/ALAB/APH/CRDO/META/NVDA/3231），與音訊版交集 5 檔，industries 5 個。
- ⚠️ 免費層金鑰仍失效：本機與 A1 的 `.env` 內 `GOOAYE_GEMINI_KEY` 指紋相同（2026-07 版），對 generativelanguage API 回 401 ACCOUNT_STATE_INVALID（綁定服務帳號已刪除）。A1 有 `vertex-sa.json` 所以日常不受影響；Vertex 到期後若走免費層需先換新金鑰到 A1 `.env`。

- **文字分析預設改 Claude Haiku 5.5（2026-11-22）**：Whisper 路徑的 `analyze_text_only` 由 `GOOAYE_TEXT_MODEL` 選模型（`claude-haiku-5-5` 預設／`claude-sonnet-5-5`／`gemini`），`claude_text()` 以 urllib 直呼 Messages API；`--text-model` 可單集覆蓋。Gemini 音訊路徑不動。`analysis_source` 現為 `whisper-colab/large-v3+<實際模型>`。
  - EP678 實測：Haiku 5.5 $0.0043、19.5 秒，標的 6 檔、與音訊版交集 5、無幻覺；Sonnet low $0.068、13.3 秒，交集 6；Gemini 文字版曾幻覺 3231。
- ✅ ANTHROPIC_API_KEY 已於 2026-11-22 部署到本機與 A1 的 `gooaye-tracker/.env`（自 ai-hedge-fund 複製，兩專案共用同一把、用量合併計算；sha256 前 8 碼 41fd1c6d）。A1 以 `analyze.py --ep EP678 --from-transcript` 實跑 Haiku 5.5：10.7 秒、input 25,873／output 1,883 tokens、欄位齊全、tickers ADI/ALAB/APH/CRDO/META/NVDA。Whisper 備援全鏈路（Colab 轉錄 → Haiku 文字分析）在 A1 已可用。

> ⚠️ **2026-10-09 GCP 專案刪除**：使用者已刪除兩個 Google 帳號的全部 18 個 GCP 專案，並將自行重建、取得新金鑰（約 2026-11-08 前可 `gcloud projects undelete <id>` 還原，專案 ID 不可重用）。下文的專案 ID、服務帳號、Vertex 試用到期日與金鑰都是刪除前的紀錄；專案清單與新金鑰要放回的位置見 `C:\CLAUDE\專案-投資\HANDOFF-hetzner.md`。主機上的 `vertex-sa.json`（`civil-ra-505506` 的 civil-rag-vertex 服務帳號）已失效，換新金鑰前排程會失敗；「2026-10-11 到期」不再適用。


> ⚠️ **2026-10-09 本機排程刪除**：使用者已刪除本機 Windows 工作排程器的自有排程，GooayeDaily、GooayeWebSync 不再執行。Hetzner cron 不受影響。下文的排程時間與「已註冊／運作中」字樣是刪除前的紀錄。定義備份在 `C:\CLAUDE\tools\scheduled-task-backup-20261009\`，還原用 `schtasks /create /tn <名稱> /xml <檔>`（`Enable-ScheduledTask` 已無效）；現況見 `C:\CLAUDE\專案-投資\ROUTINES.md`。


## VM push 被 GitHub 擋下已解除（2026-10-14，Claude Code）
- 現況：VM 走新帳號 Vertex（`project-8d62b62d-b445-4443-b61`，gemini-3.8-flash，global），EP705 分析＋推播正常。
- 事故：10-10 換金鑰時舊檔改名 `vertex-sa.json.bak-20261010-deleted-project`，`.gitignore` 只排除精確檔名、
  `run_vm.sh` 又是 `git add -A` → 被 commit（851861d）。公開 repo 的 push protection 擋下（金鑰未外流），
  VM ahead 2、公開儀表板停在 10-07。
- 修法（使用者同意）：備份檔移到 VM `~/.key-backups/`；`.gitignore` 改 `vertex-sa.json*`；兩個未推 commit
  以 `reset --soft origin/master` 重整為 2e8e897 後一般 push；Pages build 2e8e897 已上線含 EP705。
  VM 留有含舊 commit 的本地分支 `backup/pre-secret-fix-20261014`（只在 VM、勿 push），確認無誤可刪。
- chu-podcast-tracker（私有 repo）同一備份檔曾推上 origin（dfb983e），已於 d92bf05 移除追蹤（未改寫歷史），見該 repo HANDOFF。
- ⚠️ 自動化之外：粉絲站逐字稿同步（GooayeWebSync 已隨本機排程刪除）與六類抽取／RAG 仍停在 EP692 附近。

## Vertex 通道復活＋模型改 3.8-flash（2026-09-03 晚，Claude Code）
✅ VM 音訊分析改走 **Vertex**：借用 civil-rag 試用專案的服務帳戶，複製到
`~/gooaye-tracker/vertex-sa.json`（chang:600，.gitignore 已排除）；analyze.py 偵測到即自動切換。
✅ `analyze.py` MODEL 改 **gemini-3.8-flash**（使用者指定，Vertex canary 驗證可用）。
✅ VM 補裝 ffmpeg（Vertex 通道壓 24k 音檔必需，先前缺此檔失敗）。
✅ EP693 端到端驗證通過：9 檔標的、3 個產業、Telegram 已推播，693 集全數入庫。
⚠️ **civil-rag 的 Vertex 試用 2026-10-11 到期**，到期後本管線同步斷線；屆時要嘛儲值
AI Studio 換回 `GOOAYE_GEMINI_KEY` 通道（刪 vertex-sa.json 即退回），要嘛換新 Vertex 專案。
⚠️ VM 上 `civil-rag` 服務照使用者指示完全未動（模型仍 3.7-flash）。

## 語料補到 EP692＋VM Gemini 額度耗盡（2026-09-03，Claude Code）
⚠️ **VM 音訊分析管線自 EP684 起全數 429**：Gemini 回 `prepayment credits are depleted`
（AI Studio 預付額度用完，非免費層日限）。cron 仍每週三/六跑、每次 commit「彙整 683 集」
但零新增。**要恢復音訊管線需使用者到 https://ai.studio/projects 儲值或換金鑰**；
在那之前本機可用文字管線補（本次做法，見下）。EP693 粉絲站尚無逐字稿，仍待分析。

本次做的事（全部冪等，可重跑）：
1. 本機 repo rebase 到 origin/master（VM 13 個 daily commit）。
2. `fetch_web_transcripts.py` → `data/transcripts_web/` 684→**692 集**。
3. 重抓 `data/external/wmrs/transcripts.json.br` 覆蓋打包檔（→692 集，舊檔 .bak）。
4. `extract_extras.py --provider deepseek` 抽 EP681-692 六類（12 集零失敗）。
5. `analyze_text.py --provider deepseek --ep EPnnn` 逐集補 EP684-692 標的分析
   （腳本只吃 `--ep` 單集或 status=skipped，pending 集要用 for 迴圈逐集指定）。
6. `aggregate.py` → **692 集／762 檔標的／760 個產業**；`build_dashboard.py` 已更新。
7. `build_rag_chunks.py` → `rag_build_index.py`（OpenRouter bge-m3）：**51,661 塊、向量 100%**
   （transcript 24,301／analysis 10,198／extras 17,162）。

✅ **本機排程 GooayeWebSync 修好**：repo 搬到 `專案-投資\` 後兩支 .bat 的 `cd` 仍指舊路徑，
每晚 23:00 都失敗（LastTaskResult=1），逐字稿卡在 EP684 一個月。本次 commit 路徑修正，
手動 Start-ScheduledTask 驗證 result=0、log 正常寫入。

## Embedding 災備已實作＋RAG 補到 EP682（2026-07-27）
⚠️ **NIM `baai/bge-m3` 目前故障中（HTTP 500）**；候選表第二個 `nvidia/llama-3.2-nv-embedqa-1b-v2`
已下架（410 Gone），只剩 `nvidia/nv-embedqa-e5-v5` 可用——但**那是不同模型、向量空間不相容，不可混用**。

✅ **災備路線從「文件查證」升級為「實測＋已實作」**。`scripts/rag_build_index.py` 新增兩個環境變數
（預設仍走 NIM，未設定行為完全不變）：
```bash
GOOAYE_EMBED_URL="https://openrouter.ai/api/v1/embeddings" \
GOOAYE_EMBED_KEY_ENV="OPENROUTER_API_KEY" python scripts/rag_build_index.py
```
**三家供應商實測等價**（取庫內 3 塊已有向量的文字重嵌，與庫存 float16 向量比餘弦）：
| 來源 | 餘弦 vs 庫存 |
|---|---|
| OpenRouter `baai/bge-m3` | 0.999987 / 0.999988 / 0.999982 |
| 本機 sentence-transformers `BAAI/bge-m3` | 0.999987 / 0.999988 / 0.999984 |

差異僅 float16 量化雜訊 → **新舊向量可混用，不必全庫重嵌**。優先序＝OpenRouter（不吃 RAM）
→ 本機（完全不依賴 API，模型 2.2GB，`sentence_transformers` 本機已裝、bge-m3 已快取）。

✅ **RAG 已更新**：50,600 → **50,790 塊，向量 100%**（190 筆新向量走 OpenRouter 補完）。
- 結構化層（industry/market_view/quote/summary/ticker）＝ **EP682**
- 逐字稿層（transcript/qa/joke/chat/wisdom/macro）＝ **EP680**（粉絲站尚未出 EP681/682 稿，非錯誤）
- ⚠️ **`extract_extras.py` 讀的是 `data/external/wmrs/transcripts.json` 打包檔，不是 `data/transcripts_web/`**。
  `fetch_web_transcripts.py` 只寫 .md、**不更新該打包檔** → 補新集數前必須先重新下載
  `{SITE}/transcripts.json.br` 覆蓋它，否則會顯示「待抽取 0 集」。本次已更新至 680 集（舊檔留 .bak）。

## 第一篇公開文章（2026-07-27）
`docs/article-01-podcast-to-database.md`——〈我把 682 集《股癌》變成資料庫…〉，約 3,900 中文字。
定位：GitHub Pages 正本 + FB 導流；漏斗式（前 20% 零門檻、後 80% 技術）。
**立場引用一律停在 2022 年**（避投顧法灰帶）。開場＝航運 38 次零看多；第二例＝PLTR 2022 空窗 574 天。
✅ 作者校準已完成（2026-07-27）：
- 第六節 LUMN 段**已改為真實版本**——誤植不是自己主動審計發現的，是分享儀表板後
  **群組朋友一眼看出代號有出入**才回頭全數審計。整段邏輯改成兩層教訓：
  表層＝驗證不能只驗格式要驗事實；底層＝**當時根本沒有「驗事實」這個步驟**，靠運氣。
- 第六節 NIM 降速的心理描寫，經作者確認**符合實際感受**，保留。
- 第二節動機經作者修訂後保留（原句「前者訂閱一下就好」→「前者只要聽最新的幾集就好」）。
⚠️ 文內數字綁 EP682／50,790 塊，已加「數據截止」聲明；日後重測需同步更新。
⚠️ 尚未做：GitHub Pages 呈現（目前只是 repo 裡的 .md）、FB 導流貼文、儀表板截圖。

## 分身 LLM 選型對測（2026-07-14）
同題人格測試（記憶體擁擠度問答＋真實檢索塊）：**NIM deepseek-v4-pro 勝**（18秒、
口語還原高、繁中零污染）；qwen3.5-397b-a17b 淘汰（35秒、漏簡體字「定价/这样」、
markdown 排版、800 token 未收尾）；GLM-5.2 未參測（端點卡死中，恢復後可再試）。
分身路由＝NIM v4-pro 主力（timeout 40s）→ DeepSeek 官方備援，同血緣聲線一致。

## 股癌 AI 分身 = 🛑 已下線（2026-08-07，改為只保留本機使用）
> **現況**：VM 上 `gooaye-twin` 已 `systemctl stop` + `disable`，port 8788 無監聽；
> GCP 防火牆規則 `allow-https-gooaye` 已刪除，公開端點不再可用（Caddy 路由刻意保留未動）。
> 資料完全保留（`~/gooaye-tracker` 662MB，含 RAG 索引 436MB），要復原：
> `sudo systemctl enable --now gooaye-twin` ＋重建防火牆規則。
> 下線理由：對外流量極低（3 週僅個位數 /chat 請求），且 Hermes VM 整體遷往 Hetzner。
> ⚠️ 週三/六 17:05+20:05 的 gooaye-tracker 分析 cron **不受影響**，是獨立 crontab job。

以下為下線前的架構紀錄（保留供復原參考）：
手機/電腦開 dashboard「AI 分身」分頁 → 輸入通行碼 `主委現在有脖子` → 對談。
- 後端：Hermes VM systemd `gooaye-twin`（FastAPI:8788）＋Caddy TLS，端點
  `https://35-254-138-132.sslip.io/gooaye`（實際 35-254-238-132）。RAG 檢索＋人格提示
  ＋LLM（NIM deepseek-v4-pro 主力→DeepSeek 官方備援）。每 IP 10 則/分限流。
- 端到端實測通過：401 認證、繁中口語回覆＋8 筆集數出處、channel=nim。
- ⚠️ 事故教訓（2026-07-14）：VM SSH 逾時**不是防火牆**，是 sshd 卡死/資源→單純重啟即解
  （曾誤判為 ufw 自鎖，幸被安全機制擋下）。真正缺的是 GCP 從未開 80/443→已建規則
  `allow-https-gooaye`（tcp:80,443 from 0.0.0.0/0）。Caddy 憑證因開埠前失敗 5 次觸發 LE
  限流，窗口過後重啟即發證成功。通行碼中文→標頭需 encodeURIComponent/unquote。
- 通行碼安全：梗語、圈外難猜；要更嚴改 .env GOOAYE_TWIN_TOKEN 一行＋重啟服務。

## RAG 系統 = ✅ 最終完成（2026-07-14 01:10）
**50,695 塊全量入庫、向量 100%、孤兒已清**。六類抽取 678 集全完成（DeepSeek 官方，
零失敗，成本 ~US$3）。各類：transcript 23,751/qa 4,669/ticker 4,158/wisdom 3,897/
joke 3,473/chat 3,454/industry 2,578/quote 2,016/macro 1,350/summary 678/market_view 671。
查詢：`python scripts/rag_query.py --q "..." [--kind --category --symbol --industry --stance
--since --until --ep] [--mode keyword|semantic|hybrid]`。
維運：新集數由 VM 排程產分析；六類抽取與 RAG 更新目前**手動**（extract_extras.py
--provider deepseek → build_rag_chunks.py → rag_build_index.py，全冪等），可併入 run_vm.sh（選配）。
下一步選配：接進 gooaye-perspective skill 的 Step 2（讓分身引用本機檢索回答）。

## 六類抽取整合進 RAG（2026-07-14，整合 agent 交付）
✅ `scripts/build_rag_chunks.py`／`rag_build_index.py`／`rag_query.py` 已擴充，
把 `data/extras/EPxxx.json` 六類（qa/chat/joke/wisdom/macro，ads 依上一條政策排除）
切塊進 `data/rag/extras_chunks.jsonl`，一語意單位一塊、id 格式 `EPxxx-x-{kind}-{序號}`。
- `chunks` 表新增 `category` 欄（nullable，ALTER TABLE 相容既有 db，非破壞性）。
- `rag_query.py` 新增 `--category`（子字串比對）；`--kind` 新增 qa/chat/joke/wisdom/macro
  （不含 ad，見上一條政策）；extras 六類的 metadata 段顯示 category 而非 symbol/stance。
- 交付時跑過一輪 build→index，49,687 塊、embeddings 全補齊（NIM 間歇 500 錯誤但重跑會
  自動補完，非阻塞）。**注意**：交付前發現 `scripts/build_rag_chunks.py` 已被另一個
  session（同一工作目錄）依「業配不進 RAG」政策改過並 commit（d9ea877/6278698），
  本次交付是在該版本基礎上補上 index/query 層，未動搖該政策。
- 觀察到 `scripts/_post_extras.py`（未進版控的滾動看門腳本）：每 10 分鐘偵測抽取批次
  進度，偵測到本次交付（extras 支援）後會自動接手跑 build→index 直到批次 ALL_DONE，
  期間會檢查 `rag_build_index` 是否已在跑以避免撞寫；本次交付未改動該檔，僅供知悉。
- 之後抽取批次持續完成新集數時，重跑 `build_rag_chunks.py`→`rag_build_index.py`
  即可增量補齊（冪等，已驗證兩次重跑 chunker 輸出逐位元組一致）。

## RAG 整理政策（2026-07-14 使用者指示）
- **業配（ad）不進 RAG**：切塊層排除、庫中 508 塊已清（含向量與 FTS rebuild）；
  原始 sponsor 紀錄留在 data/extras/ 備查。日後改政策把 build_rag_chunks.py 的
  ads 段落還原即可。

## Embedding 災備路線（2026-07-14 查證）
主通道=NIM `baai/bge-m3`（免費）。若 NIM embedding 卡死（比照 GLM-5.2 前例）：
OpenRouter 2025-11 起支援 embeddings（`https://openrouter.ai/api/v1/embeddings`，OpenAI 相容格式），
**模型清單含同款 bge-m3** → 換 URL＋OPENROUTER_API_KEY 即可接續現有向量不必全庫重嵌；
成本 ~$0.01-0.02/M tokens（全庫重嵌也才 ~$0.3、日常增量趨近 $0）。
換「不同」embedding 模型才需要全庫重嵌（向量空間不相容）。

## 美股ticker代號誤植審計（2026-07-13）
✅ 用 `data/external/wmrs/transcripts.json`（678集逐字稿）比對全庫美股ticker，
修正 51 筆誤植（39集）→ `git 962fd7f`。報告見 `data/audit_us_symbols.md`。
兩類主因：(1) symbol欄位誤填公司全名而非真實代號（如 Qualcomm→應為QCOM）；
(2) 少數集數用了錯誤但真實存在的代號（如 LUMN 誤植為 Lumentum，LUMN實為
不相關的 Lumen Technologies，真實代號應為 LITE）。已跑 aggregate/build_dashboard/
build_rag_chunks，tickers.json 807→782檔（消除孤兒重複）。
⚠️ 14 筆待裁決未動（私人公司如SpaceX/Anthropic無代號、非美股market誤標如CATL/
Hynix/Kering）清單在報告內，需使用者拍板是否處理。
⚠️ 未跑 rag_build_index.py（避免撞embedding背景程序寫gooaye.db），索引更新待下次整合。
⚠️ 發現 EP565.json 的 tickers 是扁平字串陣列而非物件陣列（既有schema異常，僅1集），
本輪未修，記錄提醒。

## 網路逐字稿源（2026-07-13）
✅ 發現粉絲站 **whatmkreallysaid.com**：678 集全集逐字稿，站方以 `transcripts.json.br`
單檔打包（前端搜尋用），一個請求全拿。已寫 `scripts/fetch_web_transcripts.py`
一次性入庫 678 集 → `data/transcripts_web/`（38MB）。
- 本機排程 **GooayeWebSync**（每日 23:00，`run_web_sync.bat`）增量同步：先抓輕量
  episodes.json 比對，無新集數不下載大包；log 在 data/web_sync.log。
- ⚠️ 版權雷區同 data/transcripts/：**僅存本機、已 gitignore、絕不能進公開 repo**。
- 影響：全歷史 518 集不再需要 Gemini 音訊轉寫（原「綁計費衝刺」方案作廢）；
  自產 transcripts/（Gemini）與站方 transcripts_web/ 並存，前者含 [mm:ss] 時間戳、
  後者是站方清洗過的段落格式。分析管線（analyses/ 產業個股立場）不受影響、照舊。

## 排程遷移 Hermes VM（2026-07-13）
✅ 生產排程改在 **Hermes VM**（hermes-gw, 35.254.238.132, chang 使用者）：
   cron `5 17,20 * * 3,6`（台北時間週三/六 17:05＋20:05 補漏；股癌約 16:00 上架）
   → `~/gooaye-tracker/run_vm.sh`（pull→分析→commit→push），log 在 VM data/daily.log。
- VM 端：venv `.venv/`、金鑰 `~/gooaye-tracker/.env`＋`~/.claude/telegram.env`（皆 600）、
  push 走 deploy key（repo 設定 hermes-vm-daily-push）。
- 本機 GooayeDaily 排程**已停用**（避免雙邊 push 衝突）；本機要手動跑先 `git pull`。
- 公開版 dashboard 由 VM 產出（無逐字稿連結）；本機看逐字稿直接開 data/transcripts/。
✅ 2026-07-13 使用者已解除專案帳單連結，免費層實測復活；vertex-sa.json 已刪，
   系統進入最終形態：VM 免費層全自動、$0 長期營運。

## 全歷史回填 = ✅ 完成（2026-07-13 晚）
678/678 集全數入庫（2020-02 開播起）：**807 檔標的、755 個產業**時間軸，公開儀表板已更新。
- EP1-518 走文字分析（wmrs 逐字稿）；EP519-678 為原 Gemini 音訊分析。
- ⚠️ 事故紀錄：NIM GLM-5.2 中途降速（60-90秒/集 → 5分/集，ping 90 秒無回應），491 集
  切 **DeepSeek 官方**（`analyze_text.py --provider deepseek`）收尾：7-12秒/集、零失敗、
  總成本 ~US$2.5。教訓=NIM 免費端點適合不趕時間的批次，趕進度用官方付費（快 40 倍）。
- 模型對比實測（EP518/EP534，詳見對話紀錄）：回填=DeepSeek官方最優；Gemini 3.5 Flash
  文字模式會幻覺台股代號（茂達→3012 錯，應為 6138），只留音訊管線用；抽取=v4-pro 召回
  遠勝 Gemini（22 vs 8 項）。
- RAG 切塊已自動重跑：analysis_chunks 10,044 塊（全 678 集）。

## RAG 語料切塊（2026-07-13，階段 1 完成）
✅ `scripts/build_rag_chunks.py`（sonnet 實作、haiku read-back 全過）→ `data/rag/`（gitignore，僅本機）：
- transcript_chunks.jsonl：23,751 塊（own 126 集帶時間戳優先、wmrs 552 集補），~700字/塊+100重疊
- analysis_chunks.jsonl：2,606 塊（摘要/大盤/標的立場/產業/金句 一語意一塊）
⚠️ NIM 全歷史回填完成後要**重跑本腳本**納入新增分析（analysis_chunks 會長到 ~9k 塊）。
下一階段待使用者拍板：embedding 模型、索引落點（本機 vs Hetzner 比照 civil-rag）、查詢介面。

## 公開發佈（2026-07-13）
✅ GitHub 公開 repo：https://github.com/jiawei0601/gooaye-tracker（MIT）
✅ 儀表板 GitHub Pages：https://jiawei0601.github.io/gooaye-tracker/data/dashboard.html
⚠️ **逐字稿僅存本機**（版權考量已從 git 歷史整批清除、gitignore 排除）——
   dashboard 的「📄 逐字稿」連結只在本機開有效，公開版 404 屬預期行為。
   絕不能把 data/transcripts/ 重新加入版控。
- 排程每日自動 commit＋push（run_daily.bat），公開資料每晚保持最新。

- 最後更新：Claude Code / 2026-07-12

## 任務 / 目標
追蹤台灣 podcast《股癌 Gooaye》（謝孟恭，每週三/六更新）：自動抓新集數 → Gemini 音訊
理解出摘要 → 記錄每集提及的產業與個股（含多空立場），累積成立場時間軸（比照
serenity-tracker 的模式）。每集處理完推 Telegram 摘要。

## 架構（一條管線）
RSS(SoundOn) → `fetch_feed.py`(episodes.json) → `analyze.py`(下載 mp3 → Gemini 2.5
Flash 直接吃音檔 → analyses/EPxxx.json) → `aggregate.py`(tickers.json / industries.json)
→ `build_dashboard.py`(dashboard.html) → `notify.py`(Telegram)。
`daily.py` 串全流程，`run_daily.bat` 給排程呼叫。

## 已完成
- 全套腳本（scripts/，只用標準庫 + google-genai）。
- feed 驗證：678 集全數入庫（RSS 含完整歷史），近 3 個月 26 集標 pending。
- Windows 排程 **GooayeDaily** 已註冊（每日 22:00，`run_daily.bat`，每次最多處理 4 集
  → 回填約一週自然補完，新集數優先）。
- 推播沿用 `~/.claude/telegram.env` 的 bot；回填靜音（只推發布 5 天內的集數）。

## Vertex 衝刺 = ✅ 完成（2026-07-13）
160/160 集全數完成（2025-01-01 起），排程已恢復。EP605 模型怪癖（MAX_TOKENS 空回應）
用「無逐字稿降級」處理，是唯一沒有逐字稿的 Vertex 集數（另 EP678 之前的 33 集也無）。
✅ 收尾完成（2026-07-13）：帳單已解除、免費層驗證復活、vertex-sa.json 已刪。
選配清理（使用者自便）：主控台刪 gooaye-vertex 服務帳戶與多餘的第三支 API 金鑰。

## 進行中 / 卡點
✅ 金鑰到位（2026-07-12，新版 AI Studio 金鑰為 **AQ. 開頭**，已填 .env）。
🔁 2026-07-12 晚間換到使用者的新帳號金鑰：新帳號不開放 gemini-2.5-flash，
   模型改 **gemini-3.5-flash**（analyze.py）。舊金鑰待批次收工後由使用者自行刪除。
✅ EP678 端到端驗證通過：摘要/產業多空/標的論點品質良好，Telegram 已收到推播。
🔄 回填加深到 **2025-01-01**（2026-07-12 使用者拍板）：已完成 34 集、剩 126 集。
   ⚠️ 實測新帳號免費層 = **20 次/天/模型**（GenerateRequestsPerDayPerProjectPerModel），
   夜間排程額度已對齊 20，預計 **約 7 天**補完（新集數優先、回填吃剩餘額度）。
   若想加速：可考慮第二模型分流（per-model 各有 20/天，如 gemini-3.1-flash-lite，
   品質稍弱）或短期綁計費，都需使用者拍板。

## 逐字稿（2026-07-12 加入）
✅ 同一次 Gemini 呼叫多輸出 transcript（不佔額度），獨立存 `data/transcripts/EPxxx.md`
（[mm:ss] 段落格式），dashboard 每集卡片有「📄 逐字稿」連結。
EP678 已實測：52分鐘全集 60 段 22,884 字、finish=STOP 無截斷（用舊金鑰+2.5-flash 驗證）。
⚠️ **3.5-flash 兩個實測坑已修**（2026-07-12，外部轉寫 110 分音檔踩到）：
1. 預設 thinking 會吃光 output token（65536 全燒在思考、正文剩 1 字）→ analyze.py 已加
   `thinking_budget=0`；2. 長音訊會陷入重複迴圈＋時間戳虛增 → 已加 `trim_loop()` 偵測
   截斷＋finish_reason 警告。首晚回填仍要抽查 2-3 集逐字稿結尾完整性。
⚠️ 既有 33 集（EP678 以外）沒有逐字稿；要補得重聽一次、每集佔 1 次額度，選配。

## 下一步
1. 看 `data/daily.log` 與 episodes.json pending 數，確認回填每日消化進度；
   抽查 3.5-flash 產出的逐字稿品質。
2. 選配：再加深到全歷史（2020 起 518 集 skipped）→ 改 BACKFILL_SINCE 後重標。
3. 選配：標的代號校正表（見雷區的 ASTS/ALAB 問題）。

## 關鍵決策 + 為什麼
- **不用 NotebookLM**：無公開 API，只能瀏覽器模擬，脆弱且違 ToS。等效方案 = Gemini API
  直接吃音檔（NotebookLM 底層同引擎），免費層額度夠（flash 250 req/day、250k TPM，
  一集約 10 萬 token，逐集間隔 30s）。詳見 docs/adr/0002。
- **不用 YouTube 字幕**：@Gooaye 頻道字幕已關閉（yt-dlp 與 youtube-transcript-api 雙重
  確認），免費字幕路線不通。
- **不做本機 whisper**：8GB CPU 筆電轉一集 ~30 分鐘，Gemini 幾分鐘且零本機負載；
  whisper 留作 Gemini 不可用時的備援。
- 金鑰教訓：**前綴不代表有效性**。環境變數的 `GEMINI_API_KEY` 與新版 AI Studio 金鑰
  同為 AQ. 開頭，前者 401、後者可用 → 程式不做前綴檢查，只認 .env 的
  `GOOAYE_GEMINI_KEY`（不撿環境變數，避免撿到 Antigravity 的無效憑證）。
- AI Pro 訂閱額度只作用於 AI Studio 網頁介面，API key 走獨立免費層（flash 免費層
  仍在）；專案不綁 billing → 打爆頂多 429、不會扣款。

## 雷區 / 別碰
- SoundOn 音檔 URL 帶 timestamp 參數會過期 → fetch_feed 每次更新 audio_url，別存死鏈。
- Gemini 免費層 429：analyze.py 已逐集間隔 30 秒，`--limit` 別開太大一次灌。
- 音檔用完即刪（50MB/集），別改成保留，磁碟會爆。
- 標的代號可能對錯：EP678 把 Astera Labs 標成 ASTS（應為 ALAB）。純聽音檔對代號
  有極限，重要標的下單前自行核對。
- 免責：AI 生成摘要與立場標籤可能有誤，非投資建議（dashboard 與推播已標註）。

## 怎麼跑 / 怎麼測
    cp .env.example .env   # 填 GOOAYE_GEMINI_KEY=AIza...
    python scripts/daily.py --limit 4     # 全流程
    python scripts/analyze.py --ep EP678  # 單集重跑
    start data/dashboard.html             # 看儀表板
