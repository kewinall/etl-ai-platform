# P2-01 來源欄位型別建議

CSV／XLSX 解析子程序在驗證既有來源契約時，從原始 lexical 值取前 20 列、最多前 1,024 欄產生建議。結果只含欄位名稱、型別、觀察到的空值與取樣數；沒有來源值。前導零識別碼保留為 STRING；INT64、精確 DECIMAL、BOOLEAN、DATE、DATETIME 依固定規則判斷，混合或無足夠值時建議 STRING／標示樣本不足。DATETIME 時區仍須人核對。預覽遮蔽不會遮掉這些結構性建議。

建議的 `contract_effect` 固定為 `NONE_UNTIL_HUMAN_SAVE`，所有欄位均標示 `needs_confirmation`。畫面顯示「尚未套用」，使用者需核對欄位用途及完整資料，再自行修改並保存來源規格版本；既有來源上傳仍綁定原契約與原檔 digest，不會被建議自動改寫。取樣未見空值不代表欄位不可空。

這項能力依目前平台流程在完成一次上傳與驗證後提供交叉核對建議；首次建立來源契約仍由使用者輸入欄位。原 P2-01 的資料負責人對固定來源版本及樣本摘要確認、完整 P2 端到端與部署驗收仍待下一批完成。試用平台維持 P1 版本。

驗證：完整單元測試 152 PASS／103 PostgreSQL 未連線跳過；另以隔離 PostgreSQL 執行 116 PASS，包含建議型別不自動修改來源版本、權限、非空 parser receipt／來源原檔的獨立還原。瀏覽器 `.state/browser-etl-ai-ci-browser-3067634/result.json` PASS，涵蓋真實 XLSX 型別建議、未套用提示、390px 畫面、遮蔽／原始樣本及現有 S3 流程。`make check`、secret scan 與 preflight PASS。此批提交後仍須以相同 commit 的 GitLab CI 終態為準。
