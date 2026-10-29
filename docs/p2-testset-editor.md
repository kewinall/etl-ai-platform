# P2 測試集、人工答案確認與樣本評估介面

接續 f651e25f32be1152ce1611fe642cd90c2463f294／GitLab CI39 全部成功。沿用 migration013/014 與既有授權 API，本批未新增後端執行權或資料庫 migration。

## 實作

- 表單輸入測試目的、需求對照、各來源樣本與預期資料／預期錯誤；依固定設計的來源與目標欄位編輯。
- NULL、空字串、布林值與精確數字文字明確區分；反例可指定缺少欄位，預期錯誤限制既有後端 allowlist。
- 固定測試集保存／下載／歷史；Portal 持有草稿，跨頁與原帳號重新登入保留。If-Match 衝突保留本頁與伺服器草稿，明確採用目前基準後再保存。
- 未輸入案例的全新空白測試集可跟隨目前設計；已有輸入或已保存內容不自動變換設計基準。新舊來源／欄位／需求差異顯示並由人核對。
- 保存回讀後端正規化答案，不以執行結果填入預期答案。人工確認要求勾選、目前環境與固定版本；正式不同自然人限制仍由後端強制。
- 評估按鈕僅在答案已確認、無未保存內容、基準一致時啟用。顯示 PASS／FAIL／ERROR、案例結果與不可變紀錄下載；舊結果保留並顯示阻擋原因。只處理樣本，不寫入目標、不授予 ETL 執行權。

## 實測

- `sh scripts/test_browser.sh`：最終 PASS，`/tmp/etl-ai-testset-ui-browser-final.log`；證據 `.state/browser-etl-ai-ci-browser-2783065/result.json`。
- 真實 API／PostgreSQL：從表單建立兩個案例（北區計數正例、無效整數反例），人工故意輸入錯誤答案得到 FAIL；修改答案、雙頁衝突／採用基準／鍵盤重存，再人工確認得到 PASS，反例精確匹配 INTEGER_INVALID。
- 明確勾選確認、未保存答案阻擋評估、跨頁 buffer、登入逾時後原帳號 buffer、需求已變更的狀態與評估阻擋均通過。
- 1280／390 無水平溢出、browser_errors 為空；`testset-editor-1280.png`、`testset-editor-390.png` 保存於同證據目錄。
- 既有七種設計表單、S2/S3 審核、CSV140000／XLSX parser、續傳／錯檔拒絕／原檔下載、來源與需求衝突同次通過。
- TypeScript／Vite build PASS；本批後端未修改，PostgreSQL 非空還原／parser runtime／image 掃描仍需同 commit CI gate。

## 修復與限制

- 第一輪2765195在瀏覽器啟動前退出，原紀錄不足以定位根因，未宣稱該輪通過。啟動等待失敗現在輸出 DB／API 診斷。第二輪2772939啟動成功，發現空白測試集綁舊設計；修復後最終2783065全部通過。
- 本批不宣稱 P2 整階段完成或已部署。P2 fresh install、LAN HTTP、最大來源檔案、部署／備份還原／回復等整合驗收仍待完成，之後才能進 P3。
- S4–S7 未開放；正式真人第二人／HTTPS／NAS RPO/RTO 待各階段實證。P1 runtime 與停止的 vertica-lab 保持原狀。
