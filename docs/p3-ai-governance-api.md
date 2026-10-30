# P3-03 AI 提案治理 API（第一批）

`POST /api/projects/{project_id}/jobs/{job_id}/ai-proposals/{task_id}/retry` 僅允許目前修訂的專案管理員對已確認結束、且屬於可人工重試類別的 `FAILED` 提案重新排隊。要求 `If-Match`、`Idempotency-Key`、至少 10 字重試理由，以及 `acknowledge_possible_usage: true`。每份原始輸入最多兩代重試；同一失敗工作只能派生一件後續工作。新工作保留原輸入 digest 與固定模型，並以交易式 audit/outbox 記錄父工作、代數、理由和用量可能未知的人工確認。`UNKNOWN`、仍在佇列或執行中、已成功、舊修訂與確定性輸入失敗都不能重試。

`GET .../ai-proposals/usage` 僅供專案管理員查看該作業的請求、成功、失敗、失聯、已回報與未回報用量數，以及已知 token 小計。模型未回報的 token 顯示 `null`，不當作零。提案歷史與詳細頁包含 `retry_of`、`retry_generation`，可追溯重試鏈。此 API 不執行自動重試；目前模型通道未提供「網路錯誤且模型明確未接受輸入」的可驗證訊號。登入或配額恢復後也須由人核對並重試；失聯工作保留佇列槽，需另行人工核對，不會因 lease 到期重新派工。

本批與 P3-03 後續治理畫面分開驗收；不應僅因 API 可用便宣稱整項任務完成。
