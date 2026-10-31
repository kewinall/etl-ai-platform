# P4-04d8 — Vertica lab 離線復原點

P4 runtime schema 已建立，但真實寫入前必須有 Vertica lab 資料復原點。本批新增 `make backup-p4-vertica`，只接受固定、已停止且恢復原 8 GiB RAM／16 GiB swap 的 `vertica-lab`。主機至少保留 30 GiB 可用磁碟作業空間，備份後仍須超過 20 GiB。

備份只從停止中的 lab 複製 `/data/AIServer` 與 `/data/config`，明確排除 `/data/etl-ai-p0-secrets` 原始 P0 runner／verifier 憑證。檔案保存於部署 checkout 的私有 `.state/vertica-backups/<id>/`，目錄 0700、封存檔與 manifest 0600。過程不使用 `down -v`、不更改 lab 或其他容器。

每份 tar 須通過根目錄、相對路徑、一般檔案類型及非空檢查；拒絕越界路徑與 symlink。備份完整解開到新的暫存目錄，逐檔比對封存內容與解開檔案的 SHA-256，再刪除暫存目錄。manifest 記錄來源容器與映像、封存檔 SHA-256、大小、檔案數及驗證結果。複製前後均確認 lab 持續停止。

這項驗證證明**封存位元組可還原**，尚未證明資料庫可從新隔離 volume 啟動。後續須完成隔離啟動與查詢 P0／runtime 基線，才可把備份稱為完整的資料庫復原驗收；在此之前不進行新的 Vertica 實體寫入。
