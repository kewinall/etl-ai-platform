# P2 友善設計編輯介面

接續 S3 審核批次 42239ca30bdf76067986be6ddf8f589f43c12868（GitLab CI37 success）。本批提供可操作的 Design v1 表單；P2 全階段尚未驗收，試用部署仍為 P1。

## 功能

- 設計需求與驗收文字、最多兩個來源、七種轉換（SELECT、CAST、FILTER、SORT、DEDUPLICATE、AGGREGATE、LEFT_JOIN）、需求對照與目標欄位，皆可用表單編輯。
- 欄位提示只協助輸入，後端獨立驗證完整流程與型別。保存後取得固定設計預覽，再走既有 S3 送審／退回／核准。
- NULL 篩選與空字串分開；精確數值使用文字，布林值使用選單。APPEND／REJECT_BATCH 沿用核定契約。
- Portal 持有設計 buffer，跨頁保留；共用既有帳號／session 所有權機制。If-Match 衝突保留本頁內容與伺服器草稿，採用更新的需求／來源／設計基準須明確操作。
- 可另存、載入設計草稿；需求草稿清單排除設計與測試集草稿。未保存需求會阻擋設計保存。

## 驗證證據

- `sh scripts/test_browser.sh` 最終 PASS，完整記錄 `/tmp/etl-ai-design-editor-browser-final.log`。
- `.state/browser-etl-ai-ci-browser-2658020/result.json`：實際 API 下從表單建立七種轉換、保存、跨頁保留、雙頁衝突草稿、採用新基準後鍵盤保存，以及 S3 退回／重送／核准均通過。
- 同次既有 CSV 140000 列、XLSX 真實 parser、續傳、錯檔拒絕、原檔下載、S2、session 逾時需求 buffer、權限／版本衝突流程通過；browser_errors 為空。
- 1280／390 無水平溢出；`design-editor-1280.png`、`design-editor-390.png` 與 `design-conflict-390.png` 保存於上述證據目錄。檢視原尺寸局部畫面確認欄位、按鈕與文字可讀。
- 初次 frontend Docker 建置只執行 Vite build，不能視為 TypeScript 通過；`git diff --check`、secret scan、preflight PASS。CI38 的 frontend-check 發現排序列泛型將 ASC／LAST 推論為 string；修正為明確 Items<Order>，並將 Docker 建置入口改為 npm run check，讓本地瀏覽器建置也包含 TypeScript gate。後端未修改，整體 PostgreSQL／非空還原／parser 重啟與失聯／image 檢查由同 commit GitLab CI 再驗證。

## 邊界與接續

這是 P2 手動設計，沒有 AI 自動生成或目的地寫入。設計 buffer 的 session 所有權沿用已驗證機制；本批新增的直接瀏覽器證據為跨頁與雙頁衝突，未另宣稱設計專屬逾時案例。測試集、人工答案確認、樣本評估介面與 P2 完整部署／LAN／最大檔案／復原驗收仍待完成。S4–S7 未開放，vertica-lab 保持停止。

CI38 修復驗證：`docker build --target build -t etl-ai-editor-typecheck frontend` 通過 TypeScript 與 Vite（`/tmp/etl-ai-editor-typecheck.log`）。修復僅補泛型型別與建置 gate，輸出主 bundle 仍為 `index-C-qjpytD.js`，與最終瀏覽器驗證版本一致；未改動執行邏輯。CI38 保留 failed 歷史，以修復 commit 的新 pipeline 作為交付 gate。
