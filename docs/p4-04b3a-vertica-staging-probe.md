# P4-04b3a 隔離 Vertica staging 驗證

本批把 P4-04b2 的固定候選與 Run 專屬 staging 綁定，送入暫時啟動的 `vertica-lab`。這是合成資料測試入口，尚未接上平台的 P4 Run 派工及 final/ledger 交易。

## 執行與驗收

先執行 `make preflight`、`make check`、`make test-p1`、`make test-hop-staging`；主機記憶體與磁碟符合門檻時，再執行 `make test-hop-staging-vertica`。固定 Hop 2.12 映像與來源資料產出三個新的 `stg_<run_id>` 表。測試用管理程序只建立／移除 `etl_ai_p4_trial` 測試表；Hop 以 P0 runner 執行 INSERT，獨立 verifier 以唯讀 P0 verifier 查核列數、精確小數、NULL／空字串、Unicode 及錯誤型別的零列結果。

兩個測試密碼只在隔離測試時由 P0 lab 讀入主機記憶體，經 stdin 送至單次 worker；Hop metadata 只放 worker tmpfs。測試輸出只包含計數、PASS／FAIL 與無憑證的摘要。P0 runner 既有權限包含 P0 測試表的 INSERT，因此測試前後另查核 P0 final 與 ledger 筆數完全不變；固定 HPL 只指向本次 P4 staging 表。

測試入口要求 lab 起始狀態為停止且資源上限為原 8/16 GiB；暫時設為 6/6 GiB，逐秒監控主機可用記憶體，低於 3 GiB 即中止。正常結束時清除本次 staging 表、停止 lab、刪除專用 internal network，恢復原上限並核對。若執行失敗，保留診斷資訊但不自動重送 ETL。

## 後續邊界

只有 staging 實測通過，才能進入 P4-04b3b 的實際 Run／lease／意圖綁定與單次 staging 嘗試記錄；P4-04b3c 再接受控 Hop worker。P4-04c 實作 final/ledger 同交易、獨立結果核對及 UNKNOWN 恢復。試用平台的 P4 派工開關與佇列維持關閉。
