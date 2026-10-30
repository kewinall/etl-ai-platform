# P3-05b：固定文字解碼與 SELECT 探測

本批在 P3-05a 的 Hop 2.12 CSV/XLSX 來源元件後加入固定 UserDefinedJavaClass 解碼、SelectValues 選欄與**僅供隔離測試**的 TextFileOutput。仍未產生可交付或可派工的 ETL；`capability_compiler.render()` 保持拒絕。P3-05 尚需 CAST、FILTER、SORT、其餘型別與拒絕證據，完成驗證前不進 P3-06。

採用固定 Hop 2.12 image ID `sha256:4c61983c5ff19d52615c2c41b6d28454777687ff2d527a2d12b2ed0125e677c4` 的官方 sample，模板每次抽取前核對 SHA：UDJC `23db0d8348d3e925c3147480925ae0be00621048ae5e935cbcb9c275f405f639`、SelectValues `ff4bd62dc9691f7a5c491520676255aba3e181f0ec4347bf15420fa9b44f7c21`、TextFileOutput `2b62f14e683a79652e32e45935f262abc1d4aff01993a38b171adf37df6e0b18`。原範本保留 Apache License 標頭，來源與映像固定於本次版本。

HPL 從 P3-04 plan 生成，先重新核對 plan、來源契約、規則、欄位、模板與目標 digest。只接受單一來源、單一 SELECT、文字欄位及不重複的選取來源欄；其他能力明確拒絕。欄名以 Base64 常數帶入固定 Java 程式，沒有拼接未受控 Java、SQL 或檔案路徑。解碼只在來源邊界一次：空欄與 `\N` 為 NULL、`\E` 為空字串、起始反斜線加倍代表字面值，未知單反斜線標記拒絕。非 NULL、code point 長度及 UTF-8 bytes 限制在解碼後檢查。

`make test-hop-select` 先以 P2 parser 核對合成來源的欄名順序、資料列數與邏輯值，再於無網路、無資料庫 metadata、無 Docker socket 的 Hop 容器實跑。CSV／XLSX 客戶案例各五筆，選欄後逐列比對；另以九筆 CSV 比對 NULL、空字串、空白、字面 `NULL`、字面 `\N`、引號換行與 Unicode。非法 `\Q` 應使 Hop 失敗。測試輸出只寫容器的 `/results` tmpfs；`__P3_NULL__` 是測試 sink 的 NULL 顯示標記，並非來源或平台資料契約。Hop 設定仍使用 P0 實測的 `variables` 陣列。

P3-05a 原列數探測的測試契約少了 fixture 的 `row_id`；本批已改為與原檔一致的四欄契約，重跑 `make test-hop-source` 與本批實際輸出比對。來源列數 PASS 從未被視為欄位內容驗收。
