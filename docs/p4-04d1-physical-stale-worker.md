# P4-04d1：舊 worker 未提交交易的實體阻擋

P4-04c7 已驗證平台佇列在 worker 失聯後保留 UNKNOWN 與 HOP 全域位置。此批補齊 P0 T09 的實體資料庫情境：固定合成 writer 在 final insert 後、ledger insert 前保持交易 30 秒；另一個唯讀連線核對舊 run 的 final／ledger 仍為 0。第二個 writer 對同一 canonical scope 抵達 guard 後仍無法完成。測試明確停止並移除舊 worker，第二個 writer 才取得 guard、單次提交 final／ledger；舊 run 沒有留下任何已提交列，舊 scope 核對因被新 run 佔用而拒絕，P0 原有 final／ledger 保持不變。

`HOLD_AFTER_FINAL_30S` 與 `WAIT_GUARD_MARKER` 僅在 `ETL_AI_P4_TEST_ONLY=isolated` 開放，不接受任意 SQL、連線或目標。測試仍受 6 GiB Vertica 上限、3 GiB 持續監測下限及測後 8／16 GiB 復原約束。此實體測試不會把 UNKNOWN 自動結案；下一批須讓人工核對在獨立外部觀察、權限、程序停止與資料庫 fencing 都成立後，才持久結案並安全釋放佇列。
