# P3-05c：固定文字 FILTER 探測

本批在已驗證的 CSV／XLSX 來源解碼與 SELECT 後，使用固定 Hop 2.12 `UserDefinedJavaClass` 範本加入文字 FILTER。只接受單一來源、單一 SELECT、單一 FILTER，欄位須為 STRING。P3-05 尚未完成；CAST、SORT、其他型別與可交付候選產物仍待驗證。`capability_compiler.render()` 仍拒絕產生可派工產物。

產生前核對完整 plan digest、來源與 SELECT 範本及規則、FILTER 範本及規則、欄位與目標 digest。欄名和比較值以 Base64 常數帶入固定 Java 程式，使用者不能供應 Java 表達式。運算僅有 AND 組合的 EQ／NE／LT／LE／GT／GE／IS_NULL／IS_NOT_NULL。NULL 除 `IS_NULL`／`IS_NOT_NULL` 外不符合比較；文字大小採 Unicode scalar code point，不採 Java UTF-16 排序。

`make test-hop-filter` 先從已核定設計與合成 CSV 產生八個 HPL，再在固定 image ID `sha256:4c61983c5ff19d52615c2c41b6d28454777687ff2d527a2d12b2ed0125e677c4` 的 Hop 2.12 容器執行。每個案例核對來源九列與預期輸出 ID，涵蓋 NULL、非 NULL、空字串、比較邊界、AND、Unicode 與 NE。容器無網路、無資料庫 metadata、無 Docker socket，輸出只在 `/results` tmpfs。此處的 CSV sink 僅供 QA，不是交付或資料庫寫入。
