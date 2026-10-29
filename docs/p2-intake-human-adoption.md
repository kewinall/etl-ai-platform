# P2-01 原檔與人工來源契約採認

檔案優先 intake 完成隔離結構分析後，具來源編輯與資料讀取資格的使用者可取得 `adoption-context`。其 fingerprint 綁定專案／Job／intake、原檔 SHA256 與大小、分析 attempt 與收據 digest、實際格式、sheet、標題列及欄位順序。使用者明確提交 `acknowledged: true`、欄位型別與分類、指定有效 `source_owner`、業務日期與批次，才能呼叫 `/intakes/{intake_id}/adopt`。

採認時重新驗證 fingerprint、原檔 bytes/SHA256、欄位名稱與順序、CSV/XLSX 格式和 XLSX sheet／標題列。建立來源契約版本與待解析上傳在同一資料庫交易中完成；`source_uploads.intake_id` 具同專案／Job 外鍵與唯一約束。待解析上傳指向 intake 既有唯讀原檔，不複製或改寫原檔。新契約需要依自身型別重新解析同一份 bytes；解析有效後，仍須由指定資料負責人對契約版本、驗證收據及原檔摘要執行既有 `source-confirmation`。採認、驗證與確認均不自動執行 ETL。

「先上傳檔案建立來源」畫面已串接 CSV／XLSX 檔案優先流程。使用者可選檔、查看或續傳、查看結構與型別建議、逐欄修改型別及資料分類、選擇資料負責人，並明確確認後保存契約。畫面不顯示儲存格樣本值，也不將樣本傳送給 AI。保存後自動顯示既有「來源檔案與批次」的同一原檔重新驗證結果；仍須資料負責人確認。原檔分析建議不會自行生效。

實際瀏覽器驗收 `browser-etl-ai-ci-browser-4008326` 通過：CSV 與 XLSX 均從空白來源上傳、分析、人工確認、採認、依新契約重新驗證、資料負責人確認；下載 SHA/bytes 與上傳原檔相同。CSV 人工確認頁在 390 像素無水平溢出，並以鍵盤保存。此批只完成畫面串接，P2-01 的檔案上限、重啟／恢復及權限整合驗收與完整 P2 驗收仍待完成；試用平台維持 P1。

後端本機驗證基準：`make preflight`、`make check`、secret/diff check 通過；單元 162 項通過、115 項 PostgreSQL 案例於無資料庫環境跳過；PostgreSQL 127 項通過，含採認後同一原檔指向的非空資料庫／獨立 volume 還原通過。新畫面提交後仍須由同一 commit 的 GitLab CI 驗證。
