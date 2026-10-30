# P4-02i 登入者啟用瀏覽器正向驗證

使用隔離瀏覽器、全新 PostgreSQL、真實 API 與 frontend 執行 `ETL_AI_BROWSER_SCENARIO=p4-connections sh scripts/test_browser.sh`。測試先由登入後的 project_admin 登記固定 `AIServer` 連線，確認缺證時 `/activate` 回 `CONNECTION_PROOF_REQUIRED` 且引用維持 `UNPROVISIONED`。測試夾具只在一次性資料庫直接插入與該引用完全綁定的合成雙角色 proof，接著在同一登入 session 透過畫面啟用並驗證 `ACTIVE`；最後撤銷且啟用按鈕消失。1280／390 像素、鍵盤、無密碼欄位、無 JS error、無橫向溢出也一併檢查。

合成 proof **不宣稱真實 P0 runner/verifier 連線通過**，也不會寫入 live trial。真實 P0 角色的唯讀探測與資源證據記於 `docs/p4-02g-proof-activation.md`；live trial 仍須由管理者先登記引用，操作員發行 15 分鐘 proof，再由登入者按畫面啟用。P4-02 仍未整體驗收；派工維持暫停，P4-03／P4-04 尚不可開始。
