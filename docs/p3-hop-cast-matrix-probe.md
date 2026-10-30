# P3-05j：完整六型別 CAST 矩陣隔離探測

本批以固定 Hop 2.12 typed CSV 來源、SELECT、CAST、型別檢查與 tmpfs CSV 範本，驗證 P2 `cast_value` 中六種來源型別的 20 種有意義轉換：STRING→六型別；INT64／DECIMAL→STRING、INT64、DECIMAL；BOOLEAN→STRING、BOOLEAN；DATE／DATETIME→STRING、DATE、DATETIME。其餘型別組合明確拒絕。只接受單一來源、SELECT、CAST，最多 32 個轉換；產生前重新核對 compiler plan、來源、SELECT、CAST、欄位及目標 digest。產品 `capability_compiler.render()` 仍拒絕正式候選產物。

INT64 使用 Java Long；DECIMAL 使用 BigDecimal，保留 precision／scale、ERROR／HALF_UP／HALF_EVEN 捨入與精確溢位判斷，DECIMAL→INT64 拒絕小數部分或超過 signed int64。STRING 轉換另依目標 code point 與 UTF-8 bytes 長度檢查；BOOLEAN 僅接受小寫 true／false。DATE／DATETIME 依 P2 日曆、時區、DST 歧義與顯式 offset 規則驗證，仍以 canonical ISO String 保存 offset，沒有聲稱 Hop Date 物件。所有 NULL 依目標 nullable 檢查；來源標記只在邊界解碼一次。固定 Java 程式不接受任意 Java／SQL，時區以 Base64 常數寫入；失敗訊息僅含代碼、列號與欄位序號。

`make test-hop-cast-matrix` 先以 P2 parser／design oracle 驗證固定合成資料，再於無網路、無資料庫 metadata／Docker socket 的隔離 Hop 容器實跑 12 案例。兩個正例逐欄比對 20 種轉換、DECIMAL(38,2)、signed INT64 上下界、HALF_UP／HALF_EVEN、跨日時區與 NULL；十個反例要求 Hop 非零退出及指定代碼／列號，包括 DECIMAL→INT64 捨入／溢位、目標小數溢位、STRING code point／UTF-8 bytes 超限、非法布林／日期、DST 歧義、未允許捨入及必填 NULL。固定 Hop image ID `sha256:4c61983c5ff19d52615c2c41b6d28454777687ff2d527a2d12b2ed0125e677c4`。QA 序列化檢查實際 Java 型別，BigDecimal 以 `toPlainString()` 比對。

本批驗證單一 CAST 節點的完整型別矩陣；尚需完整能力組合、不可變候選產物與其驗收，P3-05 整體仍未完成。
