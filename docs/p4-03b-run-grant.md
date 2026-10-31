# P4-03b 不可變 Run 與單次授權

本批接續 S4 審核，建立 TRIAL Run 的不可變快照與 15 分鐘單次授權紀錄。Run 由 S4 核准衍生，客戶端只能送出核准 ID、指紋及 `If-Match`；候選 HPL／manifest、來源批次、testset／oracle／evaluation、連線 ID／版本和審核依據均由平台重新核對並寫入固定快照。每個 S4 核准最多產生一筆 Run；命令以 idempotency key 防重送。

授權資料列只允許 `ISSUED` 單向變成 `CONSUMED` 或 `REVOKED`；資料庫 trigger 阻止重設與刪除。這批僅提供 `eligible` 的即時資格重查，涵蓋授權期限、帳號版本（密碼重設後失效）、專案／環境 execute 與資料權限、S4 核准、候選產物、oracle、evaluation 及連線。真正消耗必須在 P4-04 寫入邊界，並綁定有效 queue task、worker epoch 和 lease；本批不呼叫 writer。

`POST /api/projects/{project_id}/jobs/{job_id}/runs` 預設回 `CAPABILITY_NOT_READY`。只有隔離測試明確設定 `ETL_AI_P4_RUN_ISSUANCE=enabled` 才能發出授權；live trial 未設定此開關且 queue 仍暫停。`GET /runs/{run_id}` 逐次檢查 operator、環境 execute 與資料讀取資格。回應明示 `dispatch_ready=false`、`write_authorized=false`。

資料結構見 `backend/app/migrations/029_execution_runs.sql`，實作見 `backend/app/execution_runs.py` 與 `backend/app/execution_run_api.py`，整合案例見 `backend/tests/test_execution_runs.py`。本批完成後 P4-03 仍須完成受保護派工、worker 綁定及操作畫面；P4-04 再完成原子消耗、Vertica APPEND 與 UNKNOWN 核對。

本地驗證：`make preflight` PASS（預估記憶體餘裕 3.53 GiB、磁碟 793.15 GiB）；`make check` PASS；`make test-p1` 334 項單元測試 PASS、154 skip，166 項隔離 PostgreSQL 整合測試 PASS，migration 與獨立資料庫還原 PASS。第一次完整跑測在還原時因舊測試資料庫的 512 MiB tmpfs 寫滿而中斷；已改為每次新建且結束移除的專用 Docker volume。重跑通過，回讀確認該 volume 已移除。還原測試目前驗證 schema 與既有非空來源／成果，**尚未以非空 Run／grant 資料驗證還原**，此項需在 P4-03 整合驗收補齊。
