# P3 專用模型映像：固定發行檔批次

`backend/Dockerfile.model` 使用固定 digest 的 Python 3.12 Alpine 基底，從 [OpenAI Codex 0.162.1 官方發行](https://github.com/openai/codex/releases/tag/rust-v0.162.1)取得 `codex-package-x86_64-unknown-linux-musl.tar.gz`，以發行頁公布的 SHA-256 `a676f5722aae0d86cbe3764332f08eab1fdd89dc0a300b3ad4ffbf48611fa3e3` 在 Docker Build 時驗證。保留原套件的 `bin`、`codex-resources` 與 `codex-path` 配置，建置時檢查 `codex-cli 0.162.1`。基底、Python 依賴與 Codex 發行版本皆固定；此映像僅適用 x86_64 Linux。

映像以 UID 10001 執行，只複製 `ai_gateway`、`ai_transport`、`ai_model_service` 與共用契約模組，沒有應用程式資料庫模組、原檔解析器或內建登入資料。登入、工作與 socket 目錄在映像中預設為私有，實際 Compose 掛載與網路限制仍須下一批完成。未登入時服務不建立 socket，控制端不會領取 AI 工作。

本批驗證：`make build-model`；無網路、唯讀、移除 Linux capabilities 的容器確認 UID、Codex 版本、模組匯入與資料庫模組不存在；既有 Trivy HIGH/CRITICAL gate 掃描模型映像通過。GitLab CI 對相同 commit 建立、驗證與掃描 `etl-ai-model:<commit>`，記錄固定 image ID。這只證明映像可建置及基本邊界，尚未證明專用帳號登入、實際模型呼叫、容器間 socket 掛載、目的地限制或 P3-01 完成。
