# P4-04b3b Run 綁定與單次 staging 嘗試

P4-04b3a 已在隔離 Vertica 上證明固定 Hop 產物可寫入 Run 專屬 staging。本批把產物回連到平台的真實 Run、工作租約、已消耗的一次授權、不可變 write intent、publication scope、核准候選與原始來源 bytes。模組 `p4_staging_attempt.prepare_once` 只回傳記憶體中的 HPL／來源及 manifest，不執行 Hop，也不連 Vertica。

## 一次性界線

寫入外部 staging 前，呼叫者必須有仍有效的 P4 HOP task、worker ID、epoch 與 lease token。資料庫交易重查佇列未暫停、task 未失聯、grant 已由同一 task／epoch 消耗、Run 申請者目前仍有資料及環境權限、S4 核准仍有效、候選與 publication scope 未變、原始來源 bytes 與固定 Hop 範本仍一致。然後同一交易寫入唯一且不可變的 `execution_staging_attempts`、audit 與 outbox。若 commit 後 worker 失聯，記錄保持 UNKNOWN，拒絕第二次準備；不因 lease 到期而重送。

新能力以 `ETL_AI_P4_STAGING_PREPARE=enabled` 獨立控制，試用平台預設關閉。模組沒有 HTTP endpoint；真正 worker 在 P4-04b3c 才接入。正式 Run 派工仍須通過現有 Run、queue 與 write intent 的各自開關及控制。

## 驗證與復原

`make check`、`make test-p1` 檢查 migration 033、一次性與不可變約束、錯誤租約、暫停、來源 bytes 改動、audit 失敗回滾。整合測試會建立非空 staging attempt，備份 PostgreSQL 及原檔 volume，還原至獨立資料庫與 volume，對比原記錄的 Run／intent／manifest 摘要。

部署失敗時，依既有 `make rollback-trial` 程序先停止派工並確認資料結構相容性；絕不自動重播外部 ETL。migration 033 僅新增資料表，前一固定映像不會使用它。

## 後續

P4-04b3c 才提供持續 heartbeat 的受控 worker、單次包裝輸出與隔離 Vertica 實寫驗收；P4-04c 再提供 final/ledger 同交易、獨立 verifier 與 UNKNOWN 核對。
