# P1-04 / P1-05 登入與授權

## 行為契約

- 密碼保留原值、不 trim/normalize，12–128 Unicode code points，拒絕控制字元與已知弱密碼；Argon2id m=19 MiB/t=2/p=1。登入查無帳號也走 dummy hash，錯誤訊息一致。
- 帳號連續5次失敗後鎖15分鐘；失敗記錄在交易提交後回傳錯誤。鎖定期間拒絕正確密碼，成功登入重設計數。
- opaque session/CSRF token均為隨機值，DB只保存digest。30分鐘idle、8小時absolute；停用、重設或角色資格變更撤銷session。業務交易重新核對active/auth_version/session及專案成員資格。
- HTTP試用需明確 `ETL_AI_MODE=trial_http`、固定 `ETL_AI_ORIGIN`。session cookie保留HttpOnly/SameSite=Lax；CSRF cookie SameSite=Strict，修改命令需匹配session的X-CSRF-Token、精確Origin及JSON。正式模式HTTPS＋Secure cookie，trial session不能移用至production模式。
- bootstrap/activation/reset token一次性24小時；使用時鎖定，並行只能消耗一次。重新發行使同帳號舊token失效。首位管理員初始化只允許一次；最後一位啟用管理員不可停用/降權。
- 平台管理員管理帳號及角色資格，不自動取得專案資料。建立專案須明確指定合資格owner；專案管理者只可指派已具資格角色。環境review/execute另有grant，且每次核對reviewer/operator角色，撤銷角色不能沿用舊grant。
- natural person_id獨立於account ID，允許管理員明確識別同一人多帳號；正式自審阻擋將在P1-08核准交易套用此欄位。
- 專案/環境/成員/帳號管理命令需Idempotency-Key，重新驗權後才回原結果；同鍵不同內容409。憑證回應只在控制帳本保存nonce與安全metadata，透過獨立私密HMAC key重建相同token；identity_tokens仍只存digest。重送已完成的reset命令不再改帳號或撤銷新session。登入/登出及一次性token消耗使用其認證生命週期語意。

## 私密初始化

`python -m app.migrate` 後執行 `python -m app.bootstrap --output <不存在的本機私密檔案>`。只寫0600啟用URL，token放URL fragment，不進query/access log；console不印token。首次部署程序會交付本機檔案位置，帳號與密碼由owner自行設定。此批未部署、未初始化真實帳號。

`ETL_AI_IDENTITY_KEY_FILE` 指向至少32bytes隨機私密key；本機 `.secrets/identity_key` 已建立且git-ignore。Compose只掛API。部署時需驗證API UID能讀取必要secret；不以放寬整個private directory權限處理。key需納入本平台受控恢復材料，不入repository或日誌。

## 驗證

`make check`、`make test-p1`；auth測試不使用identity dependency override。19個PG/API cases涵蓋bootstrap並行/重用、密碼policy、cookie/CSRF/Origin/正式HTTPS、模式隔離、5次失敗及15分鐘後恢復、idle/absolute、logout/停用/reset/過期token、admin無自動業務權限、實際原檔下載與撤權、role資格/環境grant撤銷、同人多帳號欄位、stale session交易再驗、管理及憑證命令冪等。P1-02資料測試保留；獨立DB dump/restore及migration reapply仍通過。

UI、audit/outbox業務事件、修訂草稿、核准/queue與部署恢復在後續P1批次。此批identity_audit只涵蓋帳號/權限安全事件，不宣稱完整業務audit完成。
