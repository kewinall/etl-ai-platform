# P4-01 隔離 Hop 執行器驗收矩陣

原 v1.52 P4-01「建立隔離 Hop 執行器」要求固定映像、獨立工作目錄、非管理員、CPU／記憶體／網路限制與程序追蹤，並驗證兩專案檔案和暫存表隔離、測試不能取得正式憑證或耗盡正式連線池，以及 lease 到期不推定外部程序死亡。

| 條件 | 實測證據 |
|---|---|
| 固定 Hop 2.12 映像與不可任意執行 | `make test-hop-sandbox`、`make test-hop-real` 與 `make test-hop-tempdb` 核對 P0 image ID；真實 Hop 只接受映像內 SHA 固定的 `delay-row-basic.hpl`，沒有任意 HPL、來源或資料庫設定入口。 |
| 工作目錄、身分、資源、網路 | 三個原生 Docker 測試核對每 run 的獨立 `/work`／`/tmp`、10001:10001、唯讀根目錄、無掛載、cap drop、no-new-privileges、1 CPU／1 GiB／128 pids、network none。啟動前檢查 3 GiB 記憶體與 20 GiB 磁碟餘裕。 |
| 程序追蹤與停止 | 真實 Java `HopRun` 以 PID1 啟動，測試核對主機 PID、Java 命令與流水線啟動日誌；ledger 保存容器 ID、project/run UUID、狀態及明確停止理由。同機啟動鎖和標籤拒絕第二個同時活躍的 Hop 探測。 |
| 兩專案檔案與暫存表隔離 | `make test-hop-sandbox` 同時啟動兩專案，互看不到工作檔案；`make test-hop-tempdb` 在兩個容器內使用同一 `/work/isolated` H2 路徑、同名 `LOCAL TEMPORARY TABLE`，分別得到 ALPHA/BETA，第二專案先查第一專案的表得到「表不存在」。 |
| 正式憑證與 pool 邊界 | H2 驗證容器沒有網路、沒有 bind mount／`/run/secrets`、沒有平台憑證環境變數；只用映像內本地 H2 driver，沒有正式資料庫連線參數，因此不能取得正式憑證或建立正式 pool 連線。 |
| lease 到期 | 三項測試都把 lease 設為已到期，確認程序仍在、PID 未變，僅標記 `reconciliation_required`；停止需明確操作。 |

**驗收範圍：** P4-01 的隔離執行器基線以合成資料通過。H2 是本地暫存表隔離探測，不代表 Vertica staging 或正式連線已通過。P4-02 必須建立受控環境與機密引用；P4-03 一次授權與執行快照；P4-04 以隔離 Hop 和 Vertica 重驗目的地、暫存、連線池及寫入。上述功能在本批仍保持不可用，試用派工維持暫停。
