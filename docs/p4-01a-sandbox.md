# P4-01a Hop 隔離容器與程序探測

本批建立操作端 `scripts/hop_sandbox.py`，僅用於合成探測。它使用本機已固定的 P0 Hop 2.12 映像 ID，為每次執行建立獨立的暫存目錄和程序紀錄，不接受 HPL、來源資料、憑證或資料庫連線。容器不能連網，也不掛入 Docker socket。應用服務沒有取得啟動容器的能力。

執行 `make test-hop-sandbox` 會同時啟動兩個合成專案探測程序，驗證映像、非管理員身分、唯讀根目錄、隔離暫存區、無掛載、無網路、CPU 1 核、記憶體 1 GiB、程序數 128，以及明確停止。測試將 lease 設為已到期，確認程序仍在且標記為待核對；測試成功後清除容器，保留 `.state/hop-sandbox/` 的私人程序紀錄。失敗時保留容器供調查。

`launch-probe` 前重新檢查可用記憶體，扣除本平台目前活躍探測及預計新增的 1 GiB 後需至少保留 3 GiB；磁碟需至少保留 20 GiB。無法通過時不啟動新探測，也不停止其他服務。

本批不連接資料庫、不產生目標寫入、不啟動 `vertica-lab`。P4-01 完整驗收尚須在後續批次證明真實 Hop 程序執行、兩個專案暫存表隔離、無法存取正式憑證或耗盡正式連線池；因此本批只採認 P4-01a 的容器及程序邊界。

使用方式：

```bash
make test-hop-sandbox
python3 scripts/hop_sandbox.py observe --run <RUN_UUID> --lease-seconds 60
python3 scripts/hop_sandbox.py stop --run <RUN_UUID> --reason 'operator reconciliation'
```

程序不會因 lease 到期被自動刪除；操作員核對實際狀態後才明確停止。失敗現場的容器名稱以 `etl-ai-p4-hop-` 開頭，只有核對後才可移除。
