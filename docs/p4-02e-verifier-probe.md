# P4-02e 隔離唯讀 verifier 驗證

本批新增 `scripts/p4_verifier_probe.py` 與固定的 Java JDBC 查詢。使用已授權的 P0 專用 `etl_ai_p0_verifier` 測試憑證；主機程序只在記憶體讀取，透過 stdin 傳給一次性 worker，沒有把密碼寫入檔案、Git、API、資料庫或日誌。worker 使用固定 Hop image digest、唯讀檔案系統、非 root 使用者、512 MiB 記憶體上限、無額外 capability，僅加入與 Vertica lab 共用的臨時 internal Docker network。查詢限定 `CURRENT_USER` 與 P0 目標表 `SELECT`，不執行寫入。

執行前要求 lab 停止且維持原 8/16 GiB 設定，檢查磁碟及記憶體。僅在測試期間將 lab 上限調為 6 GiB；每秒檢查主機可用記憶體，不足 3 GiB 立即停止。`finally` 停止 worker/lab、移除臨時網路、恢復原限制並回讀驗證。沒有新平台憑證暫存副本需要刪除。

2026-10-30 實測：`VERIFIER_SELECT_PASS`；兩次成功測試期間最低 MemAvailable 分別為 7.63 GiB 與 7.55 GiB（最終版本）。完成後 lab `exited`、限制 8/16 GiB、臨時網路已移除。這只證明固定測試庫的唯讀最低能力，**尚未**證明連線目錄的 `ACTIVE` 狀態、執行前逐次授權、runner 寫入權限或 P4 真實 ETL；P4-02 仍未整體驗收。

驗證入口：`python3 scripts/p4_verifier_probe.py`。若失敗，只回傳預定義錯誤類別，不輸出 JDBC 原始訊息或憑證。復原：程式自動停止 lab 並恢復限制；若清理驗證失敗，停止新增工作，人工核對 lab 狀態與臨時網路，不執行 `down -v`。
