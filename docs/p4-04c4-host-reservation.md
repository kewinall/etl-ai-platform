# P4-04c4：主機流程接入一次性發布保留

受控 host 在 Hop staging 完成且獨立 verifier 回報 PASS 後，先檢查收據與 Run／task／epoch，再次執行 started-task gate，最後以只收 lease 的內部 bridge 呼叫 `reserve_once`。橋接命令重新確認 PostgreSQL 中的權限、S4、連線、實體 scope、heartbeat 和不可變核對證據，才提交唯一的 `execution_publication_attempts`。host 驗證回覆的 intent、Run、task、epoch、契約摘要及 `UNKNOWN` 狀態；失敗時不重送，也不釋放佇列位置。

獨立 PostgreSQL 加實際 Vertica 的合成 Run 測試，須回讀這筆不可變 attempt，並確認與 host 收到的契約摘要相同。測試只寫專用 staging 表，不寫 P0 final／ledger；完成後清理 staging 表、停止 Vertica lab，還原 8／16 GiB 設定。

此批**沒有 final／ledger 寫入**。即使 reservation 成功，外部結果仍是 `UNKNOWN`，live P4 flags 與派工維持關閉。下一批加入受控 Vertica JDBC writer、同交易 guard／final／ledger、獨立提交核對、故障與競爭驗收，再處理不明結果的人工核對。
