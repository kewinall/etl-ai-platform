# P3-02 結構化候選提案 API 首批

新增 `/api/projects/{project_id}/jobs/{job_id}/ai-proposals` 的建立、清單及明細。同源 API 逐次驗證專案成員資格；建立限 `project_admin`，需 `Idempotency-Key`、目前作業版本的 `If-Match`、目前需求修訂、TRIAL 環境與明確的合成資料確認。文字需求直接取自已保存修訂的 `requirements`，不接受請求臨時改寫；修訂須標記 `ai_data_policy: "SYNTHETIC"`，來源名稱須以 `synthetic_` 起頭。輸入受固定模型 Schema、大小上限和最多兩份來源限制。模型固定 `gpt-6.1-sol`，入列保存不可變快照、摘要與 audit/outbox；AI 不得核准或執行。

候選結果的明細保留模型摘要、歧義、補問、規則、依據及用量，並顯示修訂變更、失聯或失敗的阻擋原因。讀取只暴露所屬專案與作業的資料，且重新檢查快照與結果摘要。此 API 不接收真實原檔、樣本值或客戶來源 metadata；實際資料送模型需要另行核定的資料外送政策。本批是 P3-02 的後端基礎，尚未提供一般使用者表單、提案採用流程或 P3 全階段驗收。

整合驗收覆蓋：同鍵同內容回原任務、同鍵異內容 409、舊版 409、未標記合成資料拒絕、跨專案 ID 404、撤權後讀取及重送 403、候選成功後只讀與版本變更後失效。`make check` 驗證 OpenAPI 版控；`make test-p1` 驗證 PostgreSQL 交易與原有還原案例。
