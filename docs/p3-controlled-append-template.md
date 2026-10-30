# P3-05m 受控 APPEND 輸出範本

原始 P3-05 任務 `backlog-readable.json` 第 36 列要求 CSV／XLSX、基本轉換與受控 APPEND 輸出範本；正常及錯誤型別案例需能生成可由 Hop 解析的設定，保留欄位血緣、NULL 與精度，且不得接受任意 SQL、腳本、下載套件或機器專屬路徑。此批補足前一批只含 QA CSV sink 的缺口。實際寫入驗收屬 P4-09。

`backend/app/hop_append_template.py` 以 P0 保存、SHA-256 `667293956bc6cd64242a1d20ba496fa6b9e9dc3f0f55409d7c19b08d173a1cd3` 的 Hop 2.12 `TableOutput` 範本生成草稿。`connection`、`schema`、`table` 固定為 P4 staging 未綁定標記；`truncate=N`、`ignore_errors=N`、`specify_fields=Y`、`use_batch=N`，欄位一對一映射，目標識別名稱只允許安全 SQL 識別格式。manifest 綁定原檔、來源契約、設計／plan、目標規格、每個節點的欄位與規則血緣、HPL bytes 和固定映像 digest；明示連線與批次識別均 `UNBOUND`、`execution_ready=false`。沒有 DB metadata、密碼或真正寫入權。

`make test-hop-append-draft` 先產生 CSV、XLSX 及 CAST 錯誤型別草稿，核對 XML、範本 digest、欄位映射與安全旗標；接著在無網路、唯讀且沒有 DB metadata 的固定 Hop 容器原生載入。三個草稿均載入來源與轉換元件，TableOutput 因連線未綁定而在管線開始前失敗，無 `Finished processing` 或資料庫寫入。這個預期失敗只用於內部解析驗證；產品 `capability_compiler.render()` 與派工入口仍關閉。P3-06 才處理聚合、去重與 JOIN；P3-07 負責候選成果完整檢查、持久化與設計修訂綁定。
