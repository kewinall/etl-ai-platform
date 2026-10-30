# P3-07b 聚合、去重與 JOIN 固定 APPEND 草稿

`fixed_append_draft(plan, sources)` 僅接受 P3-05 單來源線性資料流、P3-06 已驗證的單來源末端聚合／去重，或兩個來源直接等值 LEFT JOIN。每個來源需提供與編譯計畫節點相符的原檔 bytes；固定範本會重新解析來源並核對規則、欄位及目標。超出範圍明確拒絕。

聚合、去重、JOIN 的合成 QA CSV sink 換成單一未綁定 `TableOutput`。JOIN 的兩個合成追溯序號保留在 QA probe 與來源 manifest，進入業務目標前以固定 `SelectValues` 排除。草稿保存 HPL SHA-256、plan/design/target digest、來源摘要、範本摘要、欄位脈絡及 `execution_ready=false`，並通過 P3-07a XML 檢查器。沒有資料庫連線、批次識別或外部執行入口。

驗證入口：`make test-hop-fixed-drafts`。它以固定 digest 的 Hop 2.12 映像，在無網路、唯讀根檔案系統、tmpfs 的容器載入三種草稿，確認未綁定輸出阻止執行。這只證明原生載入與封閉狀態；業務輸出及實際寫入須在 P4 驗收。P3-07 後續仍需不可變保存、S3 核准／來源版本綁定與失效檢查。
