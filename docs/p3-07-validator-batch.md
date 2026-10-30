# P3-07a 固定 HPL 產物檢查

此批在 P3-05 線性 APPEND draft 產出時加入第二道檢查。仍只接受內部固定 renderer 的輸出，產物維持 `execution_ready=false`、連線與批次皆 `UNBOUND`；沒有對外候選產物 API，也不啟動寫入。P3-07 後續批次需補齊聚合／去重／JOIN 的 APPEND draft、不可變儲存、目前核准設計與來源版本綁定、修改後失效。

檢查內容：XML 格式與實體宣告、節點唯一性及類型 allowlist、hop 引用與完整無循環資料流、單一未綁定 APPEND 輸出及精確欄位對應、額外連線、敏感設定與檔案路徑、HPL SHA-256、plan/design/target digest 與 manifest digest。不符合時回傳定位錯誤，從未標記完成或可執行。

驗證：`make check`、`make test-p1`、`make test-hop-append-draft`。反例涵蓋缺引用、禁用元件、敏感值、機器絕對路徑、舊 plan 與錯誤 hash。`make test-hop-append-draft` 僅載入 HPL 且不執行；真實資料庫連接與寫入在 P4 驗收。
