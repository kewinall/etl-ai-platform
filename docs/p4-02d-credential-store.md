# P4-02d 主機端憑證暫存與實體撤銷

`scripts/p4_credentials.py` 是只在主機本機操作的入口，不是 Web/API 功能。操作前以專案、環境、連線三個 UUID 向 `etl-ai-trial` 的 PostgreSQL 查驗目前引用；只接受 TRIAL、固定 `vertica-lab:5433`、`UNPROVISIONED` 狀態。它不從瀏覽器、API body、命令列參數或環境變數取得密碼。操作員在本機互動終端隱藏輸入 runner/verifier 的密碼；檔案以 0600 存於 Git 忽略的 `.secrets/p4/`，目錄必須是當前操作者擁有且為 0700，不接受 symlink、重複寫入或權限放寬。runner/verifier 分別是固定的 `etl_ai_p0_runner` 與 `etl_ai_p0_verifier`。

暫存範例（只顯示參數名稱，不附密碼）：

```bash
python3 scripts/p4_credentials.py stage --project-id <PROJECT_UUID> --environment-id <ENVIRONMENT_UUID> --connection-id <CONNECTION_UUID> --role runner
python3 scripts/p4_credentials.py stage --project-id <PROJECT_UUID> --environment-id <ENVIRONMENT_UUID> --connection-id <CONNECTION_UUID> --role verifier
```

先用 UI/API 撤銷引用，之後由主機操作員執行 `remove-revoked`（同三個 UUID），兩個實體檔案一併移除；重做不會重複生效。API 撤銷後引用立即不能進入後續執行檢查，檔案移除是第二個獨立且需驗證的步驟。

**本批只提供安全暫存/刪除能力，沒有配置任何真實 Vertica 密碼。** 資料庫狀態維持 `UNPROVISIONED`，沒有執行容器取得這些檔案，也沒有 `ACTIVE` 轉換或連線測試。後續需建立受控 worker 秘密注入、啟動前逐次授權/憑證狀態檢查、最低 SELECT 能力驗證及實體撤銷確認；只有全部通過才可能開放 P4 寫入。備份與復原時不得把 `.secrets/p4` 放入 Git 或成果 ZIP；P6 將納入獨立受控機密復原程序。
