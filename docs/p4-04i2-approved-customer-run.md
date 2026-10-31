# P4-04i2 — 已審核客戶來源至 API Run 的界線

這批把 P0 的五列客戶 CSV／XLSX 放進平台真實 API 流程。測試建立來源契約、上傳原始 bytes、解析與來源擁有者確認，選定批次後保存設計，完成人工 COUNT_ROWS 意義確認、S2／S3 審核、手動正反 oracle、S4 審核與 TRIAL 連線啟用。之後由 operator 建立 API Run、排入持久佇列、消耗一次性 grant，將候選產物封存為該 Run 專用的 staging bundle。

CSV 和 XLSX 均驗證來源 SHA、來源列數 5、固定目的地 `etl_ai_p4_customer.region_counts`、連線 `aiserver_trial`、Run 專用 staging schema，以及 `staging_only=true`／`final_write_authorized=false`。正向 oracle 為北區 1、南區 2；反向 oracle 驗證來源欄位長度違約會被拒絕。測試使用隔離 PostgreSQL 和合成資料，未對 Vertica 執行寫入。

執行入口：`./scripts/test_integration.sh`。本批的完成條件是完整整合測試與非空備份還原通過，且同 commit CI 通過。後續要擴充受限多列 staging verifier、final writer、ledger 及獨立 verifier，對真正 Vertica 重跑 T02–T04。現有 `P4_RUN_SYNTHETIC_V1` 一列 writer 不得直接用來宣稱客戶聚合資料已發布。
