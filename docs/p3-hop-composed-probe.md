# P3-05k 組合 Hop 合成驗證

此批將已獨立驗證的 `SOURCE_CSV → SELECT → CAST → FILTER → SORT` 串成一條固定 Hop 2.12 HPL。程式只接受單來源、單一路徑及固定順序；欄位、規則、範本、plan digest 均重新核對。來源 bytes 與 HPL bytes 的 SHA-256、設計／契約版本寫入 manifest。來源 hash 不符時，執行腳本在啟動 Hop 前拒絕。

驗證入口：`make test-hop-composed`。合成三列資料經 FILTER 去除 `row_id=0`，SORT 以 `row_id DESC` 排列餘下兩列；CAST 覆蓋已驗證的六型別 20 組，保留 NULL、精確小數與時間值。P2 oracle 先核對預期列序，Hop 在 `--network none`、唯讀容器、tmpfs 結果目錄及無資料庫 metadata 的環境執行。負例使用不同來源 bytes，必須在啟動 Hop 前拒絕。

這是內部合成驗證產物，沒有業務 API、佇列入口或 Vertica 寫入。`capability_compiler.render()`、`renderer_ready`、`execution_ready` 繼續關閉。P3-05 尚須把已驗證元件整合為能處理合規 P2 設計的 renderer，並完成非合成來源綁定、不可變候選成果與版本關係；P3-06 的能力仍未開始。
