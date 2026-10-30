# P3-07 固定產物驗收矩陣

原 v1.52 任務清單第 38 列要求檢查 XML、節點、連線引用、禁用元件、敏感值與路徑，保存產物雜湊及規格依據；失敗不能完成或開放執行，舊產物在規格變更後失去執行資格。

| 條件 | 驗證入口與結果 |
|---|---|
| XML、節點、hop 與 JOIN 內部引用 | `backend/tests/test_p3_candidate_validator.py`、`backend/tests/test_p3_fixed_drafts.py`：格式錯誤、缺引用、禁用節點、JOIN 兩側來源錯誤均拒絕並指出位置。 |
| 敏感值、路徑、連線與唯一 APPEND sink | 同上：密碼、SQL、機器路徑、額外連線拒絕；目標欄位與未綁定占位符逐項核對。 |
| 原生 Hop 載入但不執行 | `make test-hop-append-draft` 與 `make test-hop-fixed-drafts`：線性、聚合、去重、JOIN 六個案例，Hop 2.12 載入成功；無網路、無 DB metadata，未綁定 TableOutput 在執行前停止。 |
| 目前核准規格與 bytes 一致 | `backend/tests/test_p3_candidates.py`：建立需有效 S3 核准、目前 head design、來源選用與原檔 SHA；HPL bytes、manifest、plan、design、dataset、approval 指紋保存於不可變列；同鍵重送不重複。 |
| 缺證或生成失敗不能顯示完成 | 未核准建立回 409，失敗不寫候選列；所有候選 `execution_ready=false`，沒有 P3 派工或資料庫連線。 |
| 變更後舊產物失效 | 整合案例驗證設計改版、S3 approval invalidation、來源改選後 `basis_current=false`；歷史下載標示非當前且不可執行。 |
| 專案／環境授權與備份 | 跨專案、跨作業、撤權、下載均驗權；`parser_recovery_fixture.py` 建立非空 HPL，`make test-p1` 對資料庫與成果 bytes 執行獨立還原摘要核對。 |

P3-07 只保存不可執行候選產物。P4 真正執行須新增一次 grant、staging 與 verifier，並在命令時重新檢查上述當前依據。
