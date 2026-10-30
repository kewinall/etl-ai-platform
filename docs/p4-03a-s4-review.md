# P4-03a S4 執行前審核

原任務 P4-03 是「實作一次測試授權與執行快照」。本批先建立 S4 的人工作業確認，作為後續一次性 grant 的必要前提。S4 核准本身不派工、不提供 Vertica 寫入權，也不把 P3 候選 HPL 標為可執行。

S4 送審只接受候選產物、樣本驗證紀錄與環境連線的 ID。平台逐次讀取並檢查：

1. 候選產物的 bytes／manifest／來源快照摘要、目前設計與 S3 核准。
2. 同環境、同設計的最新 PASS 樣本驗證、目前測試集與人工 oracle 確認。
3. 同專案／環境的已啟用 TRIAL Vertica 連線及其版本與固定目的地。

核對結果和各項摘要寫入 S4 固定快照；核准時重新計算快照並比對指紋。附件不能代替上述平台證據。若新候選產物取代舊審核，舊 S4 核准會失效，S3 核准維持有效。正式模式的 S4 目前拒絕；正式環境須待 HTTPS、連線及不同自然人條件完成後再開放。

API：`GET /api/projects/{project_id}/jobs/{job_id}/execution-review-context` 接受 `environment_id`、`candidate_id`、`evaluation_receipt_id`、`connection_id`；既有 `POST /jobs/{job_id}/reviews` 的 S4 送審接受同三個證據 ID，`evidence` 必須是空陣列。核准沿用 `If-Match`、fingerprint 與 idempotency key。OpenAPI 已更新。

驗證案例位於 `backend/tests/test_execution_reviews.py`，覆蓋真實 API 產生候選、確認 oracle、執行樣本驗證、消費雙角色連線證據、S4 自審、附件冒充與跨 ID 拒絕、連線撤銷後核准拒絕、新候選取代舊 S4 核准。既有 S2／S3 測試仍驗證階段邊界。

本地驗證：`make preflight` PASS（預估記憶體餘裕 3.57 GiB、磁碟 793.19 GiB）；`make check` PASS；`make test-p1` 的單元測試 334 PASS／149 skip；新增 S4 測試納入固定整合入口後，隔離 PostgreSQL 162 PASS，非空成果與資料庫獨立還原 PASS。

## 待完成

此批不代表 P4-03 驗收。後續需建立不可變 Run 執行快照、一次性 grant、執行者授權、受保護的 P4 佇列派工與操作畫面；P4-04 再接真實 Vertica writer 和 UNKNOWN 核對。試用派工保持暫停。
