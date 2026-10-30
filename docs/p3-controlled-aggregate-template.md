# P3-06a 固定聚合範本

原始 P3-06 任務要求有限聚合、可決定去重及雙來源等值 LEFT JOIN 範本。本批先完成單來源線性資料流末端的 `AGGREGATE`，尚未驗收整項 P3-06。產物僅是受控合成 QA probe，沒有資料庫連線或產品派工入口。

`backend/app/hop_aggregate_template.py` 使用 P0 已驗證的 Hop 2.12 `MemoryGroupBy` 範本，SHA-256 `88a7a4859a77a555ad1251d4146023b67bcb56a6f477597a2ba75a0ee8e4a7b5`。只接受經 P3-05 線性 renderer 驗證的單一來源、固定聚合規則與原檔 bytes；輸出仍含來源、設計、plan、HPL 與映像 digest，`execution_ready=false`。全列計數對應 `COUNT_ANY`，非空計數對應 `COUNT_ALL`；SUM、MIN、MAX 依契約執行。無分組且輸入為空時以固定節點輸出一筆計數 0、其他量值 NULL；分組空輸入仍為零筆。小數的 scale 與 precision 由固定驗證節點檢查，不符即拒絕。

`make test-hop-aggregate` 在無網路、唯讀、無資料庫 metadata 的固定 Hop 映像中執行分組、無分組空集合及小數溢位三案。`grouped` 與 `empty_ungrouped` 的結果逐格對照 P2 oracle，`overflow` 必須失敗且標明 `AGG_DECIMAL_OVERFLOW`。後續 P3-06 批次須補足更多聚合型別／邊界、確定性去重與兩來源 JOIN。P3-07 才處理候選成果完整驗證及規格修訂綁定，P4-09 才驗收真實寫入。
