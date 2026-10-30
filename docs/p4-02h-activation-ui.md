# P4-02h 受控連線啟用畫面

環境連線 UI-09 現在於 TRIAL、`AIServer`、`UNPROVISIONED` 且目前登入者為專案管理者時，提供「以驗證證據啟用」。操作員必須先以主機端 `scripts/p4_issue_proof.py` 完成 P0 專用 runner/verifier 的固定唯讀探測；畫面不蒐集密碼、不顯示 secret ID，也不代替技術驗證。啟用前向使用者確認，之後呼叫受後端授權保護的 `/activate`，傳送目前版本的 `If-Match` 與冪等鍵。沒有有效的 15 分鐘雙角色證據時，後端拒絕；UI 顯示錯誤且保留未啟用狀態。撤銷後啟用按鈕消失。

本批驗證：`make check` PASS；`make test-p1` 324 unit PASS／145 skip、157 PostgreSQL integration PASS、獨立還原 PASS。`ETL_AI_BROWSER_SCENARIO=p4-connections sh scripts/test_browser.sh` 在 1280／390 像素及鍵盤操作通過，實際呼叫 API 確認缺證回 `CONNECTION_PROOF_REQUIRED`、狀態未變、撤銷後無啟用按鈕，且無 JS error 或橫向溢出。瀏覽器證據位於 `.state/browser-etl-ai-ci-browser-234598/`，該目錄是本機測試資料，不進版控。

此批仍未在 live trial 對真實連線發行 proof 或由已登入使用者啟用，也沒有把執行 gate 與實際 writer 綁定；**P4-02 整項未驗收**，派工保持暫停。後續須在受控 task/worker 內綁定 actor、連線引用與租約，並驗證撤權／撤銷／過期 lease 不能開始寫入。P4-03／P4-04 不得提前採認。
