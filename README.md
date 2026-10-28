# ETL AI Platform

WS-0059 的 P1 獨立平台。新程式庫使用本機 GitLab；CI 驗證 GitLab pipeline 與 checkout 為同一 commit。原 v1.52 交接包、legacy runtime 與 `vertica-lab` 均不屬本 repo。

目前為 **P1-01 工程骨架**：FastAPI 健康檢查、React 靜態殼、獨立 PostgreSQL 與 Nginx 同源路由。專案、修訂、授權、審核及佇列在後續 P1 批次實作；不可將健康檢查視為 P1 驗收。

## 操作

目標主機 `/home/homeadmin/projects/etl-ai-platform`，Compose project 固定 `etl-ai-trial`。

```bash
make preflight
make check
make test-p1
make build
```

`deploy-trial`、`smoke-p1`、`backup-verify`、`rollback-trial` 已保留統一入口，待 P1 契約與復原程序實作完成才可執行。不得用 `docker compose down -v` 清除資料。

試用模式只允許合成資料，LAN 候選入口 `http://192.168.88.150:18443`，Nginx 限制 `192.168.88.0/24`；正式模式須另行驗證 HTTPS。首次部署前需於 `.secrets/db_password` 建立本機檔案（權限 0600），不提交至 Git。Docker Compose 讀取該檔作為 PostgreSQL 密碼。不要把真實帳密寫入 `.env` 或範例。

## P1 批次

1. P1-01 工程骨架與可重現建置。
2. P1-02/03 PostgreSQL migration、資料/API 契約與命令保護。
3. P1-04/05 登入、session、角色與專案/環境權限。
4. P1-06/07 Job/Revision、衝突保存、audit/outbox/通知。
5. P1-08/11 審核與持久佇列。
6. P1-09/10 真實 API 畫面。
7. 全新安裝、重啟、權限、衝突、佇列、復原與 LAN 驗收。

每批測試、提交與證據通過後才進下一批。P2/P3/P4 分別處理無 AI 設計、AI 產生與 Vertica 寫入。
