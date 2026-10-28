# P1 試用部署與復原

所有指令在 `/home/homeadmin/projects/etl-ai-platform` 執行。僅操作
`etl-ai-trial`；需要 Docker 權限、Python 3.12 以上與 restic。
正式環境、NAS 排程備份及 RPO/RTO 驗收屬於後續階段。

## 固定版本首次部署

1. `make preflight`：確認 LAN IP、埠、磁碟至少 20 GiB，預估新增服務後記憶體至少 3 GiB。
2. `make check`、`make test-p1`，提交並推送；等待相同 commit 的 GitLab pipeline 全部成功。
3. `python3 scripts/trial_ops.py register --commit <完整SHA> --pipeline <ID>`。
   登錄會從本機 GitLab 查驗 project 2、SHA 及五個 CI jobs，記錄固定 image IDs、migration hashes 與 Compose 設定。
4. `make deploy-trial RELEASE=.state/releases/<完整SHA>.json`。
   首次建立空白專用 volumes；後續部署先完成備份還原驗證。
5. `make smoke-p1`：檢查固定映像、LAN readiness、匿名 API 拒絕及前端入口。
6. `python3 scripts/trial_ops.py bootstrap`：啟用網址只寫入
   `.secrets/first-admin-activation.txt`（0600），交給本機 owner 設定帳號與密碼。
   不要將網址、token 或密碼貼入聊天、日誌或版本庫。網址有效期 24 小時且只能使用一次。

`.state` 與 `.secrets` 為本機私有狀態，不入版本庫。runtime secrets 以 UID 10001、0400 掛入容器。
部署失敗保留 `.state/pending.json`、容器與 volumes，禁止直接刪除此紀錄重試。

## 備份驗證

`make backup-verify` 先停止新派工；存在 RUNNING 或 UNKNOWN 工作時拒絕維護，需先核對。
停止 API/outbox 後取得 PostgreSQL dump、成果檔、必要的 DB/identity secrets 與校驗 manifest，
寫入本機加密 restic repository，執行完整讀取檢查，還原到新的隔離 volumes。
比對每張表內容摘要與筆數、sequence 狀態、成果 bytes/hash 及 migration 契約後才標記 COMPLETE。

成功後 API/outbox 恢復，但派工保持暫停；失敗時保留現場供查核。
備份會產生短暫維護中斷，沒有宣稱線上 snapshot 或 NAS 異地保護。
加密 repository 與 `.secrets/recovery_password` 必須一起納入後續離機保管程序。

## 回復

`make rollback-trial` 先暫停派工並建立當前現場的可驗證 checkpoint。
資料結構相容時切回前一固定映像；不相容時使用前次部署前的 COMPLETE 備份，
還原到全新隔離 volumes，驗證後切換。亦可指定：

```bash
make rollback-trial BACKUP=.state/backups/<ID>.json
```

若失敗 migration 留下前一版 schema，使用該已知版本驗證 checkpoint。
未知 schema、無法核對的 RUNNING/UNKNOWN 或沒有可驗證備份時停止自動復原，保留現場。
不使用 `down -v`，不刪除失敗 volumes，不自動重播 ETL。

維護完成核對工作狀態後，可由 owner 明確執行
`python3 scripts/trial_ops.py resume`，恢復受控測試工作派工；命令仍拒絕未核對的 RUNNING/UNKNOWN。
P1 沒有真實 AI/Hop 執行能力。

## 證據與限制

本機 `.state/evidence/` 保存 smoke、restore、rollback、resume 結果；
`.state/releases/` 保存 CI/commit/image/schema 綁定；`.state/backups/` 保存備份驗證結果。
程式碼與測試通過不代表部署或復原演練通過；實際演練結果另行記錄。
