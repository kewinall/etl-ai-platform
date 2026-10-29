# P2-01 檔案優先輸入 API

已登入且具來源上傳資格的專案成員，可對 `/api/projects/{project_id}/jobs/{job_id}/intakes` 建立 CSV/XLSX intake。建立時提供顯示檔名、格式、預期 bytes 與 SHA256；XLSX 可指定 sheet 與標題列。上傳是全平台單一槽位，使用 `/intakes/{intake_id}/chunks/{offset}` 以 512 KiB 以下的 `application/octet-stream` 分塊續傳，再呼叫 `finalize`。所有變更需同源 CSRF token 與 `Idempotency-Key`；重送同鍵同內容回原結果，同鍵異內容拒絕。`GET` status 提供已接收位置；cancel 只可在未封存前執行。

封存時核對每個分塊及整體摘要；既有持久 parser 佇列以 `discover` 模式解析。`GET /intakes/{intake_id}/discovery` 回傳進度、結構與型別建議、不可變收據及不自動建立契約的標記。此路徑只提供欄名、列數、型別建議與定位型錯誤，不提供樣本值。具有效專案 `data_reader` 或 `source_owner` 資格者才能使用 `/download` 取得原檔；下載前重新核對摘要。撤權後，狀態、結構與原檔逐次重新驗權限；跨專案 ID 拒絕。

此批只公開 intake 與解析收據 API；尚未把它接到人工來源契約建立、owner 確認與檔案優先畫面。因此 P2-01 和 P2 全階段仍未驗收，試用環境保持 P1。下一批須把人工確認的契約與同一份原檔摘要綁定，避免把另一份上傳誤認為已確認資料。

本機驗證：`make preflight`、`make check`、secret scan 與 diff check 通過；單元 162 項通過、113 項 PostgreSQL 案例在無資料庫環境跳過；PostgreSQL 125 項通過，含原檔與解析收據的非空資料庫／獨立 volume 還原通過；實際瀏覽器核心驗收 `browser-etl-ai-ci-browser-3772507` 通過。提交後仍以相同 commit 的 GitLab CI 為最終批次閘門。
