# P4-02b 連線引用撤銷控制

本批提供專案管理者對 TRIAL 環境連線引用的撤銷命令：`POST /api/projects/{project_id}/environments/{environment_id}/connections/{connection_id}/revoke`。命令要求 `Idempotency-Key` 與 `If-Match`，每次重新查驗專案身分、環境歸屬與連線版本。成功後狀態永久變成 `REVOKED`，`verified_at` 清空、版本遞增，並在同一交易記錄 audit／outbox。同鍵重送返回原結果；同鍵異內容及舊版本拒絕。平台管理員沒有自動業務權限。

此命令目前只撤銷資料庫中的引用。P4 憑證服務尚未配置任何 Vertica 密碼，亦未開放任何寫入。後續必須讓憑證服務同步撤銷實體憑證，並在每次執行前重查狀態、授權、憑證及最低能力測試；在這些驗收完成前，任何連線都不能開始寫入。

P4-02 尚待完成：受控憑證配置與實體撤銷、資源門檻下的 Vertica 最低能力連線測試、UI-09 畫面及撤權後的執行阻擋。`vertica-lab` 維持停止。
