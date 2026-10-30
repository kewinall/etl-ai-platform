# P4-02 環境連線與機密引用驗收

原 61 任務中的 P4-02 是「完成環境連線與機密引用」。本批以 TRIAL 的固定 `vertica-lab:5433/AIServer` 為驗收範圍。正式模式的 HTTPS、不同自然人覆核與正式憑證配置屬後續 P7 門檻；目前 API 拒絕正式環境連線登記與啟用。

| 驗收點 | 可重查證據 | 結果 |
|---|---|---|
| 專案／環境隔離與無機密 API | `backend/tests/test_p4_connections.py`；跨專案、非管理員、任意 endpoint/password 欄位拒絕；資料庫 `secret_id` 不進 API | 通過 |
| 試用真實目的地與最低能力 | 2026-10-31 live `aiserver_trial`，專案「內政大數據」、TRIAL 環境 `Test-MOI`；固定目的地 `vertica-lab:5433/AIServer`；`scripts/p4_issue_proof.py` 真實 P0 verifier/runner 同次隔離唯讀 SELECT 回 `P4_TWO_ROLE_PROOF_ISSUED` | 通過 |
| 短效證據與登入啟用 | live proof 綁定 scope、連線版本、secret ID、目的地與固定映像；使用者於 15 分鐘內由 UI 啟用，資料庫回讀 `ACTIVE`、版本 2、兩角色 verified、proof 已消費 | 通過 |
| 審計與通知 | live `connection_registered`、`connection_activated` 各一筆；對應 outbox 為 delivered、attempts=1，站內通知各一筆 | 通過 |
| 撤權與撤銷後重新檢查 | `test_active_connection_gate_rechecks_grant_and_revoke_against_database` 在隔離 PostgreSQL 中以真實 API 啟用、給予 execute、撤回 execute、重新給予、撤銷連線；主機 gate 的實際 SQL 讀取同一資料庫，撤權與撤銷後立即拒絕。live 登入者只有 review grant，`p4_execution_gate` 返回 `execute grant denied` | 通過；live 主要連線保留，不做破壞性撤銷 |
| 失效與重送 | `backend/tests/test_p4_activation.py` 覆蓋缺證、過期、錯 scope/secret/version、缺角色、舊版本、冪等重送、證據不可修改／重用及撤銷後不能再啟用 | 通過 |
| 執行隔離 | live `queue_control.paused=true`、`P4_EXECUTION` 工作數 0；`vertica-lab` 測後 exited，原 8/16 GiB 限制恢復；主機 gate 輸出 `write_authorized=false` | 通過 |

本批完整驗證：`make preflight` PASS（可用記憶體 7.55 GiB、預估餘裕 3.55 GiB、磁碟 793.29 GiB）；`make check` PASS；`make test-p1` 334 unit PASS／147 skip、159 隔離 PostgreSQL integration PASS、非空 artifact 與獨立資料庫還原 PASS。CI、固定映像、部署與部署後備份證據由同 SHA release／handoff 記錄。

## 階段邊界

P4-02 證明 TRIAL 連線生命週期、機密引用與執行前重新驗權。它**沒有**產生一次性寫入授權，也沒有真正 writer。`ACTIVE` 只表示已驗證的連線引用，不表示可執行 ETL。P4-03 必須建立核准 Run、不可變執行快照、一次性 grant 與受保護的 P4 派工；P4-04 必須在真正 Vertica 寫入邊界原子消耗 grant，重驗撤權／撤銷／過期租約與 UNKNOWN 核對，並重跑 P0 正反 oracle。這些驗收不得由本批測試轉記。

在 P4-03/04 通過前，派工維持暫停，試用連線不取得寫入能力，Vertica lab 僅在受控測試期間啟動；不自動重播 ETL。
