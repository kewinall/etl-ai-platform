# P3-05i：六型別 SORT 隔離探測

本批將已驗證的 typed CSV 來源與 SELECT 串接固定 Hop 2.12 `SortRows` 範本。產生前重新核對 compiler plan、來源契約、SELECT／SORT 規則、欄位與目標 digest；只接受單一來源、SELECT、SORT，最多 16 個不同排序欄位，拒絕保留名稱碰撞。產品 `capability_compiler.render()` 仍保持拒絕。

排序鍵遵循 P2 `compare_rows`：STRING 依 Unicode code point；signed INT64 對 long 翻轉符號位後用固定 16 碼十六進位；DECIMAL 使用 BigDecimal 的精確 unscaled 整數，平移後補滿固定 39 位，沒有 float；BOOLEAN 為 0／1；DATE 為 YYYYMMDD；DATETIME 依 instant epoch seconds 與 nanoseconds 排序，能分辨 DST 重複的本地時間。每一欄使用獨立 NULL rank，位置不受 ASC／DESC 影響；最後加入輸入序號，確保同鍵列維持 FIFO。排序鍵在輸出前移除；QA 序列化再次驗證原始型別，輸出只在 tmpfs。

`make test-hop-typed-sort` 先用 P2 parser／design oracle 對八列固定合成資料驗證排序，再於無網路、無資料庫 metadata／Docker socket 的隔離 Hop 容器實跑九組 ASC／DESC、NULL FIRST／LAST、多欄、Unicode 及同鍵案例，逐列比對完整結果。資料包含 DECIMAL(38,2)、signed INT64 上下界、BOOLEAN、閏日、空字串、NULL、Unicode，以及紐約 DST 重複本地時間的 `-04:00`／`-05:00` offset。固定 Hop image ID `sha256:4c61983c5ff19d52615c2c41b6d28454777687ff2d527a2d12b2ed0125e677c4`。單元測試另檢查範本接線、排序鍵、保留名稱、計畫竄改及額外節點拒絕。

本批尚未涵蓋完整能力組合、可交付候選產物及真實寫入；P3-05 整體仍未驗收。
