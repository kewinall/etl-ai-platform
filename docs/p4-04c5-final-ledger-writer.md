# P4-04c5：固定合成目標的 final／ledger 交易

本批只接受 `P4_RUN_SYNTHETIC_V1` 的不可變 publication attempt 契約：Run／task／epoch／intent、staging 表、目標 `synthetic.copied`、batch key、實體 scope key、獨立 staging 證據及契約摘要均需一致。受控 host 在寫入前再次檢查 started-task gate，且只在明確注入 publisher 的隔離測試路徑執行。live P4 flag 與派工維持關閉。

固定的 `P4FinalWriter.java` 使用 P0 專用 runner 測試角色和參數化值，單一 Vertica transaction 更新 `etl_ai_p4_trial.write_guard`、查 `batch_ledger` 的 batch／scope、核對 staging 唯一一列 `001`／精確小數 `10.25`，再寫入 `synthetic.copied` 與 `batch_ledger`，最後 COMMIT。目標及表名為固定程式常數，唯一動態 staging 表名限 `stg_` 加 32 個十六進位字元。管理員只在隔離測試建立、授權並移除專用目標與 guard／ledger；runner 無 DDL、DELETE 或 ledger UPDATE 權限。

`P4FinalVerifier.java` 以另一個唯讀角色與連線，獨立查 exact batch、scope、final 一列與 ledger 一列及值 oracle。writer 的 COMMIT 回覆不能單獨當作成功證據；host 結果與 PostgreSQL 中的 publication attempt 仍維持 `UNKNOWN`，也不釋放 HOP slot。寫入失敗、核對失敗或 ACK 不明時不重送。

隔離實測：API 建立 Run、Hop staging、獨立 staging verifier、host reservation、final／ledger 同交易與獨立 final verifier PASS。T05 在 ledger 前故障後回滾，兩表均零列；T06 同批再試被 ledger 阻擋，列數不增加；T07 兩個 JDBC writer 同時爭用同一 scope，僅一個提交。P0 final／ledger 仍不變，lab 停止並恢復 8／16 GiB。

**P4 尚未完成**：仍需把 final 核對證據持久化至 PostgreSQL，驗證 T08 真實 COMMIT ACK 遺失與 T09 失聯／舊 worker fencing，完成 UNKNOWN 人工核對與佇列結案；之後才能開放 live P4。此合成 profile 不能套用到任意業務目標。
