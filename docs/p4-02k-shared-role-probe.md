# P4-02k 單次隔離啟動的雙角色連線探測

`scripts/p4_issue_proof.py` 現在使用 `p4_verifier_probe.run_roles(('verifier','runner'))`。固定目的地、映像與兩個唯讀 Java 探測保持不變；兩個角色在**同一次**受控 Vertica lab 啟動與 internal Docker network 中依序執行。每個角色的 P0 專用密碼只於其探測時從 lab 讀入主機記憶體，透過 stdin 交給非 root、唯讀、512 MiB worker，不建立檔案副本、不放入 argv/env/API/DB/Git/日誌。只有兩個結果都符合固定身份、目標及映像時，proof issuer 才重查連線版本與狀態並插入短效證據。

資源門檻仍為啟動前至少 7 GiB MemAvailable、20 GiB 磁碟，執行中不得低於 3 GiB。lab 僅測試期間暫設 6 GiB；成功或失敗均停止 worker/lab、移除臨時網路並核對原 8 GiB/16 GiB 限制。合成測試驗證第二個角色失敗也會清理，且沒有發行 proof。

2026-10-30 真實固定唯讀 JDBC 兩角色同 session PASS，最低 MemAvailable **7.27 GiB**；測後 lab `exited`、8/16 GiB 已恢復。這只證明 P0 專用角色當時的最低 SELECT 能力；live 平台沒有 AIServer 連線引用、沒有對該引用發 proof 或 ACTIVE 轉換，也沒有 writer。因此 P4-02 整項仍未驗收，P4-03/04 不得採認。
