# P4-04c3：一次性外部發布嘗試

`035_p4_publication_attempt.sql` 新增不可變的 `execution_publication_attempts`，每個 intent／Run／task／實體 scope 只能有一筆。列內保存前批固定的無憑證合成發布契約與摘要、預期列數及 `external_result=UNKNOWN`。若程序在 PostgreSQL commit 後中止，這筆記錄不能刪除、重設或改成「未開始」，以免外部 final 寫入被重播。

`app.p4_publication_attempt.reserve_once` 只在獨立 flag 明確開啟時執行；重新確認 queue 未停派、同一 RUNNING HOP task 的 worker／epoch／lease 與 heartbeat、已消耗 grant、申請者目前的資料與環境權限、S4 核准、候選與連線的現行實體 scope、唯一 staging attempt 及獨立 PASS 收據，再把 attempt、audit、outbox 在同一 PostgreSQL transaction 提交。它不連 Vertica、不返回憑證、不開放 HTTP、不釋放 HOP slot。

測試涵蓋 flag 關閉、缺收據、錯租約、暫停、失聯、連線撤銷、同時保留競爭、重送及 audit 故障回滾。非空備份／還原 fixture 保存發布嘗試與契約摘要。**P4 尚未完成**：下一批才接受控 host bridge、Vertica guard、final／ledger 單交易、獨立 COMMIT 核對、UNKNOWN 人工核對與 P0 T05–T09 正反驗收；P4 live flags 保持 OFF。
