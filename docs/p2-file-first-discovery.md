# P2-01 檔案優先輸入：隔離結構分析基礎

新增 `discover` 解析模式，讓既有受 Landlock／seccomp／資源限制保護的單次解析子程序，能從尚未有來源契約的 CSV／XLSX 原檔產生結構建議。結果固定綁定原檔 SHA-256 與大小，列出欄名、資料列數、最多 20 列觀察所得的型別建議；不回傳儲存格樣本值，也不建立或改寫來源契約。`contract_effect` 為 `NONE_UNTIL_HUMAN_SAVE`。

CSV 依嚴格 UTF-8 與既有逐列解析器檢查欄名、重複、缺欄、引號、跳脫與全檔欄數。XLSX 沿用既有 ZIP／OOXML 安全檢查、工作表選擇、shared strings、公式拒絕、列欄定位與全檔檢查。只有欄名先當作文字契約用於結構驗證；型別建議不會自動轉成有效契約。既有正式來源解析模式仍維持原契約綁定與失聯保護。

驗證：新增 CSV／XLSX 正反案例及隔離子程序摘要綁定測試，並重跑原解析隔離測試。`make check`、完整單元測試 162 PASS／105 PostgreSQL 案例跳過、獨立 PostgreSQL 整合測試 117 PASS 與非空資料／原檔還原、隔離瀏覽器 `.state/browser-etl-ai-ci-browser-3361536/result.json` PASS。此批仍須以相同 commit 的 GitLab CI 終態為準。

這一批只提供後續檔案優先持久上傳／人工確認的解析基礎；尚未提供對外 intake API 或使用者畫面，不能視為 P2-01 完成。P2 整體驗收與試用部署仍待後續批次。
