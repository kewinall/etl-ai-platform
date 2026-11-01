# ETL AI Platform

WS-0059 的獨立平台。本機 GitLab 是目前原始碼與 CI 主來源；CI 驗證 pipeline 與 checkout 為同一 commit。原 v1.52 交接包、legacy runtime 與 `vertica-lab` 均不屬本 repo。

**目前 P3 已驗收；P4 已部分實測，依使用者最新指示暫緩 P4–P7。** 目前 commit、部署、通過與未完成項目、跨電腦接續及 GitHub 複製程序見 [階段交接](docs/phase-p3-pause-handoff.md)。未驗收的 P4 feature branch 不得合併或部署。

## 操作

目標主機 `/home/homeadmin/projects/etl-ai-platform`，Compose project 固定 `etl-ai-trial`。

```bash
make preflight
make check
make test-p1
make build
```

`deploy-trial`、`smoke-p1`、`backup-verify`、`rollback-trial` 已實作。執行部署前必須確認相同 commit 的 GitLab CI、固定映像、備份、資源與回復程序。不得用 `docker compose down -v` 清除資料。

試用模式只允許合成資料，LAN 候選入口 `http://192.168.88.150:18443`，Nginx 限制 `192.168.88.0/24`；正式模式須另行驗證 HTTPS。首次部署前需於 `.secrets/db_password` 建立本機檔案（權限 0600），不提交至 Git。Docker Compose 讀取該檔作為 PostgreSQL 密碼。不要把真實帳密寫入 `.env` 或範例。

## P1 歷史批次

1. P1-01 工程骨架與可重現建置。
2. P1-02/03 PostgreSQL migration、資料/API 契約與命令保護。
3. P1-04/05 登入、session、角色與專案/環境權限。
4. P1-06/07 Job/Revision、衝突保存、audit/outbox/通知。
5. P1-08/11 審核與持久佇列。
6. P1-09/10 真實 API 畫面。
7. 全新安裝、重啟、權限、衝突、佇列、復原與 LAN 驗收。

每批測試、提交與證據通過後才進下一批；目前的階段狀態與接續條件以[階段交接](docs/phase-p3-pause-handoff.md)及實際程式／CI／部署證據為準。
