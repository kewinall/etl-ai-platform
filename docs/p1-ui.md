# P1-09／10 操作畫面與待辦

## 功能

- React／TypeScript／Vite 同源 `/api`；登入、首次啟用、管理員帳號資格／停用／密碼重設、專案建立。
- 專案角色與環境授權分開設定。畫面依目前資格呈現入口，所有 API 仍逐次驗權限。
- 作業與 JSON 需求規格、不可變修訂歷史、API 差異、個人草稿、固定證據與送審。
- 審核中心可檢視送審版本與固定證據，核准／退回／改派。待辦期限必填改期理由、If-Match，通知接手人。
- 逾期提醒在 PostgreSQL 鎖與 audit/outbox 同一交易寫入，競爭 worker 不重複。改期、退回與改派不重設 reminder；重新送審的新待辦才有新提醒資格。
- S1–S7 狀態從後端讀取。S3–S7 尚未就緒，無 AI／Hop 真實執行入口；佇列僅 CONTROLLED_TEST。
- 一次性啟用／重設連結只在當頁顯示；token fragment 讀入後自 URL 清除。密碼／token 不放 localStorage。HTTP 下使用 getRandomValues 產生 command key，沒有依賴僅 HTTPS 可用的 randomUUID。
- 連線失敗重試相同命令保留 idempotency key；成功後新的操作使用新鍵。session 失效時隱藏工作區但保留原帳號記憶體編輯 buffer；同帳號重新登入核對版本，另一帳號重新建立工作區，明確登出清除 buffer。
- 手動刷新取得後端最新狀態；不將通知或舊命令成功回應當成目前有效核准。

## 驗證入口

```sh
make check
make test-p1
sh scripts/test_browser.sh
```

Browser script 使用本機 Chrome 與 Playwright，預設取 Codex bundled Node packages；可用 `ETL_AI_NODE_MODULES`、`ETL_AI_CHROME` 指定既有安裝。
建立唯一 `etl-ai-ci-browser-<pid>` 臨時網路與容器，DB synthetic/trust 僅在內部網路、無 host port；gateway 只綁 loopback 隨機空閒埠。結束移除本次容器／網路與啟用秘密，保存 `.state/browser-*/` 證據。不部署正式試用資料、不啟動 Vertica。

真實 UI 流程：啟用→登入→建專案→角色／環境授權→保存修訂→固定證據→送審→待辦改期→TRIAL 核准；1280/390 screenshot、無水平溢出、登入逾時 buffer、鍵盤登入／核准／草稿、雙頁競爭保存且草稿保留。不是 API mock。

本機後端43項 PostgreSQL/API及獨立DB restore已通過；包含新 context/候選成員/證據清單授權、期限授權、版本衝突、逾期競爭與重送去重。
完整批次仍需同 commit CI；本文件不宣稱試用部署／LAN／營運復原已驗收。

## 本批排障與修正

1. 初始 internal-only gateway：Nginx活躍，但host published port持續 connection refused。只為gateway加入edge bridge後，同一完整瀏覽器流程可連入；API/DB仍只接internal。實際compose也採web雙網路。依據：[Docker Compose networking](https://docs.docker.com/compose/how-tos/networking/)。未改host firewall／其他服務；rollback為還原本repo compose網路差異。LAN allowlist仍須部署時獨立測試。
2. 包住select的label使自動化精確名稱匹配包含option內容；改為明確htmlFor/id，瀏覽器流程通過。
3. SHA256長字串在390px水平溢出；加overflow-wrap:anywhere後DOM寬度斷言及screenshot通過。
4. 重新登入後必須等待版本核對完畢再按保存；測試等待enabled狀態，編輯器載入／保存期間停用輸入避免覆蓋新輸入。

## 邊界

P1仍待全新正式試用安裝、API/DB restart、首次管理員本機連結交付、LAN限制、固定映像部署、備份驗證及rollback。四個操作入口尚未解除fail-closed。完整設計表單與來源語意在P2，AI/P3、真實ETL/P4與交付P5維持未就緒。
