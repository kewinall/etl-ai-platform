# P4-04c7：COMMIT ACK 遺失與舊 worker 阻擋

隔離整合測試在真實 Vertica 連線前放入一次性 JDBC 代理程式。代理只對獨立的 `COMMIT` 指令啟動，先把指令轉送到 Vertica，再截斷伺服器回覆；不記錄封包或憑證。固定 writer 的 `DROP_COMMIT_ACK` 入口只在 `ETL_AI_P4_TEST_ONLY=isolated` 可用，目標 host 固定為隔離網路的 `ack-proxy:15433`，正常路徑仍固定為 `vertica-lab:5433`。

T08 以獨立唯讀 verifier 確認 final／ledger 各一列後，才檢查同一 batch／scope 的重送被 guard 判為 `ALREADY_PUBLISHED`，列數不增加。代理的 `COMMIT` 辨識測試覆蓋 `AutoCommit` 誤判；若唯讀核對未證明已提交，測試不會重送。

T09 在完整 API Run、Hop staging、final writer 與收據後，於隔離 PostgreSQL 把原 worker heartbeat 設為超過 60 秒，建立另一筆 HOP 測試工作，驗證原工作變成 `UNKNOWN`、新工作維持 `QUEUED`、claim 不派發、舊 heartbeat 與 final 收據回報均被 `WORKER_FENCED` 拒絕。原 final／ledger 的 P0 基準保持不變。

隔離測試維持 6 GiB Vertica 上限，啟動前可用記憶體下限 6.5 GiB，測試期間每秒監測並在低於 3 GiB 時停止；原 8／16 GiB 設定與停止狀態須在結束後回復。此批只完成故障再現與 fencing 證據；UNKNOWN 人工核對和安全結案仍需下一批，live P4 派工與 flags 保持關閉。
