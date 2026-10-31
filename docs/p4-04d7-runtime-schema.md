# P4-04d7 — 固定 runtime schema 與最小權限

本批讓三個 P4 專用 Vertica 使用者取得固定、可檢查的業務物件權限。永久物件位於 `etl_ai_p4_runtime` 與 `etl_ai_p4_synthetic`；它們不與隔離 P0／P4 測試使用的 `etl_ai_p4_trial` 或 P0 驗收 schema 共用，測試的建立／清理不會碰觸永久表。

## 固定物件

- `etl_ai_p4_runtime.write_guard`：固定 `etl_ai_p4_synthetic.copied` scope 的全域序列化列。
- `etl_ai_p4_runtime.batch_ledger`：batch key 及 scope key 的唯一提交紀錄。
- `etl_ai_p4_runtime.fenced_runs`：失聯後精確 Run／task／scope 的永久 fence。
- `etl_ai_p4_synthetic.copied`：P4 合成資料的固定最終表，具有 batch key／row sequence 主鍵。

`make provision-p4-runtime-schema` 只在部署 checkout 執行；檢查 lab 已停止、原 8／16 GiB 限額、主機可用資源、專用身分與憑證。它暫時以 6 GiB 啟動 lab，建立缺少的固定物件，核對表集合、欄位、guard 列、顯式 grant 矩陣及實際允許／拒絕操作；測試使用 rollback，不留下測試列。完成或失敗都停止 lab 並恢復原限額。意外物件或資料會拒絕自動處理，保留現場。

## 權限

| 身分 | 允許 | 拒絕 |
|---|---|---|
| runner | guard SELECT／UPDATE、ledger SELECT／INSERT、fence SELECT、合成最終表 SELECT／INSERT | 寫入 fence、更新 ledger、讀取 P0 |
| verifier | ledger／fence／合成最終表 SELECT | 寫入與更新、讀取 P0 |
| fencer | guard SELECT／UPDATE、fence SELECT／INSERT | 讀取 ledger／最終表、讀取 P0 |

grant 檢查也拒絕不在矩陣內的顯式權限或委派權限。動態 staging 表仍須依 exact Run 另外建立並逐表授權；本批沒有給任何身分 schema CREATE、DELETE、TRUNCATE 或業務資料管理權。

## 邊界

本批尚未把受控 writer、verifier、fencer 與新的 schema／身分接線，沒有啟用 live P4。完整 committed／absent／conflict、平台 P0 T01–T10 與復原仍需後續驗收。queue 保持暫停，不自動重播。
