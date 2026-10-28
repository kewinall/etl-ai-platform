# P1-08／11 審核與佇列

P1-08／11 基礎於 commit 912dc06f8ec539bd376f17897923208f23c4e72c、pipeline 11 通過。後續待辦與 UI 整合見 p1-ui.md；試用部署仍須整體驗收。

## 已實作的受控佇列

- PostgreSQL queue_tasks 保存專案、作業、修訂、環境、送出者、FIFO sequence、epoch 與狀態。
- 全域控制列鎖與 partial unique index 同時保護 AI／HOP 各一個 RUNNING 或 UNKNOWN 工作。
- 專案 last_dispatch 實現輪流派工，同專案 sequence FIFO。預設每專案最多 20 個未完成工作。
- 每次 enqueue 與 dispatch 都檢查目前環境執行權限；修訂過期或撤權的排隊項取消並保留稽核。
- 受控 worker 每 10 秒 heartbeat。超過 60 秒轉 UNKNOWN，保留配額，拒絕舊 epoch／token 回報。
- 本機維運可以暫停 queue_control.paused；暫停只阻止新派工，不遺失工作。
- P1 只接受 CONTROLLED_TEST；EXECUTE 明確回 CAPABILITY_NOT_READY。worker 不載入模型、Hop、shell 命令或外部資料庫連線。
- 測試結果只能透過有鎖的 worker_update 寫入 controlled_results，與成功狀態、audit、outbox 同交易。
- UNKNOWN 的測試核對是明確操作，必填理由；查核結果不存在並提升 epoch 後標 FAILED，不重送。此證明僅適用沒有外部寫入的 P1 worker，不能沿用至 P4 真實 ETL。
- lease 原值僅存在領取 worker 記憶體，不出現在業務 API；DB 保存 digest。

## 目前驗證

隔離 PostgreSQL integration 40 cases PASS（包含既有登入、修訂、事件及新增佇列／審核）；獨立 DB restore PASS。
新測試包含六個並行領取者、跨專案輪流與 FIFO、AI/HOP 配額、失聯不釋放、舊 worker fencing、冪等與配額、撤權與過期修訂、交易故障回滾。
實際 worker subprocess 被 terminate 後啟動新程序：工作保留、不重播；明確核對後只執行下一個工作。

## 審核契約

- S1–S7 完整階段索引。P1 的 S1／S2 可準備與核准需求；S3–S7 明確 CAPABILITY_NOT_READY，直到 P2–P5 加入各階段的可信平台證據。
- P1 需求 spec 使用非空 requirements、target 字串，以及 sources 陣列（每個來源有 name 與非空 fields 欄名陣列）。完整型別與資料語意契約在 P2。
- S2 證據為同專案、同修訂不可變 artifact，kind=requirements。送審及核准重新讀 bytes、size、SHA256，缺證、空白、竄改皆拒絕。
- snapshot 綁 project/job/revision/digest/environment/environment_digest/mode/stage/evidence。核准需 If-Match 與 fingerprint；資格、核准、audit、outbox 同交易。
- TRIAL 可自審並永久標示；PRODUCTION 比對 reviewer 與修訂作者、送審者 person_id，同人不同帳號亦拒絕。
- 需求／來源／目標／未知欄位變更 semantic_restart_stage=2；僅 mapping/transforms=3；僅 datasets/oracle=4。追加 invalidation 關係，不刪核准。
- 所有既有核准均綁原修訂 bytes；即使較早語意階段未受影響，新修訂仍需重新建立 snapshot，不自動移植核准。
- 退回需原因、待修項、合格接手人；期限可選。重新提交建立新 review item。
- project_admin 可改派待審項目，重查新審核人環境權限、提升版本並通知；不可改派已核准項目或重寫歷史核准。
- 冪等成功回應代表原命令結果，是否目前有效必須讀目前 review／invalidation；任何後續執行能力仍須重新檢查 snapshot，不得依舊 HTTP 成功回應授權。

## 本批剩餘工作

1. P1-08/11 check／unit／PG40／restore／build 與 pipeline 11 已通過。
2. P1-09/10 已加入待辦期限編輯與逾期一次提醒，驗證紀錄見 p1-ui.md。
3. P1-09/10 UI 依序於本批 gate 通過後開始，另以自身 commit CI 與 Workspace 證據驗收。
4. 平台容器／API 與 PostgreSQL restart、部署復原、LAN 驗收仍屬後續整合驗收，未以 subprocess 測試冒充。
