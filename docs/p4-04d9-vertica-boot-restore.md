# P4-04d9 — Vertica 隔離啟動復原驗證

在 P4 寫入真實 Vertica 前，先以 P4-04d8 私有離線備份證明資料庫可從全新 volume 啟動。指定已驗證的 manifest：

```bash
make restore-check-p4-vertica MANIFEST=/home/homeadmin/projects/etl-ai-platform/.state/vertica-backups/<backup-id>/manifest.json
```

此指令只能在部署 checkout 執行。它先確認來源 `vertica-lab` 仍停止、映像／資源／掛載與原基線一致，驗證 manifest 與兩份 tar 的 SHA-256、大小及檔案數，主機可用記憶體至少 6.5 GiB、磁碟至少 30 GiB。它建立新的 Docker volume，經無網路的短暫載入容器還原封存；還原容器沿用原 Vertica 固定映像、主機名稱、`nofile=65536` 與唯讀管理憑證掛載，限制 6 GiB、無網路、無對外埠、無 P0 原始角色憑證目錄。

啟動後以容器內的本機 SQL `SELECT 1` 確認 readiness；探測程式相容固定 Vertica 映像的 Python 3.6.8。再核對 P0 四表筆數 `9／7／10／6`、P4 guard `1`、P4 ledger／fence／synthetic target 均 `0`。記憶體每秒監看，低於 3 GiB 即停止還原容器。成功後停止並移除還原容器與暫存 volume，確認原 lab 仍停止且維持 8 GiB RAM／16 GiB swap。失敗時停止還原容器，保留暫存 volume 與容器供調查；不得自動重播 ETL 或清除失敗現場。

本驗證只證明指定備份在同一固定映像與原管理憑證下可啟動及讀取基線；不替代後續 P4 執行、故障與恢復案例。P4 live flags 及試用派工仍保持關閉。
