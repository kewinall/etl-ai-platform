# P4-04e2 — Runtime staging 目的地綁定契約

`bind_staging` 可由受信任的執行流程明確選擇固定的 `etl_ai_p4_stage`，並將 schema、Run 專屬表名與摘要一併封入 HPL 和 manifest。既有隔離測試預設仍使用 `etl_ai_p4_trial`。

Host 與隔離 Hop 共用的 bundle validator 必須收到同一個預期 schema。未明確傳入時僅接受 `etl_ai_p4_trial`；不接受其他 schema、錯誤 HPL sink 或 manifest。這防止將已核准 bundle 導向未核准的 Vertica 目的地。

本批只處理候選產物到 staging bundle 的目的地契約。尚未讓正式 Run 選擇此 schema，也沒有建立 Run 專屬表、授權專用角色、啟用 P4 worker 或寫入 Vertica。進入下一批前須完成這些邊界並重跑隔離正反驗收。

驗證：`make check`、`make test-p1`；CI 必須綁定提交 SHA。部署後確認 queue 仍 paused、P4 live flags 關閉、execution_runs 數量未增加，`vertica-lab` 仍停止。
