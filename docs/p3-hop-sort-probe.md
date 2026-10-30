# P3-05d：固定文字 SORT 探測

本批以固定 Hop 2.12 `UserDefinedJavaClass`、`SortRows`、`SelectValues` 範本實作單一來源 → SELECT → SORT 的合成資料探測。`SortRows` sample SHA256 為 `de82456b94f2bb706b6bb54254fe5a0844a89d24d1450fb0175d14c555c710e6`；每次產生 HPL 前核對範本與完整 compiler plan、規則、欄位及目標 digest。此 HPL 僅在隔離測試執行，產品 renderer 仍拒絕可派工產物。

此批只接受 STRING 欄位。排序鍵以每個 Unicode scalar 的六位十六進位組成，先分離 NULL rank，再依方向排序 key；最後加上固定寬度來源序號，讓相同排序值保留原始列序。排序後由固定 SelectValues 移除隱藏鍵，只輸出契約欄位。使用者欄名以 Base64 常數編入固定 Java 片段，不能提供 Java、SQL 或任意表達式。Hop 的 Java 編譯器不支援 lambda，因此程式以 `codePointAt` 明確迴圈產生 key。

`make test-hop-sort` 使用固定 image ID `sha256:4c61983c5ff19d52615c2c41b6d28454777687ff2d527a2d12b2ed0125e677c4`，在無網路、無資料庫 metadata、無 Docker socket 的容器實跑。合成九列驗證 ASC/NULL LAST、DESC/NULL FIRST、DESC/NULL LAST 的精確輸出，包括 U+E000 與 supplementary Unicode 的順序；五列客戶資料驗證相同地區的穩定列序。測試輸出僅在 tmpfs。

P3-05 尚待 CAST、其他型別、拒絕證據與可交付候選產物；未驗收前不能進 P3-06。
