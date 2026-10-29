# P3 模型對外連線 Proxy 原型批次

`proxy/Dockerfile` 在固定 digest 的 Alpine 基底安裝 `squid=7.6-r0`，以非特權 UID 10001 執行。`proxy/squid.conf` 只接受 `CONNECT` 到 port 443，目的地限定 `chatgpt.com`、`auth.openai.com`、`api.openai.com`，並拒絕私有、loopback、link-local、保留與 multicast 目的地址，防止允許的名稱重新解析到本機網路。最後明確拒絕所有其他請求。設定沒有 TLS 解密、API key、資料庫憑證、原檔或對外公開 port。

這些最小目的地根據 [OpenAI 網路建議](https://help.openai.com/en/articles/9247338-network-recommendations-for-chatgpt-errors-on-web-and-apps)與 [Codex 認證文件](https://learn.chatgpt.com/docs/auth)選定；真實訂閱登入與模型呼叫仍需驗證，若有必要新增目的地，必須以實際失敗證據、設定變更與重新驗證處理。

本批是未接入試用 Compose 的獨立原型。`make build-proxy`、Squid 設定解析、`make test-proxy-policy` 的封閉網路負案例（非 TLS、非允許網域、IP 直連、DNS 重新綁定）、無憑證的 `chatgpt.com:443` 正向 CONNECT，以及 Trivy HIGH/CRITICAL 掃描均已在本機通過。CI 以相同 commit 重建並執行負案例與掃描。下一批才把 Proxy 接入 `model_link` 與專用對外網路，並將固定代理設定傳給 Codex CLI；接入前模型服務仍沒有對外網路。
