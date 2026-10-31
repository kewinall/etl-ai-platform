# P4-04d3：失聯後可信重新觀察與已提交結案

當 P4 HOP 工作因 heartbeat 逾時變成 `UNKNOWN`，使用者先提出人工核對請求。受控主機依 task UUID 推導唯一的 final writer 容器名稱，確認該容器已不存在；接著用固定 digest 的唯讀 `P4FinalVerifier.java`、固定映像及專用 verifier 身分重新查 Vertica 的 final 與 ledger。核對前後都檢查 writer 容器不存在。只有 `VERIFIED_COMMITTED` 且各一筆、範圍與不可變 publication attempt 完全一致時，內部 bridge 才追加不可變核對收據。一般 HTTP API 不接受外部觀察結果。

原 worker 即使在外部 COMMIT 後、保存第一次 final 收據前失聯，仍可從不可變 publication attempt 的 Run／task／epoch／scope 重新觀察。原收據若存在則一併比對。觀察證據有效五分鐘；逾期可重新執行唯讀觀察並追加新收據，舊收據保留。人工結案命令須帶證據 ID、digest 與理由，並重新確認操作者的專案資料及環境操作資格。佇列更新、舊 worker epoch fencing、audit 與 outbox 在同一 PostgreSQL 交易完成；只在 `VERIFIED_COMMITTED` 時把原工作結為 `SUCCEEDED`，之後 HOP 位置才可被下一工作領取。不自動重跑。

`VERIFIED_ABSENT`、矛盾或不完整的結果一律維持 `UNKNOWN` 並保留 HOP 位置。本批不提供缺席結果的安全結案或自動重播。`ETL_AI_P4_RECONCILE_OBSERVER` 與其他 live P4 旗標保持關閉；P0 runner／verifier 憑證只在已授權的隔離測試中使用。正式試用派工仍須完成專用 runtime 憑證、受控主機程序及 P0 T01–T10 新平台全套正反案例後才可開放。

驗證：`make check`、`make test-p1`、`make test-p4-api-run-vertica`，以及 `ETL_AI_BROWSER_SCENARIO=p4-run-ops sh scripts/test_browser.sh`。整合測試涵蓋過期證據重新觀察、遺失原 final 收據、冪等、權限、竄改拒絕、交易回滾、不可變紀錄及非空獨立還原；隔離 Vertica 測試涵蓋真正唯讀重新觀察、舊 writer 容器阻擋、人工確認與 T05–T09 回歸。瀏覽器以受控合成 API 回應驗證條件畫面、1280／390 像素與鍵盤操作；後端授權與真實 Vertica 行為另由整合測試驗證。每次隔離測試結束均恢復 `vertica-lab` 停止狀態與原 8／16 GiB 限制。
