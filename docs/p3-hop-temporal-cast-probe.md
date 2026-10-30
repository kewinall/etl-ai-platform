# P3-05g：BOOLEAN、DATE、DATETIME CAST 隔離探測

本批從已驗證的 P3-05f typed CSV 來源與 SELECT 鏈延伸，使用固定 Hop 2.12 `UserDefinedJavaClass` 範本實跑受限的 CAST。接受七種組合：STRING→BOOLEAN、STRING→DATE、STRING→DATETIME、DATE→DATETIME、DATETIME→DATE、DATETIME→DATETIME 時區轉換、BOOLEAN→STRING。產生前重新核對 compiler plan、來源與 SELECT、CAST 規則、欄位與目標 digest；非此組合或其他節點均拒絕。時區與欄名只以 Base64 常數進入固定 Java 程式，沒有任意 Java、SQL 或動態輸出路徑。產品 `capability_compiler.render()` 仍保持拒絕。

BOOLEAN 使用 Hop Boolean／Java Boolean；DATE 與 DATETIME 延續 P3-05f 的已驗證 canonical ISO String 表示，保留 offset，不聲稱 Hop Date 物件。STRING→DATETIME 依目標時區檢查顯式 offset，拒絕 DST 歧義及跳時；DATE→DATETIME 使用目標時區午夜；DATETIME→DATE 按來源時區求日期；DATETIME→DATETIME 以同一 instant 轉至目標時區。NULL 與目標 nullable 逐欄檢查，失敗訊息只有代碼、列號與欄位序號，不含來源值。

`make test-hop-temporal-cast` 先以 P2 parser／design oracle 核對合成資料，再於無網路、無資料庫 metadata／Docker socket 的隔離 Hop 容器實跑。正例三列逐欄比對七種轉換，包含閏日、跨日時區轉換及 NULL；六個反例要求 Hop 非零退出與正確代碼／列號：非法布林、無效日期、DST 跳時、DST 歧義、offset 不符、目標必填卻為 NULL。固定 Hop image ID `sha256:4c61983c5ff19d52615c2c41b6d28454777687ff2d527a2d12b2ed0125e677c4`。QA 輸出只寫 tmpfs CSV，並在序列化前檢查 Boolean／String 物件型別。

本批不涵蓋其他 CAST 組合、完整 typed FILTER／SORT、候選產物與 Vertica 寫入；P3-05 整體仍未驗收。
