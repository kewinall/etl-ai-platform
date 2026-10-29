# P2-01 來源資料負責人確認

來源契約可指定專案中有效的 `source_owner` 成員為資料負責人；未指定時沿用來源建立者，但該人仍須具備 `source_owner` 資格才能確認。每個來源欄位可標示 `PUBLIC`、`INTERNAL`、`CONFIDENTIAL`、`RESTRICTED`，舊規格的預設分類為 `INTERNAL`。保存契約仍須 `If-Match`，指定不合格或已撤權的負責人會被拒絕。

解析驗證通過後，畫面列出指定負責人、契約及原檔指紋、預設遮蔽與 AI 樣本分享狀態。負責人核對後，以 `POST /api/projects/{project_id}/uploads/{upload_id}/source-confirmation` 提交目前快照 fingerprint 與明確勾選。後端在同一交易中固定保存來源契約版本與 digest、原檔 digest／大小、解析驗證 receipt digest、業務日期與批次、負責人及樣本政策，並寫入 audit／outbox。確認紀錄不可修改或刪除；同一原檔只有一份確認紀錄。原檔不會自動提供給 AI，確認也不會啟動 ETL。

只有確認後，已驗證原檔才可被明確選用為批次來源。來源契約改版、上傳驗證變動或快照不符時，舊確認不能用於新選用；資料到齊狀態的固定摘要會包含確認 ID 與 fingerprint。API 每次核對專案與 `source_owner` 資格；指定負責人以外的管理員或編輯者不能代為確認，撤權後的同鍵重送也無法繞過授權。

驗證：`make check`、secret scan、`make preflight` 通過；完整單元測試 152 PASS（105 個需 PostgreSQL 的案例在無 DB 模式跳過）；隔離 PostgreSQL 整合測試 117 PASS，包含未確認阻擋、指定負責人與權限、舊 fingerprint、冪等、契約改版、不可變確認紀錄，以及非空資料／原檔獨立還原。瀏覽器 `.state/browser-etl-ai-ci-browser-3243332/result.json` PASS，包含 CSV、XLSX 來源確認、選用、遮蔽／原始預覽及 390px 核心畫面。本批仍須以相同 commit 的 GitLab CI 終態為準。

此批仍沿用「先填契約、再上傳取得型別建議」的流程；使用者先上傳檔案再形成待確認來源契約的入口、完整 P2 驗收與試用部署尚未完成。試用環境維持 P1 固定版本。
