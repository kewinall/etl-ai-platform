# P3 模型 Proxy 接入批次

`ai-model` 仍只連封閉 `model_link`，`ai-proxy` 同時連 `model_link` 與專用 `model_egress`，並使用後者作預設閘道。持有資料庫憑證的 `ai-controller` 僅連原本的 `internal` 網路，經唯讀 Unix socket 與模型通訊，無法直接連到 Proxy。Proxy 不掛載機密、資料或 Docker socket，也不發布主機 port。`scripts/check_model_isolation.py` 驗證這些 Compose 不變條件。

模型服務使用固定的 `ETL_AI_MODEL_PROXY=http://ai-proxy:3128`。登入狀態檢查與 Codex 子程序只收到經程式組裝的 `HTTP_PROXY`、`HTTPS_PROXY`、`ALL_PROXY`；不繼承主機的代理設定。其他代理值會在執行前拒絕。模型容器本身沒有直接對外網路，因此即使 CLI 不遵從代理，也不會繞過目的地限制。

release 登錄要求同 commit CI 與 API、web、DB、model、proxy 五個固定映像 ID；維運暫停、備份、回復與煙霧測試涵蓋 Proxy。舊版 P2/P3 release 的服務集合仍可回復。資源預估只把這次新加入的服務計入，並保留 1 GiB 升級餘裕；本次 P3 到 P3+Proxy 為 1.5 GiB。主機剩餘記憶體至少 3 GiB、磁碟至少 20 GiB 的門檻維持不變。

本批完成後仍需使用專用 `CODEX_HOME` 以 device code 登入 ChatGPT 訂閱，並在合成資料上完成真實提案、固定模型及佇列/失聯驗證，才可標記 P3-01 通過；目前沒有公開 AI 提案 API。

登入完成且模型 socket 就緒後，以 `make smoke-p3-model` 執行一次固定合成需求。此入口只經控制端的唯讀 socket 取得候選提案，檢查 `AGGREGATE` 規則有輸入依據，並在 `.state/evidence/` 以獨立檔案保存輸入與提案的 digest，以及模型回報的 token 用量；沒有用量時記為 `null`，不推定為零。它不入列、不改資料庫、不核准或執行 ETL。未登入時必須拒絕；逾時或無法確認回應時不得自動重送，需先人工核對模型程序狀態。完成此煙霧測試仍需驗證持久佇列、重啟與失聯控制，才能通過 P3-01。
