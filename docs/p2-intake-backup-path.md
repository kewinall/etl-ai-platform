# P2 檔案優先原檔的備份路徑

P2 原檔放在 `intakes/<project_id>/<job_id>/<intake_id>/<object_id>`，而舊的封存路徑檢查只接受一般成果與 `sources`。因此，有 P2 intake 的備份會在 tar 驗證階段被拒絕。修訂後的檢查接受上述四層 UUID 目錄與原檔，仍拒絕多餘層級、缺少物件 ID、非 UUID 檔名、路徑逃逸及 symlink；既有 `sources` 和成果路徑規則保留。

`backend/tests/test_ops_host.py` 包含 intake 正反案例。`scripts/test_integration.sh` 對實際非空的來源與 intake volume 建立 tar，套用同一 `validate_artifact_tar`，再將資料庫及 artifacts 還原至新的隔離資料庫與 volume，比對原檔、parser 收據、來源選用歷史及資料集摘要。這證明新的 P2 儲存路徑能進入備份契約；試用環境的 restic 備份、切換與 rollback 仍需獨立演練後才能視為完整 P2 復原驗收。

本地聚焦測試 12 個、單元 164 個、PostgreSQL 整合 133 個與獨立非空還原通過；`make preflight`、`make check`、secret/diff 檢查也通過。同 commit CI 以本批提交後的驗證紀錄為準。此批沒有修改 UI，瀏覽器測試由既有 CI gate 重跑。P1 試用環境維持原版。

首次 CI57 的 `image-build` 在整合測試後段失敗，原因是 Docker CLI Runner 映像沒有 `python3`，而本機曾直接用主機 Python 執行 tar 驗證。驗證程式已改放到從固定測試映像建立的隔離 helper，從 GitLab checkout 串流建置，不使用 Runner 主機路徑 bind mount。修正後本地完整整合與還原重跑通過；須以後續同 commit CI 成功作為本批最終證據。
