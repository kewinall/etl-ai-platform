# P4-03c：Run 綁定的試用佇列

## 邊界

本批只建立 Run 與 HOP 佇列工作的綁定和 claim 前資格重查。`ETL_AI_P4_QUEUE_BINDING` 預設未啟用；隔離測試才設為 `enabled`。正式試用環境仍暫停佇列、未開放 Run 發行與 P4 派工。此批沒有 Vertica writer、grant 消耗、UNKNOWN 寫入核對或自動重排。

## 契約

- `030_p4_run_queue_binding.sql` 讓 `P4_EXECUTION` 工作必須具備唯一 `run_id` 與連線；資料庫複合外鍵保證 project、job、revision、environment、connection、requester 與不可變 Run 完全一致。其他工作不得帶入 Run 或連線。
- `POST /api/projects/{project_id}/queue` 使用 `purpose=EXECUTE`、`kind=HOP`、`run_id`。只有 Run 申請者可排入；原 `CONTROLLED_TEST` 請求與既有冪等摘要保持相容。同鍵同內容回原結果；同鍵異內容拒絕；不同鍵也不能把同一 Run 排入兩次。
- 排入與 claim 都重新核對 S4、證據、來源、候選成果、評估、連線、grant、帳號版本與當前專案／環境／資料資格。撤權或 grant 失效的待領工作標記為 CANCELLED；已 RUNNING 的失聯工作維持 UNKNOWN 並佔用全域 HOP slot。
- `scripts/p4_execution_gate.py` 由當前 P4 task 的 worker ID、epoch 與 lease token 取得 Run/連線／操作者範圍，額外檢查 ISSUED 且未過期的 grant、S4 核准與撤銷狀態、帳號版本及權限。結果仍明示 `write_authorized=false`。

## 驗證與後續

本批驗證清單：lint/OpenAPI、隔離 PostgreSQL 的跨範圍／冪等／唯一 Run、並行 claim、錯 lease、60 秒 UNKNOWN 保留 slot、撤權與 grant 撤銷；以**非空 Run、grant、queued task** 進行獨立資料庫及成果 volume 的備份還原。具體測試數與 pipeline／部署 digest 應以本批完成時的 handoff 為準。

P4-03 尚需受保護的操作畫面與授權撤銷操作，以及 P4-04 實際 writer 邊界的原子 grant 消耗、UNKNOWN 核對及 P0 正反 oracle 重跑。在這些條件驗收前，不得啟用 live P4 發行或派工。
