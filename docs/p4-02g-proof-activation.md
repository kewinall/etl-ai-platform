# P4-02g 短效雙角色證據與連線啟用

新增 migration `027_connection_proofs.sql`、主機工具 `scripts/p4_issue_proof.py` 及 `POST /api/projects/{project_id}/environments/{environment_id}/connections/{connection_id}/activate`。技術驗證與業務啟用分開：主機工具先以固定 image digest 在 internal Docker network 對 `vertica-lab:5433/AIServer` 逐一確認 `etl_ai_p0_verifier`、`etl_ai_p0_runner` 的身份及 P0 目標表 `SELECT`；兩份 P0 密碼僅在測試期間由主機記憶體經 stdin 送入一次性 worker，不建立副本、不進 API、PostgreSQL、Git 或日誌。lab 暫時降至 6 GiB，持續檢查主機至少保留 3 GiB；結束後停止 lab、移除網路並恢復原 8/16 GiB 限制。

雙角色都通過且連線參照未變時，工具以單一 `INSERT SELECT` 重查 project/environment/connection、version、secret_id、固定目的地及 `UNPROVISIONED` 狀態，寫入 15 分鐘有效的 proof。proof 只含身份、目的地、映像與驗證結果，不含密碼；資料庫 trigger 禁止修改內容或刪除，只容許一次性標記已消費。使用者端沒有建立 proof 的 API；此流程信任持有本機 Docker/DB 操作權的試用管理者。

有 `project_admin` 資格的已登入使用者以 `If-Match` 與 `Idempotency-Key` 呼叫啟用 API。服務在同一交易鎖定 scoped 連線與未過期 proof，核對全部欄位、兩個角色結果與固定映像，再將狀態轉為 `ACTIVE`、標記 proof 已消費，寫入 audit/outbox。舊版本、缺證、過期、錯 scope、錯 secret_id、缺角色或已撤銷均拒絕；同鍵同請求回原結果，同鍵異請求拒絕。`ACTIVE` 在本試用階段標記 `P0_LAB` 來源；P4 gate 逐次確認 lab 正在執行及兩個 P0 專用檔案權限，不讀取內容。

主機 proof 入口（只接受已登記且尚未啟用的固定 TRIAL 連線）：

```bash
python3 scripts/p4_issue_proof.py --project-id <PROJECT_UUID> --environment-id <ENVIRONMENT_UUID> --connection-id <CONNECTION_UUID>
```

2026-10-30 初步實測：兩個 P0 專用角色的固定 JDBC `SELECT` 均 PASS，最低 MemAvailable 分別為 7.52 與 7.70 GiB；測後 lab `exited`、8/16 GiB 已恢復。真實 trial 目前有 1 專案、1 環境、**0 連線參照**，因此本批尚未對 live 連線發行 proof 或執行 ACTIVE 轉換；不能據此採認 P4-02 整項。隔離 PostgreSQL 測試覆蓋 proof/啟用/撤銷交易。正式模式仍拒絕啟用。後續須建立真實參照、完成登入者啟用及把 gate 接入受控 writer，驗證撤權與撤銷即時拒絕後才可進入 P4-03。

本批驗證：`make check` PASS；`make test-p1` 324 unit PASS/145 skip、157 PostgreSQL integration PASS、獨立還原 PASS；主機 proof issuer/gate 專項 4 PASS。P0 lab metadata gate 實機 `P0_LAB_METADATA_PASS`，沒有讀取密碼值；staged 機密掃描及同 SHA CI/部署結果待提交後記錄。驗收之外維持派工暫停、`vertica-lab` exited，無 `.secrets/p4` 真實憑證檔。
