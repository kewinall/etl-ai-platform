# P3 隔離模型服務批次

`compose.yaml` 將持有資料庫權限的 `ai-controller` 與執行 Codex CLI 的 `ai-model` 分開。模型服務只掛載 `model_auth`、`model_socket` 及私有 tmpfs 工作目錄；沒有資料庫或 API secret、原檔成果 volume、Docker socket、公開 port。`model_link` 是封閉網路；本批不提供模型對外連線。控制端持有資料庫 secret，透過唯讀掛載的 Unix socket 傳送合成輸入。兩者以 UID 10001 執行，移除 capabilities、啟用唯讀根目錄與 `no-new-privileges`，並限制記憶體與程序數。

固定模型名稱暫定 `gpt-6.1-sol`；[OpenAI 官方程式開發指引](https://developers.openai.com/api/docs/guides/code-generation)列為 Codex 可用模型。此名稱仍須以專用 ChatGPT 訂閱登入與真實合成提案驗證，未通過前不視為 P3-01 驗收。沒有專用登入時，模型容器維持可觀察狀態但不建立 socket，控制端不領取 AI 工作。專用登入資料不進入映像或程式庫。

實際 Codex CLI 0.162.1 的 `login status` 將狀態字串寫到 stderr。模型服務同時檢查 stdout 與 stderr，但仍要求退出碼為零且明確顯示 ChatGPT 登入；API key 模式不得使 socket 就緒。回歸測試覆蓋兩種輸出串流與 API key 拒絕。

`trial_ops` 的 release 登錄會要求同 commit CI 成功及固定的 API、web、DB、model 映像 ID。模型登入和 socket volumes 專用且不覆蓋 P2 資料 volume；部署、備份、rollback 會停止控制端與模型服務。備份包含業務資料與原檔，不包含模型訂閱登入憑證；還原到新 volume 後須重新進行專用登入。舊版 release 仍按舊服務集合運作。

本批驗證：`make preflight`、`make check`、`make test-p1`、`make build-model` 與 `make test-model-boundary`。最後一項在無網路、唯讀實際容器中檢查 UID 10001 的模型 socket 可供控制端以唯讀掛載連線，並確認未登入模型容器不建立 socket。受控對外連線、專用 device-code 登入、真實模型呼叫及 P3 產生器屬後續批次；目前不可用功能須維持未就緒狀態。

CI 的固定 Docker CLI 映像基於 Alpine 3.24，執行隔離測試時安裝固定版本 `python3=3.14.10-r1`；此工具只供 CI 腳本使用，不加入平台 runtime 映像。
