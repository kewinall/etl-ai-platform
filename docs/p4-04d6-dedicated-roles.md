# P4-04d6 — 專用 Vertica 試用身分

本批只建立新平台專用的 `runner`、`verifier`、`fencer` 三個資料庫使用者與主機私有憑證；三者初始沒有任何業務物件 grant。這是 P4 真實執行權限的前置作業，**不是**啟用 live P4 或通過完整 P4 驗收。

## 安全邊界

- 密碼在首次執行時個別隨機產生，保存在部署 checkout 的 `.secrets/p4-runtime/`，目錄 `0700`、檔案 `0600`。既有目錄須完整且權限正確，不會覆寫。
- Vertica `CREATE USER` 使用獨立 16-byte salt 與 SHA-512 預先雜湊值；原始密碼只經 stdin 傳給受控驗證程序，不寫入 SQL、argv、Git、API、PostgreSQL 或結果檔。
- 暫時啟動已停止的 `vertica-lab`，僅在隔離測試網路驗證三個新使用者能登入、都不能讀取 P0 驗收表。完成後停止 lab 並還原 8 GiB RAM／16 GiB swap。
- 未建立 grant 前，不能拿這些身分執行寫入。後續須另批定義固定 fence 表與最小權限，再完整重跑 P0 T01–T10。

## 可重現驗證

`make test-p4-runtime-secrets` 檢查原子建立、重跑不改密碼、檔案權限及 symlink 拒絕。`make provision-p4-trial-roles` 僅能在部署 checkout 執行；它先檢查 lab 已停止、原限額、可用記憶體與磁碟，再建立／驗證角色，最後驗證 lab 清理。

曾以單獨、即時刪除的一次性帳號在相同 Vertica lab 驗證：SHA-512 雜湊格式為 `sha512(password bytes + binary salt)`；以預先雜湊與 `SALT` 建立後可登入；`v_monitor.query_requests` 不含該一次性帳號的原始密碼或雜湊值。此測試不使用 P0 runner／verifier 憑證。正式執行結果另記於本批私有 evidence。

## 未完成

三個身分尚無平台業務權限或 runtime 接線，P4 queue 與 worker 保持關閉。P4 退出仍需固定 fence 表／權限、完整真實執行鏈、P0 正反案例平台重跑、復原與資源驗收。
