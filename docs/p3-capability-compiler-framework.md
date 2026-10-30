# P3-04 固定能力範本與編譯器框架

`backend/app/capability_compiler.py` 定義 R1 固定能力白名單：CSV／XLSX 來源、SELECT、CAST、FILTER、SORT、DEDUPLICATE、AGGREGATE、LEFT_JOIN，以及受控 APPEND 目標。每個能力有固定版本、後續實作階段與必要的執行時檢查。候選 AI 提案不能增加能力碼、提供模板路徑或執行任意 expression／SQL。

`plan(design, contracts)` 僅接收授權呼叫端已按專案解析的來源契約；它重新執行 P2 靜態驗證，按資料流順序輸出經型別檢查的來源契約、規則、欄位與目標，以及各自的 digest，並產生可重現的 `plan_digest`。來源原檔、樣本列、憑證及連線秘密不進入計畫。契約或規則改變會產生不同 digest；版本失配與未核定運算會拒絕。

目前所有範本描述皆標為 `renderer_ready=false`，計畫標為 `NOT_RENDERED`、`execution_ready=false`。`render()` 明確拒絕產生可執行產物。P3-05／06 才在此固定契約下實作與驗證 Hop 元件；P3-07 綁定不可變候選產物與設計版本。P4 之前不啟動 Hop／Vertica，也不授予目標寫入權。

驗證：`make check`、`make test-p1`。單元測試檢查相同設計可重現、規則與來源變動改變 digest、來源版本失配拒絕、AI 無法擴充白名單，以及未具 renderer 時絕不生成可執行檔。
