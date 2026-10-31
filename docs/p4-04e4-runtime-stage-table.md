# P4-04e4 — Run 專屬 Vertica staging 表與權限

Host controller 在已提交 staging 嘗試、已核對任務 lease 與 bundle 後，可呼叫 `p4_runtime_stage_table.provision`。此函式只接受 `etl_ai_p4_stage.stg_<Run UUID>` 與固定的 synthetic 欄位契約；表已存在時直接拒絕，保留現場供人工核對，不會重建或重播 Hop。

表由 lab administrator 建立。專用 `etl_ai_trial_runner` 僅取得該表的 `SELECT, INSERT`，`etl_ai_trial_verifier` 僅取得 `SELECT`，fencer 無 staging 表權限。建立後以三個角色做允許與拒絕的實體探測，且探測不得留下資料。資源、lab 身分與 6 GiB 暫時上限均須通過檢查。

Vertica 權限目錄會同時列出表擁有者 `dbadmin` 的固定完整權限。稽核只接受這筆精確的擁有者列，再檢查 runner／verifier 授權；其他可委派權限一律拒絕。

`p4_runtime_schema.py` 的重複稽核只接受能回溯至 PostgreSQL 不可變 staging 嘗試及 publication plan 的 Run 表，逐表檢查欄位、owner 與最小權限；沒有對應紀錄的 Vertica 表會拒絕。實體探測由 `make probe-p4-runtime-stage-table MANIFEST=...` 執行，必須先取得近期離線備份並完成隔離啟動還原驗證。成功時移除探測表，lab 停止且恢復 8 GiB RAM／16 GiB swap；失敗時保留表的現場並停止 lab。

本批仍未啟用 live 派工或 Hop 寫入。後續需把正式 Host stage 回呼接到此函式，並切換獨立 verifier、final writer、fencer；完整 P0 正反案例仍須在平台重跑。
