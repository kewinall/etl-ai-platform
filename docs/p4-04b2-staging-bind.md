# P4-04b2：單次 Run 的 staging 綁定與 Hop 隔離實測

本批將 P3 的未綁定 APPEND 候選成果重新產生，逐位元核對儲存的 HPL 與 manifest、來源 bytes、固定範本和設計計畫；任一項改變即拒絕。對 XLSX，另檢查工作表有明確且與實際來源列數一致的 `dimension`，避免 Hop SAX_POI 成功退出卻讀零列。

綁定器只把唯一 TableOutput 的 connection/schema/table 指向固定 `p4_staging`、`etl_ai_p4_trial` 與由 Run UUID 產生的 `stg_<uuid>`。表欄位改用固定 `c0001` 起的序號，manifest 保留原欄名、位置與 staging 欄位對應，避免保留字或不同目標的欄名直接成為 staging SQL。候選的其他 Hop transform、欄位輸入、APPEND/拒絕錯誤政策不改動。結果明示 `staging_only=true`、`final_write_authorized=false`。

`make test-hop-staging` 使用固定 Hop 2.12 image digest、非 root、唯讀根目錄、無網路、無憑證、1 GiB/1 CPU/128 processes 限制，將 CSV、XLSX 真實寫入獨立 H2 staging。測試核對來源與輸出列數、staging 列數、精確小數、NULL、空字串與 Unicode；最後一列錯型案例須以 `CAST_INTEGER_OVERFLOW` 失敗且 staging 為零。每次啟動前核對至少 3 GiB 主機記憶體餘裕與 20 GiB 磁碟。

此批的實測資料庫是隔離 H2，**尚未證明 Vertica staging、外部 COMMIT、final/ledger 原子發布或平台 Run worker 綁定**。live P4 開關維持 OFF，queue paused。P4-04b3 必須在受控 Vertica lab 建立最低權限的每 Run staging，將此綁定器接到已消耗授權的實際 worker，對 staging 做獨立列數與值核對，再由 P4-04c 完成 final+ledger COMMIT、獨立 verifier、UNKNOWN 與 P0 T01–T10 重跑。
