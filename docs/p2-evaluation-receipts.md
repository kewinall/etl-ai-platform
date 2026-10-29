# P2 受控樣本驗證與固定結果紀錄

本批接續 CI35 全部成功的 bb34d1efce7a9544baf0d793757e34264f7e840b。

## 執行邊界

`POST /api/projects/{project_id}/jobs/{job_id}/evaluations` 只接受測試集 ID、環境 ID、伺服器提供的 fingerprint、If-Match 與 idempotency key。資料、設計、來源契約和預期答案從同專案不可變版本解析，要求當前設計／需求／來源／測試集基準與已人工確認的 oracle。呼叫者必須有 reviewer 與該環境的 review grant。前端／客戶端不可上傳 PASS 證據。

樣本驗證為最長 30 秒的同步唯讀計算；全平台使用非阻塞 PostgreSQL admission lock，一次一件，忙碌時回 EVALUATION_BUSY，不形成等待佇列。維護暫停時拒絕新計算；執行持有 queue_control 共享鎖，pause 會等已進行計算提交或回滾。交易持有作業與授權鎖，因此保存／撤權與驗證具有明確先後順序。這不是 AI／Hop 持久工作佇列，也不會取得目標寫入 grant。

獨立子程序使用最小環境，不傳資料庫／模型憑證；沿用已驗證 Landlock 與 seccomp 拒絕網路、其他檔案及新程序。限制 512 MiB address space、20 秒 CPU、30 秒 wall time、4 MiB 配置、2 MiB 結果。parent-death signal 與 supervisor kill/reap 防止 API 終止或逾時後留下計算程序。原引擎每案例輸入／節點／累積中間結果限制仍適用。不截斷案例或把執行失敗轉成成功。

## 結果語意

- PASS：全部案例完成並符合人工指定結果／資料錯誤。
- FAIL：計算完成，但至少一個案例答案不符、錯誤不符或預期錯誤未發生。
- ERROR：隔離、資源、逾時、程序或配置問題；不能作為反例通過。

不可變 migration014 evaluation_receipts 保存狀態、案例摘要、固定輸入 digest、oracle／設計／來源／需求／環境綁定與 evaluator fingerprint。fingerprint 包含實作檔案、Python、Pydantic/core 與時區資料版本；部署有設定時另記 release_commit，測試未註冊部署則明確 unregistered。結果永遠 sample_only=true / execution_ready=false。歷史結果可讀取、下載並驗 digest；目前基準改變、引擎改版或未通過時，detail 回傳 blocking_reasons。測試集 confirmation-context 同步顯示 NOT_RUN/PASS/FAIL/ERROR/STALE 與最新紀錄 ID。後續審核必須重新檢查，不得僅依歷史 PASS 欄位。

結果紀錄、audit、outbox、冪等結果同一交易。API 重啟前若未提交，沒有成功紀錄；同鍵已提交則回原紀錄。重新計算純樣本不涉及來源或目標寫入。資料庫 FK 強制 oracle／testset／environment／project／job 一致。

## 驗證與限制

真實受隔離子程序測試包含最大 INT64、錯誤 oracle、預期錯誤不符／未發生、配置錯誤、逾時回收與環境憑證排除。PostgreSQL 測試涵蓋未確認拒絕、固定下載／不可變、冪等、跨作業、撤權、交易失敗、全域 admission、舊測試集、引擎變更及 FAIL／ERROR 不具資格。獨立備份還原 fixture 加入實際 PASS receipt。

本批尚未開放 S3 或部署 P2。下一步為友善設計／測試集／預期答案／預覽操作畫面與 S3 審核整合，之後完成全新安裝、LAN、大檔及復原的完整 P2 gate；P3–P7 依原任務順序進行。

### 本地證據（2026-10-29）

- preflight PASS；最終單元 148 PASS / 96 PostgreSQL skips；Ruff、OpenAPI、design schema、secret scan 與 diff whitespace 檢查 PASS。
- 原完整 PostgreSQL 套件 108 PASS / 64.27 秒，獨立非空資料庫與 artifacts volume 還原 PASS，含一筆真實樣本 PASS receipt。
- 縮小套件的第一次驗證：5 項測試 PASS，但還原腳本因未執行 test_data 建立 public.revisions 而失敗，未列為還原通過；原完整套件已重跑成功。後續縮小套件 12 項測試 PASS，但還原流程仍未完成；最終不採縮小還原結果，已用原完整流程驗證全部通過。
- Logs：/tmp/etl-ai-evaluation-context-unit.log、/tmp/etl-ai-evaluation-release-candidate.log；縮小套件紀錄 /tmp/etl-ai-evaluation-context-pg.log；失敗紀錄保留 /tmp/etl-ai-evaluation-maintenance.log。
- 沒有瀏覽器／部署變更；正式跨人流程仍需真人驗收，不能用合成帳號測試代替。
