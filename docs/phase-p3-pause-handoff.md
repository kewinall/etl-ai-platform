# ETL AI R1 階段暫停與跨電腦接續

更新：2026-11-01（Asia/Taipei）。本文件以 GitLab `main`、固定部署與實測證據為準；歷史討論或 P0 單獨通過不能替代新平台驗收。

## 目前決策與可驗證狀態

- 使用者更新目標：P3 驗收後暫緩 P4–P7；整理完成、未完成與後續順序至 GitLab。新 GitHub private repository 由使用者建立後，再複製完整 Git 歷史並核對 SHA。恢復 P4 須取得新的明確指示。
- GitLab 為現階段原始碼與 CI 主來源：`root/etl-ai-platform`，本機 remote `ssh://git@127.0.0.1:2224/root/etl-ai-platform.git`。GitLab 的 SSH 2224 與 Web 8929 **只綁 127.0.0.1**；主機 SSH 22 綁 `192.168.88.150`。跨電腦須先以已授權主機帳號建立 SSH tunnel，不能直接對 LAN 的 2224 clone。
- 暫停時已部署的程式基準 `5ae447f94937af0c5a2387bc57308dd83c2a6909`；GitLab pipeline #197 全部通過。試用固定 release `20261101082459-a1f64c31`，八項服務 ready，41 個 migration，匿名 API 401。試用佇列暫停，RUNNING/UNKNOWN 0；`aiserver_trial` 已啟用；`vertica-lab` 已停止並回到原 8/16 GiB 限制。固定映像與備份證據保存在主機 `.state/`，不在 Git。文件提交可能使 `main` HEAD 前進，但不代表試用映像已更新。
- 先前 P4 實測已發生，屬部分通過；此次暫停不撤銷已通過的原始證據，也不把它們擴張為 P4 整階段通過。任何未完成的 P4 工作都不得開啟 live 派工或自動重播 ETL。

## 階段狀態

| 階段 | 狀態與證據 | 接續條件 |
|---|---|---|
| P1 平台基礎 | 已驗收；見 `docs/p1-acceptance.md`。登入、專案、修訂、審核、權限與持久佇列已交付。 | 維持試用入口、權限與備份。 |
| P2 無 AI 設計 | 已交付並經分批驗收；來源上傳、人工確認、設計、測試集與 oracle 可在無模型情況運作。分批證據見 `docs/p2-intake-acceptance.md`、`docs/p2-capacity-http.md`、`docs/p2-isolated-deploy-recovery.md` 及相關 CI。早期文件所寫「尚未完整驗收」反映當時批次，不可當作目前狀態。 | 新來源或需求變更需重跑對應契約與審核。 |
| P3 AI 與產生器 | 已驗收既定範圍；真實模型／佇列見 `docs/p3-live-model-acceptance.md`；受控提案、固定 Hop 範本、不可變候選與未綁定驗證見 `docs/p3-06-acceptance-matrix.md`、`docs/p3-07-acceptance-matrix.md`。P3 候選 `execution_ready=false`，AI 無核准或任意執行權。 | 保留專用模型登入與固定影像；P3 通過不表示 Vertica 寫入通過。 |
| P4 真實執行 | **暫緩、部分驗收**。以 `docs/p4-04h-p0-oracle-matrix.md` 為逐案對照；T01 專用角色拒絕矩陣、T02 正反客戶計數、T08 lost ACK 已有新平台實測證據。T03 五筆小數原列已通過，完整字串與排序仍待完成。T04 零列、全 NULL、錯誤型別仍未整案驗收。T05–T07、T09、T10 仍有列明的缺口。 | 恢復開發前重新盤點 live 狀態、備份、資源與原 P0 oracle；逐案完成物理實測及獨立還原。 |
| P5 固定交付 | 尚未開始。 | P4 完整通過後驗證 ZIP/SDM/manifest、下載授權與 bytes 一致。 |
| P6 營運與復原 | 尚未開始。 | P5 通過後驗證排程、監控、保留、NAS 備份及 RPO/RTO。 |
| P7 整體驗收 | 尚未開始。 | P6 通過後驗證安全、容量、正式第二人與 HTTPS 等退出條件。 |

## 暫停點與下一批

`feature/p4-04l2-t04-zero-physical` 在 commit `2511ba1` 保存尚未合併的零列 CSV 物理驗證草稿。它只為 P0 T04 的一個子案例增加固定零列 profile、唯讀 stage verifier 與發布拒絕檢查。`make check`、418 個單元測試、252 個 PostgreSQL 整合測試及非空資料獨立還原通過；**沒有物理 Vertica 驗收、沒有部署，不可視為 T04 通過**。先前 `main` 的 P4-04l1 僅證明原 P0 零列檔可經核准 API Run 進入 staging 準備。

使用者日後明確恢復 P4 時，先從這個分支檢查最新 diff、CI 與測試結果，修正任何失敗；再用新鮮 Vertica 離線備份及獨立開機還原作為開工門檻，執行零列 staging=0、發布拒絕、final/ledger=0、無重播及清理驗證。之後依 `docs/p4-04h-p0-oracle-matrix.md` 補齊 T04 全 NULL/錯誤型別、T03 剩餘字串與排序、T05–T07/T09/T10 的平台實測。每一批須通過檢查、測試、相同 commit GitLab CI、備份與還原、固定映像及必要部署 smoke，才進下一批。

## 跨電腦取得與恢復

1. 在另一台已獲授權的電腦，確認可 SSH 至主機 `192.168.88.150:22`（若 IP 已變，以實際位址為準），以主機帳號開 tunnel：`ssh -N -L 2224:127.0.0.1:2224 -L 8929:127.0.0.1:8929 homeadmin@192.168.88.150`。在另一個終端執行 `git clone ssh://git@127.0.0.1:2224/root/etl-ai-platform.git`；瀏覽器可透過 `http://127.0.0.1:8929` 看 CI。確認 `main` SHA 與 CI 成功；不要使用聊天紀錄作為程式版本。
2. 讀取本文件、P4 oracle matrix、README、Compose/Makefile 及最新 GitLab pipeline。選擇要續作的 feature branch；未經驗收的分支不得直接合併或部署。
3. `.secrets/`、`.state/`、資料庫、成果 volume、模型登入與 Vertica lab 設定均不隨 Git clone；依受控操作文件在目的地主機獨立建立或還原，絕不把憑證寫入 Git。復原前核對實際部署 commit、備份完整性與佇列暫停狀態。
4. 若要恢復 P4，先執行 `make preflight`、`make check`、`make test-p1`，檢查 ≥3 GiB live 記憶體餘裕與 ≥20 GiB 磁碟，取得可驗證備份；只操作 `etl-ai-trial` 與隔離測試 lab。失敗時保留現場，人工核對 UNKNOWN，禁止自動重播或 `down -v`。

## GitLab 到 GitHub 的階段性複製提案

使用者建立**空白 private** `kewinall/etl-ai-platform` GitHub repository 並提供 URL/存取權後，在具兩邊授權的主機：

```bash
git clone --bare ssh://git@127.0.0.1:2224/root/etl-ai-platform.git etl-ai-platform-transfer.git
cd etl-ai-platform-transfer.git
git remote add github git@github.com:kewinall/etl-ai-platform.git
git push github --all
git push github --tags
git ls-remote origin refs/heads/main
git ls-remote github refs/heads/main
```

核對兩邊 `main` SHA、所有預期分支與 tag；記錄複製日期與 commit。GitHub 複製只含 Git 追蹤內容，不含主機憑證、`.state` 證據、資料庫、volume 或 CI Runner 設定。GitLab CI 繼續依相同 commit 驗證，除非後續另行決定切換 CI。複製完成並回讀後才結束本階段任務。
