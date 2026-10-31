# P4-04e3 — staging 目的地固定於一次寫入意圖

一次授權消耗時，publication plan 的不可變 snapshot 會記錄固定的 staging schema。現有隔離測試預設 `etl_ai_p4_trial`；只有明確設置 `ETL_AI_P4_RUNTIME_STAGE=enabled`，才選擇 `etl_ai_p4_stage`。不接受其他設定值。這項設定目前未在試用服務中啟用。

產生 staging 嘗試前會重算 publication snapshot；若設定在授權消耗後改變，拒絕嘗試且不改寫原 plan。Host gate 只接受 manifest 與 plan 相同、且在固定 allowlist 內的 schema，並把資料庫核對後的 schema 交給 bundle validator。隔離 Hop 再檢查一次傳入的 schema；專用 schema 對應專用 runner 帳號。

本批尚未建立每個 Run 的實體 staging 表或專用權限，也未切換獨立 verifier、final writer、fencer。P4 派工保持暫停，真正寫入要等完整正反測試通過。

驗證：`make check`、`make test-p1`，並要求 GitLab 同 commit 五項 CI 通過。部署後再次確認 queue paused、Run 0、連線 ACTIVE、P4 flags 關閉、Vertica lab 停止。
