# P4-02m 工作租約綁定的執行時憑證探測

新增主機端 `scripts/p4_task_select_probe.py`。它只接受目前 RUNNING、HOP/P4_EXECUTION、租約與 worker/epoch 仍有效的工作；初步核對在啟動隔離 Vertica lab 前完成。探測開始前及取得 P0 專用 runner 測試憑證後、交給固定唯讀 worker 前，都重新執行 P4 工作／連線／授權 gate。密碼只於主機記憶體與一次性 worker 的 stdin 中使用，不在 argv、環境變數、API、資料庫、Git、畫面或日誌留下副本。成功只回報 `P4_TASK_BOUND_SELECT_PASS` 與 `write_authorized:false`。

固定 runner/verifier Java 探測程式內容以 SHA-256 鎖定，修改後在啟動 lab 前拒絕；交付密碼前再次確認內容。隔離 worker 維持非 root、唯讀檔案系統、512 MiB、internal network 與固定映像。成功、授權拒絕或執行失敗後均停止 lab、移除暫時網路並恢復原 8/16 GiB 限制。

這個入口**只做固定 SELECT**，不建立單次 grant、不派工、不允許任何寫入。公開 API 仍拒絕 P4_EXECUTION，因此目前無 live 工作可呼叫此入口；P4-03 需另行建立經審核的 Run、快照與原子寫入 grant。P4-02 整項仍待登入管理者建立 TRIAL/AIServer 連線、真實 proof/ACTIVE 啟用，以及撤權／撤銷阻擋驗收。
