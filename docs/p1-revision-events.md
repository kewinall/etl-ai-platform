# P1-06 / P1-07 修訂、草稿與事件

`003_revision_events.sql` 新增drafts、append-only audit_events、transactional outbox、immutable notifications及獨立read receipts。既有migration checksum不變。

- 保存舊版本仍回409；command在同一PG交易保存private conflict draft、audit/outbox及該冪等鍵的409結果，commit後才拋HTTP錯誤。重送回相同draft_id，不產生第二份；Job head及immutable revisions不變。草稿僅本人且仍有專案權限才能讀。
- 手動draft endpoint保存新快照，不覆寫原修訂。前端local buffer/跨登入體驗於P1-09/10接上；本批API測試已實際logout/login後取回server draft。
- revision diff僅接受同project/job的兩個revision；JSON Pointer escape與bool/int型別差異保留，array以完整前後值顯示。
- job/revision/artifact及project/membership/environment管理變更的audit/outbox與業務資料同交易。身份安全事件仍在identity_audit。一般保存通知只送操作者；後續審核/派工會明確指定接手人，沒有對外郵件。
- outbox worker用短PG交易、FOR UPDATE SKIP LOCKED；通知insert與delivered一起commit。失敗保留pending及通用錯誤碼、2秒後可重試，原業務交易不回滾。event+recipient+kind唯一，重送/多worker不重複。
- 發送及每次讀通知都重新判定active/project membership；撤權後不送、不讀。通知內容immutable，read receipt獨立，讀取命令有冪等控制。

`python -m app.events --once`處理一個可投遞事件；不帶參數為常駐worker。Compose新增outbox服務128MiB，使用同commit API image，只掛DB secret，不掛成果或Docker socket。首次整合部署後才啟動實際平台服務。

`make check`與`make test-p1`通過：共24個真實PG/API案例（包含先前身份/資料）；新增兩人衝突跨登入保稿、typed diff/同Job限制、manual draft冪等、audit/outbox故障整筆rollback、通知insert後故障仍保留原revision、兩個dispatcher並行、重送唯一通知、read receipt、撤權前後與他人通知拒絕。dump/restore到新DB及migration reapply仍通過。UI/審核/queue/完整復原尚待後續P1。
