# P4-04c1：獨立 staging 核對收據

本批新增 migration `034_p4_staging_verification.sql` 與內部 `p4_worker_bridge verify`。受控主機先以固定唯讀 P0 verifier 對本次 Run 的 staging 表核對，再將不含原始資料與憑證的結果，連同 Run、task、epoch、intent、manifest/HPL 摘要與 Hop 列數交給 API container。lease 只經 stdin 傳遞。PostgreSQL 同一交易核對目前 task、已消耗 grant、不可變 staging attempt、固定 verifier 程式與映像摘要、表名與列數，寫入唯一且不可變的 `execution_staging_verifications`、audit 與 outbox。重送、過期 lease、暫停、範圍不符、核對失敗或交易失敗都不得寫入成功收據。

目前接受的 profile 只有 `P4_RUN_SYNTHETIC_V1`，對應已固定的合成 Run oracle。收據只表示該 staging 表由另一唯讀角色核對通過；`external_result` 仍為 `UNKNOWN`，queue slot 不釋放，沒有 final／ledger 發布或自動重跑。其他業務資料與正式模式不得沿用此 profile。後續須建立與核准目標型別、完整 row oracle 和 P0 T01–T10 對應的 verifier profile，並在受控 final／ledger 交易及獨立 COMMIT 核對後才可結案。

隔離驗收入口 `make test-p4-api-run-vertica`：獨立 PostgreSQL/API fixture 建立合成 Run，主機控制器從真實 bridge 領取工作、heartbeat、一次 grant、Hop staging、唯讀 Vertica 核對，再以 bridge 記錄收據，最後回讀證據摘要。此測試會停止 Vertica lab 並恢復原 8/16 GiB 設定；live P4 開關與派工維持關閉。
