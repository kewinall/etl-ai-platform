# P4-04e1 — 專用 staging namespace

在 P4-04d9 的離線備份與隔離啟動復原驗證通過後，新增永久 `etl_ai_p4_stage` schema，與 P0 及可清理的 `etl_ai_p4_trial` 分離。初始必須沒有任何表。專用 runner 與 verifier 只取得 schema `USAGE`；fencer 沒有此權限，三者均沒有 `CREATE`、`DELETE`、`TRUNCATE` 或廣域 staging 表權限。

`make provision-p4-runtime-schema` 對新的 namespace 檢查固定 owner、空表集合及精確 grant 矩陣，並繼續執行原有 18 個允許／拒絕探測。它只在原 lab 停止且維持 8／16 GiB 基線時暫時以 6 GiB 啟動，完成後恢復原限制及停止狀態。建立前使用已驗證的 Vertica 備份，建立後再製作新的離線備份並驗證可在隔離 volume 啟動。

本批只建立隔離 namespace；尚未建立動態 Run 表、逐表權限或啟動真實 worker。下一批須以 immutable Run ID 建立固定欄位的 staging 表，對該表授予 runner 寫入與 verifier 唯讀，並把實際 grants 納入可稽核檢查。試用派工與 P4 live flags 繼續關閉。
