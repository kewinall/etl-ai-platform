# P2 測試集與人工預期答案

Migration 013 保存不可變 testset_revisions 與 oracle_confirmations。測試集綁定同專案、同 Job 的確切設計版本；設計再綁定需求與來源契約。保存採 If-Match、request digest/idempotency；衝突持久保存草稿。修改測試集使 S4 起的核准失效，保留 S2/S3。後續階段尚未開放，測試中的下游核准僅是失效範圍的合成 fixture。

## 契約

`/api/projects/{project_id}/jobs/{job_id}/testset` 提供 head、版本保存／歷史／詳情／固定 bytes 下載，以及版本的 confirmation-context 與 confirm。所有操作逐次檢查專案權限；確認另須 reviewer 與明確環境 review grant。管理員不自動取得資料權限。

每份測試集上限 1 MiB、100 個唯一 ID 案例。每個案例包含用途、需求 ID、精確來源 ID 的 samples 及人工填寫的預期 ROWS 或 ERROR。數值使用字串；NULL、空字串、布林值保持區別。正例預期結果依目標欄位型別驗證；反例樣本允許無效資料。僅允許資料／語意錯誤作為預期錯誤，不能把時間／記憶體上限或執行基礎設施失敗當成測試成功。

缺少正例、反例或需求覆蓋可保存草稿，但不可確認。確認要求明確 acknowledgement，綁定 testset/design/requirement/environment/mode 與 digest。TRIAL 允許自審；PRODUCTION 拒絕需求、設計或測試集作者本人，包含同自然人的另一帳號。確認、audit、outbox 同一交易，並行確認只保存一筆。歷史確認不可覆寫；版本、來源或需求改變後必須重查 blocking_reasons，不能只以 confirmation 存在判定仍有效。

本批不執行樣本測試。人工確認不等於計算通過，context 明確回傳 evaluation_status=NOT_RUN。不可用引擎實際結果自動替代人工預期答案。下一批需要受監督的執行與可信結果紀錄，再接友善畫面及 S3 完整審核。

## 驗證證據

- 上一批 CI34：5fe9731365961cf634796c8f9a29a51aacbf39bd success，重新讀回確認。
- preflight PASS；單元 142 PASS / 91 PostgreSQL skips；Ruff、OpenAPI 與 design schema 漂移檢查 PASS。
- 第一輪 PostgreSQL 100 PASS；最終 103 PASS / 59.22 秒，包含同自然人多帳號、並行確認唯一性、交易失敗回滾與 S3/S4 失效範圍。非空 testset/oracle、設計、來源 bytes 與完整 manifest 在獨立資料庫／volume 還原後一致。
- 本地 logs：/tmp/etl-ai-testsets-preflight.log、/tmp/etl-ai-testsets-unit-final.log、/tmp/etl-ai-testsets-pg-final.log。
- PRODUCTION 不同自然人測試使用合成帳號，只證明程式規則，不代表正式第二位真人驗收。

P2 全階段尚未驗收；P1 試用部署不變。S3–S7 未開放，P3–P7 待依序完成；原 61 任務 ID 保留。
