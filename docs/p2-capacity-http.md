# P2 最大來源檔案 HTTP 容量驗收

`sh scripts/test_p2_capacity.sh` 在新的隔離 PostgreSQL、API、parser、Nginx 與專用 volumes 中，以合成原檔做實際 HTTP 傳輸與解析。執行前須備妥 `.state/p2-parser/capacity.csv`（500,000,000 bytes）和 `.state/p2-xlsx/capacity.xlsx`（100,000,000 bytes），或用 `ETL_AI_CAPACITY_CSV`、`ETL_AI_CAPACITY_XLSX` 指定相同內容的路徑。腳本先核對固定檔案大小和 SHA-256，再以 524,288-byte 分塊傳送；等待持久 parser 收據為 `VALID`，核對摘要、列數與不揭露樣本值的結構分析契約。最後經 API 下載完整原檔，再次核對 bytes 與 SHA-256。隔離服務及 volumes 於結束後清除，失敗時留下沒有憑證的建置／錯誤紀錄。

本地證據 `.state/browser-etl-ai-ci-browser-729823/capacity-result.json`：CSV 500,000,000 bytes、500,000 列，SHA-256 `5e7be67c1072734af078e0a9fdba0e294bcdec4ba1c58a890f607c30224a0a24`，傳輸／解析／下載 98 秒；XLSX 100,000,000 bytes、100,000 列，SHA-256 `4c71699ab24e42cb5131603f6923956bb1bf0d2ef0b8348cec90a6edac6623b5`，13 秒。兩者 parser 與下載摘要均通過。第一次測試 CSV 全流程通過後，測試腳本誤要求 XLSX 提供僅 CSV 收據含有的 `preview_truncated`，故未將第一次結果當作完整通過；改用共同的 `NO_VALUES_IN_DISCOVERY` 契約後，兩種格式完整重跑通過。

此測試 gateway 只在 `127.0.0.1` 開放，證明完整 HTTP 傳輸與解析，不能替代 `192.168.88.0/24` allowlist 或正式試用部署。整合驗收仍需全新安裝、LAN／非 LAN、資源、重啟、備份還原與 rollback。P1 試用環境維持原版。

本批同時重跑 `make preflight`、`make check`、secret/diff 檢查、單元 163 個及 PostgreSQL 整合 133 個與獨立非空還原，均通過；核心瀏覽器證據為 `browser-etl-ai-ci-browser-785810`。第一次核心瀏覽器重跑在多人 S3 卡片等待移除時逾時，驗收腳本改為明確選擇「待審核」且延長等待後，完整重跑通過。CI 仍須在提交後核對同一 commit。
