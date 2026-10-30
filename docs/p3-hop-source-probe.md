# P3-05a：Hop 2.12 固定來源元件探測

這是 P3-05 的第一批，僅產生 CSVInput／ExcelInput 的**來源探測 HPL**。它沒有轉換、寫入目標、核准或正式派工入口；`P3-05` 整階段尚未完成。`capability_compiler.render()` 仍會拒絕可執行候選產物。

來源範本來自 P0 已使用的 Apache Hop 2.12 官方 sample，放於 `backend/app/hop_templates/`。每次抽取來源 transform 前核對固定 SHA256：

| 範本 | SHA256 |
|---|---|
| `csvinput-basic.hpl` | `a01a2bb0f8cdc89216dabfa4797866b0a06ef503f8eec66a96ab0939229b66b8` |
| `read_transactions.hpl` | `53de473acb1c9640be8f86abc3d8c62626d5b6e35b6b7cd5f7456c2ed81042c8` |

`source_probe_hpl()` 只接受 P3-04 digest 完整的 plan、相符的來源契約與模板版本。生成 HPL 以 `${SOURCE_FILE}` 由隔離測試綁定原檔；所有欄位先按 String 讀入，保留列定位。CSV 明定 UTF-8、header、逗號與雙引號；XLSX 使用已在 P0 實測的 SAX_POI，現階段限明示工作表、首列標題、未限定尾列。契約超出範圍時拒絕，不能默默截斷。

以 `make test-hop-source` 重現。腳本先核對本機 `ais-etl-worker:dev` image ID `sha256:4c61983c5ff19d52615c2c41b6d28454777687ff2d527a2d12b2ed0125e677c4`，然後在不連網、唯讀、無 Docker socket、無資料庫 metadata 的 Hop 容器內讀取 P0 合成 CSV/XLSX。fixture SHA 分別是 `47e92cd7ef5f51774e1eb11006e654dcf98505495495334c8b1f59252d6659af` 與 `15ea35286f4664063b6fb0df655c7b96578285e9d9b03e3cd074f93ff48b1641`。驗收依 Hop source transform 的實際輸出列數，兩格式都必須是 5 筆，不能只看 CLI exit code。

Hop config 依 P0 證據使用 `variables` 陣列明示 `HOP_EMPTY_STRING_DIFFERS_FROM_NULL=Y` 等旗標。這批探測尚未做 NULL／空字串解碼與完整來源列語意比對；P3-05 後續轉換元件必須沿用 P2 解析契約再驗證。不能把來源探測 PASS 轉記成平台 ETL PASS。`vertica-lab` 在此批保持停止。
