# P3-05l P2 線性設計的固定 Hop renderer

`backend/app/hop_linear_renderer.py` 接受由 P2 預覽產生、單一來源的線性計畫。它依實際節點順序組合 CSV／XLSX、SELECT、CAST、FILTER、SORT，允許合法重複操作與 SELECT 同欄複製；拒絕兩個來源、分支、未核定能力、重複節點 ID、規則／欄位／範本／目標 digest 失配。來源原檔先由 P2 CSV／XLSX parser 驗證，解析收據 SHA-256 必須與 bytes 一致；manifest 記錄來源、契約版本、設計／計畫、HPL 與固定 Hop image digest。產物只有合成 QA CSV sink，沒有資料庫 metadata、憑證或目標寫入權。

驗證入口：`make test-hop-linear`。CSV 案例依 `FILTER → SELECT → SORT → CAST → FILTER → SORT` 順序，三列來源篩為兩列後反序，逐欄比對六型別 20 組 CAST 的 P2 oracle。XLSX 案例驗證型別 SELECT、FILTER 與 SORT，四列來源留下三列，逐欄核對日期、時區、精確小數、空字串與字面 `\\N`。另測 SELECT 同欄複製成兩欄，以及 CAST 整數溢位在組合鏈的 Hop 非零退出、來源 digest 不符在 Hop 啟動前拒絕。固定 Hop 2.12 容器無網路、唯讀、輸出 tmpfs，沒有 DB metadata 或 Docker socket。

此批仍是內部受控合成驗證。產品 `capability_compiler.render()`、`renderer_ready`、`execution_ready` 保持關閉。原始 P3-05 任務另要求受控 APPEND 輸出範本，由 P3-05m 補足；候選成果的完整檢查、持久化與設計修訂綁定屬 P3-07。P3-06 依原任務順序處理聚合、去重與 JOIN。
