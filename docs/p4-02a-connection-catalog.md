# P4-02a 環境連線引用目錄

本批建立 `environment_connections` 與 `/api/projects/{project_id}/environments/{environment_id}/connections`。專案管理者可在 TRIAL 環境登記與設計契約一致的 `connection_ref` 及資料庫名稱；端點由服務固定為 `vertica-lab:5433`，不能由請求指定其他主機。每筆連線產生不顯示於 API 的隨機 `secret_id`，目前狀態固定 `UNPROVISIONED`、`verified_at=null`，不會執行網路連線或開放寫入。正式環境在 HTTPS 與雙人核對就緒前拒絕登記。

專案管理者可讀取本專案環境的安全連線摘要；操作員只有在當前專案角色與該環境 `execute` grant 同時有效時可讀取。平台管理員不因全域身分自動取得專案連線。登記需 idempotency key，同鍵同內容回原結果、同鍵異內容拒絕；同環境的重複引用拒絕。建立、audit 與 outbox 在同一 PostgreSQL 交易。

API 不接受或回傳密碼、token、任意 secret path 或任意 endpoint。P4-02 其餘工作仍包括：憑證服務的受控配置與撤銷、受限最低能力連線測試、UI-09 連線管理畫面，以及撤權／撤銷憑證後的寫入阻擋驗收。本批的 `UNPROVISIONED` 引用不能被 P4-03 grant 或 P4-04 執行使用；Vertica 維持停止。
