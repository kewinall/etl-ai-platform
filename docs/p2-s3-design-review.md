# P2 S3 設計預覽與審核

本批接續 CI36 全部成功的 d472a84f3aa20acf35ef719bff3699004277fac6。實作遵循已採認工程方案的階段語意：S3 核對設計流程、mapping、轉換與錯誤策略；S4 才核對候選、資料集、oracle 與一次執行 grant。測試集／oracle 變更從 S4 重審，不要求 S3 先具備 S4 的執行資格。

## 後端契約

- 既有送審 API 新增選填 design_revision_id；S3 必須明確指定目前設計版本，evidence 必須為空，由平台重建設計證據。文字附件不能冒充平台設計預覽。
- S3 要求同專案／作業／環境、目前需求版本的有效 S2 核准。重新計算 S2 指紋並讀取固定證據 bytes，拒絕撤銷、舊來源契約、環境變更或證據竄改。
- 設計必須是目前 head、綁定目前需求與來源。平台重新執行靜態 preview，確認規格 digest、完整預覽內容與 preview digest；不是信任客戶端 PASS 宣告。
- 審核 snapshot 固定 design_revision_id、design_digest、preview_digest、preview_engine_digest、upstream_approval_id/fingerprint、需求／來源／環境／mode；execution_ready=false。核准時同一交易再次核對。
- 正式模式禁止送審者、需求作者或設計作者本人核准，包括相同自然人的不同帳號。TRIAL 維持已核定自審。
- 新設計既有失效機制從 S3 生效；引擎／上游快照改變時，舊頁核准拒絕。重新送審會保留並 supersede 舊審核、失效 S3 起舊核准與關閉舊待辦，建立新人工決定。
- S2 未帶 design_revision_id 時保留原命令 digest 格式，避免升版後相同冪等命令變成 mismatch。
- design-review-context 提供目前可送審與阻擋原因；stages 可指定 environment_id 檢查 S3。S4–S7 仍為 CAPABILITY_NOT_READY。

## 畫面與範圍

作業頁顯示固定設計的需求對照、流程、欄位型別、轉換／關聯條件、目標與整批拒絕策略，並可指定合格審核人送出 S3。審核中心依送審 design_revision_id 取得實際設計、驗 digest、檢視與下載；進階原文／前後版內容可展開。退回、重新送審、核准與待辦沿用真實 API。

本批完成設計審核入口；友善的設計編輯／測試集／oracle／樣本結果操作畫面仍待完成。瀏覽器合成設計由受保護 API 建立，此證據不能當成設計編輯表單已驗收。

## 驗證

- 148 單元 PASS / 101 PostgreSQL skips；Ruff／OpenAPI／design schema／secret／diff checks PASS；preflight PASS。
- 最終 PostgreSQL 113 PASS / 67.50 秒，獨立非空資料庫與 artifacts 還原 PASS。正反例包含 S2 必要、平台證據、跨作業、S2 bytes 竄改、退回重送、舊設計／引擎拒絕、正式設計作者迴避、S2 冪等格式及測試集變更保留 S3。
- 瀏覽器完整核心流程 PASS：實際 S3 送審→退回→重送→鍵盤核准；1280／390 無水平溢出。既有來源 CSV140000 rows／XLSX、上傳續傳、S2、session、衝突流程同時通過。
- 初次 browser2522780 因測試退回後未重新選取作業而逾時；failure screenshot 證明停在未選作業畫面。補上操作後 browser2540620 完整 PASS，未修改後端規則或放寬斷言。
- 兩尺寸 design-review 圖已人工檢視。證據：.state/browser-etl-ai-ci-browser-2540620/result.json、design-review-1280.png、design-review-390.png。
- 非空還原 fixture 新增真實 S2/S3 核准與固定需求證據，與既有來源、設計、oracle、evaluation 一起核對完整 manifest。

Logs：/tmp/etl-ai-s3-unit.log、/tmp/etl-ai-s3-pg-final.log、/tmp/etl-ai-s3-browser-final.log、/tmp/etl-ai-s3-contract.log。

尚未部署至試用入口；完整 P2 安裝／LAN／大檔／復原 gate 尚待完成。正式第二位真人及 HTTPS 仍為後續實際驗收條件，不能以合成測試取代。原 61 個任務 ID 與 v1.52 保留，P3–P7 未提前開工。
