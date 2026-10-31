# P4-04b1：固定發布範圍

本批在一次 grant 消耗的同一 PostgreSQL 交易內，加入不可變的 `execution_publication_plans`。發布範圍由 **實際 Vertica endpoint/database、目標 schema/table、business date、batch code** 組成；不含 project/job/revision/connection alias。相同物理目的地與業務批次只有一個範圍摘要，跨專案或改用連線別名也不能重複保留。計畫同時保存 candidate HPL/manifest、來源 dataset 與目標規格的摘要，並以複合外鍵綁定同一個 Run 的 write intent。

`begin_write` 在消耗 grant 前重新核對候選成果仍有效、原 HPL bytes、來源快照、目標 `connection_ref`、APPEND/REJECT_BATCH 與目前已啟用的固定 TRIAL 連線。任何條件失敗均不消耗授權；計畫、intent、grant 與 audit/outbox 任一步失敗均 rollback。唯一範圍衝突必須拒絕，不得換一個 Run 自動重試。

此批**沒有**將 APPEND 草稿綁定到 staging、執行 Hop、寫入 Vertica、確認外部 COMMIT 或釋放 UNKNOWN。live `P4_RUN_ISSUANCE`、`P4_QUEUE_BINDING`、`P4_WRITE_INTENT` 保持 OFF，queue paused；新的 `scope_digest` 只是待實作 writer/verifier 的固定依據，不是成功證據。P4-04b2 需建立受控 staging 和固定 Hop 2.12 writer，P4-04c 需獨立核對 final/ledger、處理失聯與 P0 T01–T10 重跑；通過後才可考慮 live 開關。
