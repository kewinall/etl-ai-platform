# P3-06 固定 Hop 範本驗收矩陣

原 v1.52 任務清單第 37 列要求有限聚合、確定性去重與雙來源等值 LEFT JOIN；本表保存可重跑的正反案例。這些產物皆為隔離合成 QA probe，`execution_ready=false`，產品 `capability_compiler.render()` 仍關閉。P3-07 才保存候選成果並綁定核准規格；P4-09 才驗收真實寫入。

| 原始條件 | 驗證入口與案例 |
|---|---|
| 非空與全列計數分開 | `make test-hop-aggregate`：`grouped`、`all_null_group` 比較 `COUNT_NON_NULL` 與 `COUNT_ROWS`。 |
| 精度與空集合 | `make test-hop-aggregate`：`overflow` 必拒絕；`empty_ungrouped` 一筆零計數、其他 NULL；`empty_grouped` 零筆。 |
| 確定性去重 | `make test-hop-dedup`：升冪、降冪、多鍵、NULL key GROUP/REJECT、非首筆 ties 必拒絕、空輸入；設計模型與 renderer 均拒絕未指定順序。 |
| LEFT JOIN 同名欄與未匹配 | `make test-hop-join`：左右 `region` 以 prefix 區分；左側 NULL／無匹配及右側空來源的右欄位為 NULL。 |
| 重複鍵展開可追溯 | `make test-hop-join`：一對多逐列核對業務欄位及合成 QA 輸出末端的左右來源序號；唯一性違規兩側分別拒絕。 |

範圍限制：目前聚合／去重接在單來源已核定線性上游的末端；JOIN 為兩個來源直接等值連接，最多四個鍵、每側 32 欄／10000 列。超出此範圍明確拒絕，不落入任意 SQL、腳本或隱性推斷。生成器使用固定 Hop 2.12 映像與 SHA 釘選範本，不含資料庫連線 metadata。
