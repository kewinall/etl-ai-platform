# P4-04b3g：主機控制器與 Run 綁定 staging 實測

本批將 `scripts/p4_host_controller.py` 接到既有 `app.p4_worker_bridge`。控制器一次只領取一個 P4 Run；lease token 僅在主機記憶體及 bridge stdin 中傳遞。領取後每 10 秒 heartbeat，先以目前 Run／核准／權限／lease 通過 gate，才消耗一次 grant、保留不可變 staging attempt，並核對 bridge 回傳 tar 的固定範圍與摘要。目的地表準備後再檢查一次 started-task gate，才讓固定 Hop 執行。回傳仍標為 `external_result=UNKNOWN`，不將 staging 完成誤認為 final／ledger 成功。

`DockerBridge` 從 `etl-ai-trial` Compose 解析 API container，確認 project/service label 與 running 狀態；不接受任意 container 目標。bridge 的錯誤輸出不帶回上層，避免租約或機密進入日誌。heartbeat 失敗、gate 變更、bundle 不符或外部執行失敗均停止後續步驟，不重領、不重播，保留 Run 供後續獨立核對。

`make test-p4-api-run-vertica` 以獨立 PostgreSQL／API fixture 建立合成 S1–S4 Run，由主機控制器透過實際 bridge CLI 領取工作、heartbeat、消耗 grant 與取得 tar。隔離 Vertica lab 暫時降至 6 GiB；測試管理程序建立每 Run staging 表，固定 Hop 以 P0 runner 寫入，獨立唯讀 verifier 核對列數與 `001`／`10.25`，並確認 P0 final／ledger 未變。測試會停止 lab、恢復 8/16 GiB 設定、移除暫時網路及表；live queue 保持 paused，P4 live 開關保持關閉。

**驗收邊界：** 這是正式控制器核心加隔離端到端驗證；目前沒有啟用 live host controller，也沒有將 verifier 結果寫回平台。P4-04c 仍需獨立驗證結果持久化、UNKNOWN 核對、受控 final／ledger 同交易發布與 P0 T01–T10 正反案例重跑。上述項目通過前，不得將 P4 判為完成或啟用自動派工。
