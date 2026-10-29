# P2 隔離部署與復原驗收

P2 的固定映像先在獨立 Compose project、網路、資料 volume、憑證及備份庫驗收。試用版 `etl-ai-trial` 繼續服務於 18443；隔離演練使用 18444。演練失敗時保留現場，不刪除 volume。

## 操作

1. 先執行 `make preflight`、`make check`、`make test-p1`，確認同一 commit 的 CI 全部成功，並用 `python3 scripts/trial_ops.py register --commit <40-character-sha> --pipeline <id>` 登記固定映像。
2. 執行 `python3 scripts/test_p2_isolated_deploy.py --release .state/releases/<40-character-sha>.json`。
3. 回讀 `.state/etl-ai-p2-drill-<id>/evidence/p2-isolated-result.json`，確認 `status=PASS`。演練完成會停止該 project 的服務，保留加密備份、還原 volume 與失敗現場供查核。

演練會檢查 P1 readiness、原部署紀錄、容器身分與 migration 指紋；建立獨立網路與空白資料庫；驗證 LAN 可達與非 LAN 403；經實際 HTTP 上傳 CSV、解析並保存不可變原檔；重啟 API／parser；建立 restic 備份並還原至獨立 volume；加入故意多出的一筆作業後執行明確回復，再比對原資料與修訂。P1 的指紋須始終相同。

Nginx 使用 Docker DNS 動態解析 API 服務。API 容器重建後，舊容器位址失效；固定上游位址會讓恢復後的請求得到 502。映像建置時執行 `nginx -t`，隔離演練再透過 API 重建、備份後恢復及回復後讀取驗證代理行為。

既有 P1 固定映像仍採啟動時解析上游。`backup-verify` 恢復 writer 後會重啟 web，讓它重新取得 API 位址，再做 smoke。2026-10-29 的 P1 實測備份 `ba008ba0875b4ecaa1f03ba6404f839f` 為 COMPLETE，獨立還原通過，P1 readiness 恢復 200；同日首次升級嘗試因這個舊版閘道問題在 migration 前停止，備份 `c24dbf2a9d444d16aab683166fcbbe8a` 亦為 COMPLETE。

此項驗收只證明 P2 隔離流程。部署至 18443 前，仍須對既有 P1 建立可驗證備份、檢查資源與 LAN 限制，再套用同一 CI commit 的固定映像並完成試用驗收。P3 的 AI 產生及 P4 的 Vertica 寫入尚未啟用。
