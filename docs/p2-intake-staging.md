# P2-01 檔案優先輸入：持久原檔暫存基礎

`source_intakes` 與 `intake_chunks` 將尚未有來源契約的 CSV／XLSX 原始 bytes 綁定至專案及作業。資料庫保存宣告的 SHA-256、大小、格式、工作表／標題列、分塊位置與建立者；原檔仍以不可變物件寫入專用成果 volume。分塊可由持久位置續傳，同位置不同內容拒絕；封存時重新核對每個分塊、連續性、總大小與整檔 SHA-256。逾時、取消及角色撤銷沿用現有授權邊界。

新舊上傳共用一個全平台上傳時段，並使用相同 advisory transaction lock，避免兩種流程同時占用 parser／磁碟入口。來源契約上傳的既有行為沒有放寬。不可變欄位及分塊由資料庫約束保護；操作清單新增 `intake_blobs`，每次備份／還原驗證重新核對暫存原檔與分塊摘要。

驗證：`make check`、完整單元測試 162 PASS（108 個 PostgreSQL 案例在無 DB 模式跳過）、隔離 PostgreSQL 整合測試 120 PASS、migration／非空資料庫與獨立 volume 還原 PASS、瀏覽器 `.state/browser-etl-ai-ci-browser-3503366/result.json` PASS。此批仍須以相同 commit 的 GitLab CI 終態為準。

目前只建立持久資料與內部操作，沒有公開檔案優先上傳 API、parser 派工或畫面；暫存檔案也不能自動建立來源契約或啟動 ETL。下一批須接上受控 parser 收據、失聯核對、權限與人工確認，再評估完整 P2-01 驗收。試用平台維持 P1 版本。
