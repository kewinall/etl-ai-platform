# P2-01 檔案優先輸入：受控結構分析與收據

既有 parser 佇列現在同時接收已綁定來源契約的上傳，以及尚未有契約的 `source_intakes`。兩者共用 `parser_attempts` 的全平台單一槽位、專案間輪替、專案內建立時間順序、10 秒 heartbeat、60 秒失聯判定及 lease token／epoch。失聯保留槽位，過期 worker 的回報被拒絕；本機操作員確認 parser 容器停止、暫停派工後，才可將指定嘗試標為 `ABANDONED`。不自動重播解析或 ETL。

Intake 在隔離子程序中執行 `discover` 模式；成功時原檔 digest／大小、格式、列數、欄名與型別建議被固定於不可變的 `intake_validations` 收據，且明示建議尚未成為契約。解析失敗保留原因碼，基礎設施失敗則維持 UNKNOWN 待核對。派工前與回報前都檢查原提供者的有效專案角色。結構收據不含樣本儲存格值，也沒有 AI 樣本分享或自動建立契約。

驗證涵蓋成功解析、錯誤摘要、撤權、同槽與舊 lease、失聯核對、不可變收據，以及含實際 intake 原檔與收據的非空資料庫／volume 獨立還原。這一批仍未公開 intake API、連接人工契約確認或使用者畫面；P2-01 及 P2 整體驗收未完成，試用平台維持 P1。

本批本機驗證：`make check` 通過、PostgreSQL 整合 124 項通過、非空資料庫與獨立 volume 還原通過、實際瀏覽器核心驗收通過，且 secret scan 與 `git diff --check` 通過。提交後仍須以同一 commit 的 GitLab CI 成功為準。
