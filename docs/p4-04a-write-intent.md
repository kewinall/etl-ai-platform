# P4-04a：一次授權消耗與寫入意圖

## 邊界

本批建立寫入前的 PostgreSQL 交易邊界。`ETL_AI_P4_WRITE_INTENT` 預設關閉，live 佇列持續暫停；此批沒有 Vertica writer、外部 COMMIT、最終成功回報或 UNKNOWN 結案能力。即使隔離測試成功消耗 grant，回覆仍為 `write_authorized=false`、`external_result=UNKNOWN`。

## 交易契約

- 僅目前 RUNNING 的 HOP/P4_EXECUTION 工作可進入。呼叫者須提供 task ID、worker ID、epoch 與 lease token；平台在鎖住 queue control 與 task 後核對未暫停、20 秒內 heartbeat、完整 Run 範圍、S4 固定指紋、候選成果、樣本驗證、已啟用連線、申請者帳號版本與當前角色／環境權限。
- 同一 PostgreSQL 交易把唯一 grant 從 ISSUED 改為 CONSUMED，綁定 task/epoch，插入不可變 `execution_write_intents`，並建立 audit/outbox。任一步失敗全數 rollback。資料庫外鍵把 intent 綁定同一 Run、task、grant；Run 與 intent 均不可更新／刪除。
- 同一 grant 的重送或並行呼叫只允許一個成功；租約錯誤、過期、撤銷、停派或資格變更均拒絕。消耗後不得把 grant 重置，也不得因 heartbeat 失聯自動重派。若外部結果無法確認，保持 UNKNOWN 與 HOP slot，交由下一批獨立 verifier 核對。
- 入口 `python -m app.p4_write_intent --task-id ... --worker-id ... --epoch ...` 從 stdin 接收 lease；不把 lease、密碼或原檔寫入 argv、回覆、audit 或日誌。

## 驗證與下一步

`make check`、`make test-p1` 驗證 migration、單次與並行消耗、失效租約／撤銷／停派、交易 rollback 及含非空 intent 的獨立資料庫還原。CI、部署、備份與 digest 見 WS-0059 本批 handoff。

P4-04b 必須把此入口放在固定 Hop/Vertica writer 的第一筆外部寫入前，使用 P0 canonical scope、guard、staging、final 與 ledger 的單一 Vertica transaction。PostgreSQL 與 Vertica 無跨庫原子 COMMIT；因此外部 COMMIT 回覆遺失時一律 UNKNOWN，由獨立 verifier 查明，不得根據 lease 到期或程序退出推定失敗或成功。
