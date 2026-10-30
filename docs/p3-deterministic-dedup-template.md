# P3-06b 確定性去重範本

本批補上原始 P3-06 的 `DEDUPLICATE` 部分，仍未驗收整項 P3-06。只接受單來源、已驗證的 P3-05 線性上游、明確 keys、排序與 `ties=REJECT`；至少一個排序欄位須在 keys 之外。產物是無資料庫 metadata 的合成 QA probe，`execution_ready=false`。

固定的型別排序鍵保留 STRING Unicode、INT64、DECIMAL、BOOLEAN、DATE、DATETIME 的比較語意、NULL 位置及穩定順序。先依 keys、指定 order、來源序號排序；固定 winner 節點以已正規化的 key 判定每組首筆，遇到同 key 且同 order 的任何列即報 `DEDUP_UNRESOLVED_TIE`，包含非首筆同分。`null_keys=REJECT` 報 `DEDUP_NULL_KEY`；`GROUP` 將 NULL 鍵視為同一組。範本不接受任意 expression、SQL、腳本或外部套件。

`make test-hop-dedup` 在無網路、唯讀、固定 Hop 2.12 映像中跑七案：正常升冪、降冪、多鍵、非首筆同分、NULL key 拒絕、NULL key 分組、空輸入。正常案逐格核對預期列，拒絕案要求明確錯誤。P3-06 後續仍需雙來源等值 LEFT JOIN、cardinality 與同名欄邊界；P3-07 才處理候選成果與核准規格版本綁定。
