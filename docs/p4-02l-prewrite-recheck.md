# P4-02l 執行前狀態複查

主機側 `p4_execution_gate.check_task` 在確認受保護的 P4 工作租約後，再次查詢連線目錄、操作人目前的專案／環境 execute 權限及 runner/verifier 憑證狀態。兩次連線查詢的 project/environment/connection、secret ID、版本、狀態、驗證時間與固定目的地必須相同；最後再核對一次工作租約。檢查期間撤銷連線、撤回權限、輪換連線版本或失去租約都會拒絕預檢。

這是縮小檢查期間狀態改變的時間窗，**不是**一次性寫入許可或原子寫入邊界。結果仍為 `write_authorized=false`，不能讓目前沒有 writer 的 P4 工作開始寫入。P4-03 仍需在實際 writer 的第一筆外部寫入邊界消耗一次性 grant，並處理其後的 UNKNOWN 核對；本批不開放 P4_EXECUTION API 派工。

專項合成測試涵蓋檢查期間連線撤銷、execute 權限撤回、連線版本改變與工作租約改變。P4-02 整體驗收仍需 live TRIAL/AIServer 連線的真實雙角色 proof、登入者啟用與撤權／撤銷負向案例；未通過前不採認 P4-03。
