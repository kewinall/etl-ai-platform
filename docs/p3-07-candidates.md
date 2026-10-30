# P3-07 不可變候選產物與失效規則

`POST /api/projects/{project_id}/jobs/{job_id}/candidates` 接收已保存的 `design_revision_id`、`environment_id`、`business_date`、`batch_code`，需要專案編輯與資料權限、該環境 `review` 或 `execute` grant，以及 `Idempotency-Key`。服務在同一交易內核對當前需求／設計版本、未失效的有效 S3 核准、來源合約、來源負責人確認、選用版本與原檔 SHA-256，再以固定範本重新編譯。沒有由客戶端上傳任意 HPL、SQL 或 script 的入口。

候選產物以 PostgreSQL 不可變列保存 HPL bytes、SHA-256、manifest、設計／編譯計畫／來源批次／S3 核准指紋。單件 HPL 上限 4 MiB，來源原檔每份上限 32 MiB；資料與產物摘要在同一資料庫交易提交，避免檔案與紀錄分別成功。既有專用 artifacts volume 繼續供原檔與其他成果使用。資料庫備份、表格摘要及獨立還原會包含這些 HPL bytes；非空還原 fixture 建立實際候選產物並核對摘要。

`GET /candidates/{id}` 每次重新確認目前 S3 核准、設計、編譯範本及來源選用摘要，回傳 `basis_current` 和阻擋原因；`execution_ready` 一律為 `false`。設計改版、核准失效、來源改選後，舊產物仍可在授權下下載作歷史檢視，但標示 `X-Candidate-Basis-Current: false` 與 `X-Execution-Ready: false`。下載逐次檢查專案資料權限及環境 grant，且核對 HPL bytes 與 manifest 摘要。P4 只能在再次檢查當前依據及受控綁定後，另行建立執行資格；P3 產物本身沒有派工、連線或寫入能力。

驗證：`make check`、`make test-p1`（包含新候選 API 整合與非空 HPL 備份還原）、`make test-hop-append-draft`、`make test-hop-fixed-drafts`。反例涵蓋未核准、跨專案與跨作業、撤權、同鍵異內容、審核失效、設計改版、來源改選、不可變列及下載存取。
