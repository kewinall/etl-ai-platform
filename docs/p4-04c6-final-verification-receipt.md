# P4-04c6：final／ledger 獨立核對收據

`036_p4_final_verification.sql` 新增不可變的 `execution_final_verifications`。一筆 publication attempt 最多一筆 PASS 收據；它綁定 project、Run、task、worker／epoch、固定契約摘要、驗證程式與映像摘要、final／ledger 列數、writer 回覆及完整無憑證證據。資料庫約束禁止改寫或刪除收據，`external_result` 固定 `UNKNOWN`。

受控 host 在 final writer 結束後使用獨立的唯讀 Vertica 角色核對，將證據與 lease 從 stdin 送進內部 bridge 的 `finalize`。後端在同一 PostgreSQL transaction 核對未暫停、有效 RUNNING HOP lease、不可變 attempt 與固定合成契約，再提交收據、audit 和 outbox。重送、錯租約、錯契約／scope、錯角色或不符列數均拒絕。收據成功不等於完成佇列工作，不會自動重寫或宣告 Run 成功。

隔離整合實測走完整 API Run → Hop staging → staging verifier → publication reservation → Vertica final／ledger → 獨立 final verifier → PostgreSQL final 收據，回讀證據摘要一致。T05–T07 的資料庫層正反案例維持通過；備份還原 fixture 另外用明確標記的合成收據驗證非空持久化，它不代表真實外部寫入。

**P4 尚未完成**：需重現 T08 真實 COMMIT ACK 遺失、T09 舊 worker 失聯及新派工受阻，並加入 UNKNOWN 的人工核對與安全結案。live P4 flags 與佇列維持關閉；固定合成 profile 不能套用任意業務目標。

本批 CI 首次 image-build 因 Alpine 套件站暫時 DNS 失敗，GitLab 以同 commit 重試後全數成功。部署登記器原先連已重試的歷史失敗 job 一併計算而誤拒絕；已改為明確要求同 pipeline／SHA 的五個「目前有效」job 各一且全成功，任何缺少、重複或仍失敗的有效 job 仍拒絕。用真實重試 pipeline 及反例單元測試驗證。
