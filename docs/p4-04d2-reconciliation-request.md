# P4-04d2：人工核對請求

P4 真實 Run 的 HOP 工作失聯並進入 `UNKNOWN` 後，具備專案 `operator`、環境 `execute` 與專案資料讀取資格的使用者，可在工作佇列填寫原因並申請人工核對。API 使用 `Idempotency-Key`；同鍵同內容回傳原結果，同鍵異內容拒絕。請求與 Run、task、worker、epoch 綁定，寫入不可變紀錄，並在同一交易中產生 audit 與 outbox。重複申請及跨專案存取會被拒絕。

此操作只建立 `AWAITING_EXTERNAL_PROOF` 請求。工作維持 `UNKNOWN`，HOP 配額保留；不宣告 Vertica 寫入結果、不結案、不釋放配額，也不重新執行。下一批須建立獨立、可信且與該次嘗試範圍綁定的外部觀察證據，再由受權人確認。只有能證明舊 writer 已停止、資料庫 guard 與 final／ledger 結果一致時，才可安全結案；矛盾或不足的證據維持 `UNKNOWN`。

驗證入口：`make check`、`make test-p1` 與 `make test-p4-api-run-vertica`。PostgreSQL 整合測試涵蓋權限、交易回滾、冪等、不可變紀錄及非空備份還原；隔離 Vertica 回歸覆蓋 T05–T09。瀏覽器畫面只有在 P4 真實工作處於 `UNKNOWN` 時顯示申請表單；試用環境尚未開啟真實 P4 派工，因此本批不在 live 建立測試工作。
