# P3-05f：六型別來源與 SELECT 隔離探測

本批使用固定的 Hop 2.12 `CSVInput`／`ExcelInput`、`UserDefinedJavaClass`、`SelectValues`、`TextFileOutput` 範本，驗證單一合成來源經解碼與 SELECT 後的欄位型別及資料。產生前核對 compiler plan、來源契約、SELECT 規則、欄位與目標 digest；僅接受單一來源與 SELECT。欄名和時區以 Base64 常數傳入固定 Java 程式，不接受任意 Java、SQL 或路徑作為程式碼。`capability_compiler.render()` 仍保持拒絕產品候選產物。

來源支援 STRING、INT64、DECIMAL、BOOLEAN、DATE、DATETIME。NULL／空字串／字面 `\\N` 各按 P2 契約解碼一次。INT64 產生 Hop Integer／Java Long；DECIMAL 產生 Hop BigNumber／Java BigDecimal，拒絕需要捨入與超出 precision 的值；BOOLEAN 產生 Hop Boolean。DATE 與 DATETIME 經嚴格格式、日曆及時區規則驗證，輸出保留時區的 canonical ISO **String**，不是 Hop Date。DATETIME 拒絕不存在或歧義的本地時間，也拒絕與指定時區不符的顯式 offset。這個表示方式避免 JVM 預設時區改寫原始 offset；後續 CAST 與真正目標欄位仍需另行驗收。

`make test-hop-typed-source` 先以 P2 CSV／XLSX parser 及設計 oracle 驗證合成資料，再讓 13 個案例各自在獨立 Hop 容器執行。正向 CSV／XLSX 各 4 列，逐欄比對 INT64 上下界、DECIMAL(38,2)、BOOLEAN、閏日、時區、微秒、NULL、空字串、字面 `\\N` 及 Unicode。11 個反向案例檢查非法布林、日期、夏令時間歧義／跳時／offset 不符、非法 escape、需捨入小數、整數／小數溢位、必要欄位 NULL、字串長度超限；必須由 Hop 非零退出並回報指定代碼與列號。失敗訊息不含來源值。固定 image ID `sha256:4c61983c5ff19d52615c2c41b6d28454777687ff2d527a2d12b2ed0125e677c4`；Hop 容器無網路、無資料庫 metadata／socket，測試輸出只在 tmpfs。QA 序列化檢查真正的 Java 型別，並以 `BigDecimal.toPlainString()` 比對精確值。

本批驗證 typed source 與 SELECT；BOOLEAN／DATE／DATETIME CAST、完整 typed FILTER／SORT、受核准候選產物及實際寫入尚未涵蓋。P3-05 整體仍未驗收。
