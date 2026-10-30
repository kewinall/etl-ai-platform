# P3-05e：固定精確數值 CAST 探測

本批以固定 Hop 2.12 `UserDefinedJavaClass` 範本，從單一 STRING CSV 來源經 SELECT 產生 **真實 Hop BigNumber／Integer 值**。數值來源先依 P3-05b 已驗證規則解碼一次；本批只接受 STRING → DECIMAL／INT64，且不允許 INT64 指定捨入。完整 compiler plan、來源、SELECT、CAST 規則、欄位及目標 digest 在產生前重新核對；欄名以 Base64 常數寫入固定 Java 程式，沒有任意 Java／SQL／路徑輸入。`capability_compiler.render()` 仍拒絕產品候選產物。

DECIMAL 採 `java.math.BigDecimal`，只接受十進位文字（不接受科學記號、千分符或空白），最多 128 字元；`precision ≤ 38` 與 `scale` 依目標契約檢查。捨入僅允許 ERROR、HALF_UP、HALF_EVEN；ERROR 需捨入時明確拒絕，絕對值達到 `10^(precision-scale)` 拒絕溢位，負零正規化。INT64 採十進位、最多 19 位數字與 `Long` 範圍檢查；NULL 與目標 nullable 另行核對。失敗記錄只包含代碼、列號與欄位序號，不含來源值。

測試 sink 的 Hop TextFileOutput 會將 `0.00` 顯示為 `0.0`，因此在隔離探測鏈中另加入固定的型別檢查與序列化：確認每個非 NULL 值確為 `BigDecimal`／`Long`，再用 `toPlainString()` 寫入 tmpfs CSV。這是 QA 序列化，並非資料庫或產品輸出。固定 Hop image ID `sha256:4c61983c5ff19d52615c2c41b6d28454777687ff2d527a2d12b2ed0125e677c4`；容器無網路、無資料庫 metadata、無 Docker socket。

`make test-hop-numeric-cast` 先用 P2 型別 oracle 核對所有合成案例，再實跑 Hop：HALF_UP／HALF_EVEN 兩個正向案例逐列比對最大 38 位小數、signed INT64 上下界、NULL、負零和捨入結果；七個反向案例要求 Hop 非零退出及正確列號／代碼（未授權捨入、禁止 NULL、兩種溢位、非法整數、科學記號、空字串）。本批仍未涵蓋 BOOLEAN／DATE／DATETIME、typed source 及完整可交付候選產物，P3-05 尚未驗收。
