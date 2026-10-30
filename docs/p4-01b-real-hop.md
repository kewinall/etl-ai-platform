# P4-01b 真實 Hop 程序探測

本批擴充操作端隔離器的 `launch-hop-probe`，只執行固定 P0 Hop 2.12 映像內的官方 `delay-row-basic.hpl`，HPL SHA-256 為 `874c35f4c7b55f291c535c0cfc70da8477a8015c5606c158c835de9bb577d939`。該 sample 僅生成合成列、延遲及寫入容器日誌，沒有資料庫、HTTP 或目標表輸出。啟動前核對映像 ID 與 sample bytes；本機執行設定寫入容器 `/tmp`，接著以 `exec` 讓 Java `HopRun` 成為容器主程序。

容器沿用 P4-01a 的非管理員、唯讀根目錄、獨立暫存、無網路、無掛載、無憑證及資源限制；同機的啟動鎖與活躍 Hop 標籤防止兩個操作端探測同時啟動。`make test-hop-real` 依序用兩個合成專案啟動真實 Hop，查核 Java 程序與 `Execution started` 日誌、主機 PID、專案工作目錄隔離、第二個並行請求被拒絕、lease 到期不自動殺程序，以及明確停止。測試成功清除容器，私人 ledger 保留程序證據；失敗保留現場。

這仍是**探測器**，沒有接上產品候選產物或派工，不含資料庫連線、暫存表或正式憑證。因此 P4-01 整項尚未驗收；下一批須在受控合成資料庫與隔離網路中驗證兩專案暫存表、正式連線池與憑證邊界，且不能將本批當成 Vertica 寫入通過。

```bash
make test-hop-real
python3 scripts/hop_sandbox.py launch-hop-probe --project <PROJECT_UUID> --run <RUN_UUID>
python3 scripts/hop_sandbox.py observe --run <RUN_UUID> --lease-seconds 60
python3 scripts/hop_sandbox.py stop --run <RUN_UUID> --reason 'operator reconciliation'
```
