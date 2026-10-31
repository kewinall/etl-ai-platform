# P4-03d：S4 與試用 Run 操作畫面

## 範圍與安全邊界

本批加入 S4 固定證據送審、審核前重新核對、Run 清單／詳情／撤銷與操作畫面。S4 送審只引用目前環境的固定候選成果、PASS 樣本驗證與已啟用連線；後端每次重新建立指紋。TRIAL Run 發行和 P4 佇列綁定仍以獨立開關控制，部署預設關閉，且試用佇列保持暫停。本批沒有 Vertica writer，也不授予真實寫入能力。

## 操作契約

- S4 送審前，畫面從 API 取得固定候選成果、樣本驗證、連線及合格審核人；使用 `execution-review-context` 驗證目前指紋。審核人查看固定成果與收據後，須重新核對目前證據才能按核准。後端仍在核准交易中再驗一次。
- `GET /api/projects/{project_id}/jobs/{job_id}/runs?environment_id=...` 與單筆詳情逐次要求專案資料資格及該環境 execute 權限。列出目前授權、期限、佇列狀態與是否須核對。畫面顯示未開放能力與阻擋原因。
- `POST /api/projects/{project_id}/jobs/{job_id}/runs/{run_id}/revoke` 只允許原申請者，需 10–2000 字理由與 Idempotency-Key。同鍵同內容回原結果，同鍵異內容拒絕。撤銷 grant 與排隊中工作的取消在同一 PostgreSQL 交易完成，並記錄 audit／outbox。RUNNING 或 UNKNOWN 工作仍佔配額，必須人工核對；撤銷不會把工作重新排入。
- 佇列 API 回傳能力開關，畫面據此顯示 Run 發行與排隊控制。前端顯示只是提示，所有操作仍由後端逐次檢查。

## 驗證與後續

`make check`、`make test-p1`、`ETL_AI_BROWSER_SCENARIO=p4-run-ops sh scripts/test_browser.sh` 分別驗證契約與型別、隔離 PostgreSQL 交易和還原、1280／390 像素及鍵盤操作。完整 commit、pipeline、備份與部署證據記在本批 WS-0059 handoff。

下一批 P4-04 應完成受控 writer 與 grant 原子消耗、外部寫入前後核對、UNKNOWN 人工復原及 P0 正反 oracle 在新平台重跑。未通過前不得啟用 live Run 發行或 P4 派工。
