# P4-02j 工作與連線綁定基線

Migration 028 將 `connection_id` 加到持久佇列工作，並以複合外鍵保證連線屬於同一專案及環境。只有 `HOP`/`P4_EXECUTION` 工作能帶連線 ID；其他 purpose 必須保持空值。公開排入 API 尚不接受 `P4_EXECUTION`，因此本批不開放任何新派工或資料寫入。

主機 `scripts/p4_execution_gate.py` 的 CLI 現改為從 `task_id`、`worker_id`、epoch 與 stdin 傳入的 lease token 查詢目前工作；不再接受任意 `actor_id`。查詢須同時符合未暫停、HOP/P4_EXECUTION、RUNNING、同 worker/epoch/lease digest、最近 20 秒 heartbeat 及非空 scoped connection。actor 從工作 `created_by` 推導，再逐次檢查目前專案／環境授權、ACTIVE 連線與憑證來源；檢查後再核對一次租約，以拒絕檢查期間變更。輸出明確標示 `write_authorized=false`：這只是執行前條件，**不是**一次性寫入 grant。

本批測試驗證錯 worker/epoch/token、舊 heartbeat、暫停、task actor 推導、檢查中 task 改變，以及資料庫複合外鍵和 purpose/connection 形狀；原佇列與資料庫還原亦重跑。`make check` PASS；`make test-p1` 326 unit PASS／146 skip、158 PostgreSQL integration PASS、獨立還原 PASS。

剩餘門檻：P4-03 須建立經核准的 Run 快照、一次 grant、受保護的 P4 派工與真正 writer，並在寫入邊界原子消耗 grant、保留保守標記。P4-02 的 live 登記、真實雙角色 proof/ACTIVE 與撤權/撤銷不能開始寫入的端到端驗收仍未完成；不應把此預檢當成 P4-02 全項或 P4-03 通過。測試外 `vertica-lab` 保持停止，派工保持暫停。
