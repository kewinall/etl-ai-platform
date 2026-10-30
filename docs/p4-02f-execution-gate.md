# P4-02f 主機側執行前連線 gate

新增 `scripts/p4_execution_gate.py`，供後續 P4 受控 writer 在**每次**開始前呼叫。輸入固定為 project、environment、connection、actor 四個 UUID；先讀取該專案環境的連線參照，再從現行 PostgreSQL 檢查帳號仍啟用、operator 角色仍有效、該環境仍有 `execute` grant。連線必須是 TRIAL、固定 `vertica-lab:5433/AIServer`、`ACTIVE` 且有 `verified_at`。兩個 `secret_id` 對應的 runner/verifier 檔案必須存在於專用 0700 目錄、各為本人擁有的 0600 一般檔案，拒絕 symlink、錯誤帳號、空密碼與過大檔案。通過只回傳不含秘密的識別資訊；gate 不派工、不啟動 Vertica、不寫入資料。

本批用合成憑證驗證授權撤回、`REVOKED`、未驗證、目的地錯誤、缺少檔案、symlink 與寬鬆權限均被拒絕。P4-02f **只建立獨立 gate**：目前沒有 ACTIVE 參照，也沒有真實 runner 憑證檔；尚未把 gate 接入寫入 worker 或完成 P4-02 整體驗收。P0 專用 runner/verifier 密碼僅獲准在隔離測試即時讀取，不能因此建立長期副本。

操作入口（未啟用參照預期拒絕）：

```bash
python3 scripts/p4_execution_gate.py --project-id <PROJECT_UUID> --environment-id <ENVIRONMENT_UUID> --connection-id <CONNECTION_UUID> --actor-id <USER_UUID>
```

後續批次必須加入受控啟用與實際 worker 的即時 gate、測試失聯與撤權後拒絕，才能讓連線狀態代表可執行。回復本批可還原前一固定映像；不操作其他服務、不自動重播 ETL。

2026-10-30 驗證：`make check` PASS；`make test-p1` 321 unit PASS/143 skip、155 PostgreSQL integration PASS、獨立還原 PASS；最後修正後的 gate/credential 專項 5 PASS。真實 trial PostgreSQL 的不存在成員 `execute_grant` 查詢回 `False`。沒有啟用任何連線或讀取 P0 runner 憑證。
