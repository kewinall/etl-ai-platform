# P3-01 受控模型閘道：契約與持久佇列批次

第一批建立獨立 worker 將使用的 Codex CLI adapter 與版本化 JSON Schema。第二批加入內部持久佇列與不可變輸入快照，尚未開放提案 API、正式 AI worker 或模型呼叫；因此 S4–S7 仍顯示未就緒。`P3-01` 只有在專用 worker、訂閱登入、合成資料實際呼叫、佇列與重啟／失聯驗收完成後才可標為通過。

## 輸入與輸出

- `contracts/ai-proposal-input-v1.schema.json` 限合成資料、需求文字、至多兩份來源的欄名／型別／說明、固定 revision digest；不接受樣本值、原檔或任意擴充欄位。
- `contracts/ai-proposal-v1.schema.json` 限摘要、歧義、補問、支援的規則類型、未支援事項與依據。AI 回應只當候選提案，不能改 revision、核准、派工或執行 SQL／Hop。
- `scripts/export_ai_schema.py --check` 加入本機與 CI，確保版控 Schema 與 Pydantic 模型一致。

## 執行邊界

`backend/app/ai_gateway.py` 要求明確固定 model、專用且權限受限的 `CODEX_HOME`、獨立工作目錄。以 argv 和 stdin 呼叫 `codex exec`，啟用 JSONL、ephemeral、忽略個人設定／規則、read-only sandbox 與固定輸出 Schema；子程序只繼承四個必要環境變數，不帶 API key、資料庫密碼或主機設定。輸入上限 128,000 bytes、結果 1,000,000 bytes、事件 8,000,000 bytes、最長 600 秒；超時先停止整個子程序群並確認結束，結果缺失或能力碼超界會拒絕。用量沒有回報時保留 `unknown` 語意，不填 0。

後續 worker 容器必須只掛其專用登入資料與當次合成輸入，不能掛原檔、專案 repo、Docker socket 或資料庫密碼；API 不直接執行 CLI。訂閱登入使用專用 worker 的官方流程，不能複製主機個人 `auth.json`，也不能自動切換成 API key 計費。正式資料外送需另有核定清單與目的限制。CLI 旗標與 ChatGPT 登入方式依 [OpenAI Docs：非互動模式](https://learn.chatgpt.com/docs/non-interactive-mode)及[OpenAI Docs：Authentication](https://learn.chatgpt.com/docs/auth)核對；本機 CLI 0.162.1 的 `exec --help` 列出本批使用的旗標。

驗證：`backend/tests/test_ai_gateway.py` 使用假 CLI，檢查 argv、最小環境、Schema、輸入政策、能力碼拒絕、超時清理與大小上限。真正模型輸出品質、額度、登入與網路治理尚未由此測試證明。

## 持久佇列批次

`021_ai_proposals.sql` 讓 `AI_PROPOSAL` 與既有 `CONTROLLED_TEST` 共用 AI 全平台單一執行槽，另存不可變的合成輸入快照、摘要與固定模型名稱。入列前逐次檢查專案管理資格、TRIAL 環境、目前 revision 與摘要；領取時重新檢查資格與版本。P1 受控測試 worker 只能領取 `CONTROLLED_TEST`，也不能把 AI 提案標為受控測試成功。失聯工作維持 `UNKNOWN` 並保留槽位，等待人工核對。這批沒有公開入列路由，也沒有消費 `AI_PROPOSAL` 的執行服務。

驗證：`backend/tests/test_ai_queue.py` 在 PostgreSQL 檢查快照不可變、用途隔離、失聯 fencing、舊版與非合成輸入拒絕；完整 `make test-p1` 同時驗證既有佇列和獨立還原。

## 候選結果批次

`022_ai_proposal_results.sql` 以不可變嘗試紀錄綁定每次 claim 的 task、epoch、worker、輸入摘要和模型，再以不可變候選結果或失敗紀錄保存終態。模型回應須符合 `Proposal` 結構與容量限制；完成交易再次核對 lease、提交者權限、TRIAL 環境和目前需求版本，結果與工作終態及事件同時提交。版本或資格已變更時，工作標為取消且不保存候選結果。重複／過期回報被 fencing 拒絕；程序停止未確認的錯誤不能標為失敗並釋放全平台 AI 槽位。

這批仍沒有模型服務容器、登入、公開提案 API 或實際 Codex 呼叫；`ai_proposal_results` 僅代表候選提案建立成功，不代表審核、核准或 ETL 執行。`backend/tests/test_ai_queue.py` 驗證錯誤 token、重複回報、資料庫不可變、版本變更、受控失敗與失聯槽位。

## 控制端與模型端傳輸批次

`ai_worker.py` 是持有資料庫存取權的控制端，先檢查模型 socket 存在才領取工作，領取後只將已驗證的合成輸入快照和固定模型名稱交給 `ai_transport.py`。控制端等待模型服務時每 10 秒心跳；心跳失敗會發出取消訊號，且不回報成功／失敗。Unix socket 協定有 128 KB 請求、1.1 MB 回應和 620 秒期限，回應必須明示模型程序已停止並回收。斷線、錯誤格式或停止狀態不明時，佇列槽位維持占用直到失聯核對。

這批只以假的本機 socket 及 PostgreSQL 測試控制流程；真正模型服務與容器尚未建立，試用環境不啟動 `ai_worker`。下一批須在獨立容器提供 socket，僅該容器可掛專用 `CODEX_HOME`；控制端不得傳送資料庫密碼或原檔，模型端不得掛資料庫憑證、原檔或 Docker socket。另需測試實際 Codex 子程序中止／回收、容器重啟、限制網路目的與專用訂閱登入。

## 模型端程式批次

`ai_model_service.py` 實作單一 Unix socket 接收者：只接受版本化、摘要吻合的合成輸入與固定模型；啟動前及每次呼叫前檢查專用 `CODEX_HOME` 的 ChatGPT 訂閱登入，拒絕 API key 模式與資料庫／API key 環境變數，socket 目錄須由服務 UID 擁有且不可供其他使用者讀寫。回應帶原輸入摘要與已回收的子程序狀態。`ai_gateway.py` 在控制端斷線時中止整個 Codex 子程序群、確認回收才清除暫存；無法確認時回傳不確定狀態，控制端保留佇列槽位。

`backend/tests/test_ai_model_service.py`、`test_ai_transport.py` 與 `test_ai_gateway.py` 使用假 CLI 驗證訂閱／API key 拒絕、模型與摘要一致、無憑證環境、socket 存活及斷線中止。這批尚未建立可部署的專用映像、Compose 服務、正式登入資料或真實模型呼叫，P3-01 仍未通過。

後續 `backend/tests/test_ai_queue.py` 的跨程序測試先在模型 socket 未就緒時啟動控制端，核對工作保持 `QUEUED`，再以新程序透過測試 socket 領取同一份不可變輸入、保存候選提案與用量。這證明 PostgreSQL 佇列跨控制端程序存活；測試 socket 回應仍是假模型收據，不能代替專用 ChatGPT 登入及真實合成提案驗收。
