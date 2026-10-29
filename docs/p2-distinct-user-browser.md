# P2-07 不同使用者瀏覽器驗收

隔離瀏覽器驗收使用五個獨立帳號與 browser context：來源上傳者、資料負責人、編輯者、審核者、唯讀觀察者。每個帳號透過啟用連結設定密碼並從畫面登入，測試資料均為合成資料。管理員只建立帳號、專案成員資格及 TRIAL 審核環境授權；業務操作由各自帳號完成。

測試走真實 `/api` 與 PostgreSQL：編輯者建立作業、需求、來源契約及設計；來源上傳者透過畫面傳 CSV，資料負責人透過畫面核對原檔並確認。編輯者固定來源批次及 S2 證據、送審 S2/S3；不同的審核者透過審核中心檢視規格並核准。編輯者建立正反例測試集，審核者透過畫面確認預期答案並執行樣本評估，結果為 PASS。

同一流程檢查第二專案拒絕、唯讀者無法讀取測試集、來源上傳者無法建立作業，以及撤除來源上傳者的成員資格後無法讀取上傳與作業。1280 與 390 像素的核心畫面沒有水平溢出；審核鍵盤 Enter 操作通過。隔離測試的 gateway 只綁本機 loopback，不能用這項結果替代試用環境的 LAN allowlist 驗收。

執行 `sh scripts/test_browser.sh` 後，證據在回報的 `.state/browser-.../`：`result.json`、`multiuser-result.json`、`multiuser-review-390.png`、`multiuser-oracle-390.png`。沒有把測試密碼、啟用 token 或 cookie 寫入證據。

本批通過的本地瀏覽器證據：`browser-etl-ai-ci-browser-611146`。`make preflight`、`make check`、secret scan 與差異檢查通過；單元測試 163 通過、120 個 PostgreSQL 依賴案例略過；PostgreSQL 整合 133 通過，migration、非空資料及原檔的獨立還原通過。CI 與固定映像仍以本批提交後的驗證紀錄為準。完整 P2 尚需實際上限檔案傳輸、全新安裝、LAN 與非 LAN、資源、重啟、備份還原及試用部署驗收；P1 試用環境維持原版。
