# P1 驗收與邊界（R1 v1.53 實作修訂）

本文件對照原 v1.52 任務 ID；不取代或覆寫原交接包。
原始碼主來源依開工後指示改為本機 private GitLab `root/etl-ai-platform`，project 2。
試用入口為 `http://192.168.88.150:18443`，只允許 `192.168.88.0/24`。

## 任務與證據

| 原任務 | 實作／驗證證據 |
|---|---|
| P1-01 工程骨架 | Compose、lockfiles、固定 base digest；GitLab 同 SHA 五個 jobs；secret/image gate |
| P1-02 資料與成果 | migration 001–006、複合 project FK、不可變 revisions/artifacts；test_data、獨立 DB restore |
| P1-03 API 與命令 | 版控 OpenAPI、If-Match、digest/idempotency；併發保存與重送測試 |
| P1-04 登入 | 首位啟用、12–128 密碼、5次/15分、idle30分/absolute8h、session 撤銷、單次 token；test_auth |
| P1-05 授權 | project/environment 逐次驗權、管理員無業務 bypass、原檔下載撤權拒絕；test_auth/test_data |
| P1-06 修訂 | Job/Revision、差異、409 與持久衝突草稿；test_events 與兩頁真實瀏覽器驗證 |
| P1-07 事件 | audit/outbox 同交易、通知重送去重、失敗不撤銷業務交易；test_events/test_todos |
| P1-08 核准 | 七階段索引、S2 證據指紋、舊頁拒絕、核准失效、正式不同自然人；test_reviews |
| P1-09 審核中心 | 真實 API、規格/差異/證據、退回/改派、期限與一次提醒；1280/390、鍵盤驗證 |
| P1-10 導覽與狀態 | 專案/環境脈絡、session 失效輸入保留、版本與阻擋原因；browser_acceptance |
| P1-11 佇列 | PG durable queue、公平/FIFO、AI1/HOP1、heartbeat/lease fencing/UNKNOWN 保留 slot；test_queue |

## SOP 必測案例

1. 跨專案 ID、直接下載與撤權：`test_real_auth_project_environment_and_download`、`test_artifact_download_revoke_and_hash`。
2. Session 到期、停用、重設、一次性 token：`test_idle_absolute_and_logout_revocation`、`test_reset_disable_token_expiry_and_replay`。
3. 兩人修訂衝突且草稿保留：`test_two_users_conflict_draft_survives_relogin`，另有 LAN 瀏覽器兩頁實測。
4. 同鍵同內容／異內容：`test_idempotency_concurrent_and_mismatch`、各 management/review/queue 命令測試。
5. 舊頁、缺證與變更後核准：`test_new_revision_preserves_history_and_rejects_old_page`、`test_missing_tampered_cross_revision_and_future_evidence`、save/approve race。
6. 通知失敗及重送：`test_failed_delivery_preserves_revision_and_retry_is_unique` 與交易注入失敗測試。
7. 重啟與過期 worker：`test_process_restart_does_not_drop_or_replay_work`、`test_lost_worker_retains_slot_and_is_fenced`；另實測部署容器重啟後全表/sequence/成果摘要一致。
8. TRIAL 自審、正式自審阻擋、未就緒功能：`test_trial_approval_atomic_snapshot_and_idempotency`、`test_production_same_person_other_account_denied_distinct_allowed` 及 CAPABILITY_NOT_READY 測試。

## 操作驗收方法

- 同 commit CI 成功後登錄固定 image IDs，首次空白部署並驗證 readiness、匿名 API 401、前端入口。
- LAN 位址從主機實測正向存取；非 LAN Docker bridge 來源實測 HTTP 403。沒有宣稱已測其他實體 LAN 裝置。
- 真實 Chrome 在 LAN 部署完成合成帳號、專案/權限、修訂/證據/審核、待辦及衝突驗證。
- 空白與含資料備份均使用加密 restic、全量讀取檢查及新隔離 volumes 還原，比對表/sequence/成果 bytes。
- 相容固定映像 rollback 與指定備份新 volumes 切換分開演練；不相容 schema 的自動選擇另以注入外部邊界的政策測試覆蓋。
- 不以政策測試宣稱未來 migration 的復原已通過；每個新 migration 仍需依 SOP 取得當批真實證據。
- 所有失敗現場與原 volumes 保留；不執行 `down -v`，不自動重播工作。

## 已修正的實機問題

1. PostgreSQL 初始化暫存 Unix socket server 會短暫讓 pg_isready 成功，隨後關閉。已改為檢查正式 TCP listener；完整備份還原重跑通過。
2. 此 Docker 環境的 archive/cp 端點無法取得容器 tmpfs 啟用檔。改為 exec stdout 直接串流至已建立的 0600 私有檔案；不把 token 放入工具輸出或日誌。

## P1 功能邊界

P1 審核實作支援需求 S2 與七階段狀態索引；後續階段必須有其真實能力與證據才可進入。
AI 產生與真實 Hop/Vertica 執行保持未就緒。受控測試 worker 只驗證排隊、持久化與 fencing。
正式 HTTPS、第二自然人營運、NAS 排程與 RPO/RTO 證據由 P2–P7 依既定順序完成。
本機維護備份會短暫停止寫入，不是線上備份或異地備援。

最終 runtime 結果與 commit/image/backup 參照見 `docs/evidence/p1-runtime/`；
首位管理員必須由 owner 使用本機私有啟用檔自行設定，測試帳號不作為交付帳號。
