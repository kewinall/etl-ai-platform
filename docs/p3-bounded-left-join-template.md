# P3-06c 受控雙來源 LEFT JOIN 範本

此批完成 P3-06 的雙來源等值 `LEFT_JOIN` 受控範本。固定 Hop 2.12 映像內官方 `merge-join-basic.hpl` SHA-256 `64b96d64464dd20c758a450e374bf0033a71a4bc2925dfb543f2d562b7881fb5`；只抽取 `LEFT OUTER` `MergeJoin` 元件。兩個來源原檔先各自依契約解析並固定 digest，僅接受來源直接連接、每側最多 32 欄／10000 列、最多四個等值鍵，禁止未核定的額外節點。生成 HPL 無資料庫 metadata，`execution_ready=false`。

每側欄位先依核定 prefix 改名；受控鍵將非 NULL 的型別值轉成帶長度前綴的分段字串並排序。左／右的 NULL 鍵使用不同的內部前綴，故不會互相匹配。`ONE_TO_ONE` 檢查兩側非 NULL 鍵唯一，`MANY_TO_ONE` 檢查右側，`ONE_TO_MANY` 檢查左側；違反時 Hop 報 `JOIN_LEFT_NOT_UNIQUE` 或 `JOIN_RIGHT_NOT_UNIQUE`。右側重複鍵在 `ONE_TO_MANY` 中展開，來源 digest、列數、規則 digest 及內部來源序號欄可供 QA 追溯。合成 QA 輸出在五個業務欄位後另附左右來源序號，可逐列核對一對多展開與未匹配關係；核定的業務目標仍只有五欄，內部序號不得進入 P4 目標表。

`make test-hop-join` 於無網路、唯讀、固定 digest Hop 容器跑七案：多對一、一對多、一對一、左右重複鍵拒絕、左右空來源。正例逐格核對同名欄、未匹配、NULL key 與展開結果。P3-07 才驗證候選成果完整性、保存與核准規格綁定；真實執行待 P4-09。
