# P2-01 檔案優先補強驗收

本批對現有檔案優先流程新增兩類可重跑驗收，不變更正式 API 契約。PostgreSQL 整合測試確認 CSV 宣告大小恰為 500,000,000 bytes、XLSX 恰為 100,000,000 bytes 時可建立 intake，超出 1 byte 時回 422；並驗證不同使用者的上傳、結構讀取、原檔下載、人工採認與撤權。這是入口邊界檢查，尚未證明 500 MB／100 MB 實際檔案傳輸與解析的容量表現。

隔離瀏覽器驗收在 CSV 第二個分塊中斷後，實際重啟測試 API 與 parser 容器，保留身分金鑰與 PostgreSQL／原檔 volume，再重新開頁、從伺服器接收位置續傳。之後檔案驗證、資料負責人確認、同一原檔下載與既有 S2／S3 流程均通過。`scripts/test_browser.sh` 的測試身分金鑰只在初次建立；重啟不會換金鑰，與試用環境持久金鑰行為一致。瀏覽器證據：`.state/browser-etl-ai-ci-browser-4102643/result.json`。

本機 `make check`、secret/diff check 通過；獨立執行的單元測試 162 PASS、117 個需 PostgreSQL 的案例跳過；PostgreSQL 129 PASS，含非空資料庫與原檔獨立還原。曾同時執行多個測試容器，隔離子程序出現 8 個 `*_PROCESS_FAILED`；其他測試結束後單獨重跑為 162 PASS，故後續本機驗證依序執行共用掛載的測試，不把該次並行結果當作通過證據。

本批仍待同一 commit 的 GitLab CI。P2-01 的實際上限檔傳輸／解析、完整新安裝與試用部署驗收，連同 P2-03–07，仍在完整 P2 閘門之前。試用環境保持 P1。
