# P4-04c2：合成 Run 發布契約

`app.p4_publication_contract.synthetic_contract` 將不可變 publication plan、單次 staging attempt 與獨立 staging verification receipt 綁成一份不含憑證的發布資料。它重新計算計畫、目標、manifest 與證據摘要，核對同一 Run／intent／task／epoch，以及每 Run 的 staging 表、欄位順序與列數。只接受現有 `P4_RUN_SYNTHETIC_V1` 的 `synthetic.copied` 兩欄合成資料；batch key 固定為 Run ID，scope key 固定為跨專案的實體目標與業務批次摘要。

這個模組不連 Vertica、不產生 SQL、不消耗新的 grant，也不把 queue 工作標為成功。正式 final／ledger writer 必須先重查當前 lease 與核准、以不可變記錄保留唯一外部發布嘗試，再用同一 Vertica transaction 取得 guard、檢查 scope ledger、寫入 final 與 ledger。COMMIT 回覆不明時維持 UNKNOWN，由另一唯讀連線核對；不得自動重送。目標欄位型別及資料值 oracle 也須在固定 profile 中逐一驗證，不能將此合成 profile 套用到任意業務資料。

驗證入口：`make check`、`make test-p1`，以及隔離的 `make test-p4-api-run-vertica`。本批新增的單元案例涵蓋正常綁定及跨 intent、目標、scope、來源候選、staging、收據、oracle、列數、profile 竄改拒絕。P4 live 派工與 final 寫入仍保持關閉。
