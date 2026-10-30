# P3-05h：六型別 FILTER 隔離探測

本批在已驗證的 typed CSV 來源與 SELECT 後，使用固定 Hop 2.12 `UserDefinedJavaClass` 範本逐列執行 FILTER。只接受單一來源、SELECT、FILTER；產生前重新核對 compiler plan、來源契約、SELECT／FILTER 規則、欄位與目標 digest。最多接受 16 個 AND predicates。產品 `capability_compiler.render()` 仍保持拒絕。

STRING 依 Unicode code point 順序比較，INT64 使用 Java Long，DECIMAL 使用 BigDecimal `compareTo()`，BOOLEAN 使用 Boolean，DATE 以 LocalDate 比較，DATETIME 以 OffsetDateTime 的 instant 比較。NULL 僅由 IS_NULL／IS_NOT_NULL 匹配；其他比較遇 NULL 為 false。literal 先按 P2 共同契約驗證及正規化，再以 Base64 常數進入固定 Java 程式，不接受任意 Java／SQL。來源解碼只在邊界執行一次，FILTER 不重解 marker。

`make test-hop-typed-filter` 先以 P2 parser／design oracle 核對四列固定合成資料，再於無網路、無資料庫 metadata／Docker socket的隔離 Hop 容器實跑十三個案例：DECIMAL 大小與 38 位精確相等、signed INT64 下界相等、BOOLEAN true／false、DATE、DATETIME instant 與微秒邊界、NULL／非 NULL、AND 與 Unicode。逐列比對完整輸出，包含 DECIMAL(38,2)、NULL、空字串及字面 `\\N`。固定 Hop image ID `sha256:4c61983c5ff19d52615c2c41b6d28454777687ff2d527a2d12b2ed0125e677c4`；QA 輸出只在 tmpfs。單元測試另檢查非法 literal、計畫竄改、過量 predicates、額外節點與不可注入的常數編碼。

本批尚未涵蓋 typed SORT、完整能力組合、候選產物及真實寫入；P3-05 整體仍未驗收。
