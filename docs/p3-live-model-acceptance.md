# P3-01 專用 ChatGPT 模型與佇列驗收

專用 `ai-model` 容器以 ChatGPT device login 啟用，不使用主機個人登入資料或 API key。Codex CLI 0.162.1 的 `login status` 將狀態寫在 stderr；模型服務在退出碼為 0 且 stdout 或 stderr 明確表示 ChatGPT 登入時才建立 Unix socket。API 與控制端不持有模型登入憑證。試用部署維持派工暫停。

2026-10-30 試用版本 `5f6a9fd5ec721e504b2891012cbd1af6e7523518` 的 GitLab CI #75 全部通過，release `20261029232738-9f4721fd` 已部署。`make smoke-p1` 確認八項服務、22 個 migration、ready 與匿名 API 401；部署前備份 `ec59689845f845a28c8149bcdb49840a.json`、部署後備份 `b784b2dd7cd24c818b0b9ceccc995977.json` 均完成驗證。`vertica-lab` 保持停止。

`make smoke-p3-model` 透過正式隔離 socket 對單筆合成需求呼叫 `gpt-6.1-sol`，要求有依據的 `AGGREGATE` 候選規則；通過證據在 `.state/evidence/smoke-p3-model-f7401c34014b429982aa726e4c17d5d0.json`。此入口不入列、不核准、不執行。

`make smoke-p3-queue` 以目前部署的固定 DB 映像建立內部、無公開埠的臨時 PostgreSQL，唯讀掛載專用模型 socket。測試先讓控制端在 socket 不可用時退出，驗證工作仍為 `QUEUED`；再由新程序透過真實模型領取同一筆合成輸入，驗證 `SUCCEEDED`、單一 epoch、不可變結果摘要、用量與依據，並確認不能重複領取。臨時資料庫測試後移除，不觸及試用業務資料。通過證據在 `.state/evidence/smoke-p3-queue-857d10e08a4b4cb0990ba00bbc8dec04.json`。此驗收測試需明確執行，平常 CI 不呼叫真實模型。

失聯不自動重播與 lease fencing 由 PostgreSQL 測試 `test_ai_queue.py` 的 `test_controller_keeps_unknown_transport_slot`、`test_confirmed_failure_releases_slot_but_unknown_never_does` 與 P1 `test_queue.py` 的重啟案例驗證。真實模型佇列測試確認正常完成路徑。P3 後續仍需候選提案的受權讀取／審核流程、固定 Hop 產生器與 SDM 預覽；本批沒有授予 AI 核准或 ETL 執行能力。
