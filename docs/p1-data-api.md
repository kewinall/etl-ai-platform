# P1-02 / P1-03 資料與 API 契約

本批建立 PostgreSQL forward migration、專案關聯、Job/immutable Revision、immutable artifact metadata、固定內容 digest、版本衝突與命令冪等。登入接續 P1-04/05；目前業務 API 預設回 401，測試的 dependency override 不在 runtime 啟用。

- UUID 是識別；任何資源查詢都帶 project_id，先判定成員與操作角色。平台管理員沒有自動業務資料權限。
- 複合外鍵限制 job/revision/artifact 的專案與 job 關係。DB trigger 拒絕更新或刪除 immutable revision/artifact；只有新 revision 能保存內容。
- canonical JSON v1：UTF-8、排序 key、無多餘空白；精確小數使用字串，拒絕 JSON float。digest 不包含可變核准狀態。
- 保存帶 `If-Match: "<job version>"`。缺少回 428；版本不符回 409，回應保留 submitted draft。前端永久草稿在 P1-06/07 實作。
- 命令帶 `Idempotency-Key`；scope 是 project + actor + key，digest 包含操作、資源、版本與 payload。同 key 同內容重播原狀態與結果；不同內容回 409。PG advisory transaction lock 處理並行重送；每次仍先驗權限。
- P1 synthetic text artifact 入口上限 1 MiB 字元；這不是 P2 的 CSV/XLSX 上傳入口或容量宣告。UUID 路徑、O_EXCL、fsync 先落檔，再提交 metadata；下載重新授權與 hash 核對。交易失敗留下的未引用 blob 不可下載，清理列入後續受控 GC。
- OpenAPI 在 `contracts/openapi.json`；`python scripts/export_openapi.py --check` 驗證 drift。錯誤包含 code/message/request_id/details；不回傳資料庫或機密錯誤。

`python -m app.migrate` 在單一 PostgreSQL 交易持 advisory lock，驗證已套用 SQL checksum；失敗全部回滾。此批沒有 destructive downgrade。復原測試以 pg_dump/pg_restore 寫入新的隔離 DB，回讀 revision 內容指紋並重套 migration；後續平台資料和 artifacts 一致性備份由完整 P1 復原入口驗收。

`make check` → `make test-p1`（unit + 真實 PostgreSQL integration/restore）→ `make build`。測試 DB 無 host port，採獨立 internal network 和 tmpfs，只含合成資料，結束移除測試容器／network。正式試用 volume 不用於測試。測試案例涵蓋管理員無成員權限、跨專案 ID/FK、不可變 trigger、ETag conflict、六個並行同鍵重送、同鍵異內容、兩個並行保存、撤權與下載完整性、migration checksum 和新 DB restore。

## 建置與安全修正（2026-10-28）

首次 Trivy 0.75.0 掃描：舊 API 基底 44 HIGH（無修補版本）、舊 Nginx 66 HIGH/CRITICAL 條目（皆有修補）、原 PostgreSQL 88 HIGH/CRITICAL 條目。掃描失敗保留在 `.state/evidence/p1-02-*-scan.json`，未當作通過。

改用固定 digest Python 3.12 Alpine；Nginx 官方 stable 1.30 系列加固定 `curl/libcurl=8.23.0-r0`、`brotli-libs=1.2.1-r0`；PostgreSQL 17 Alpine 的舊 Go `gosu` 改成固定 `su-exec=0.3-r0`，entrypoint 僅替換原降權命令，實際 fresh-init/migration/dump/restore 通過。三個成品映像重新掃描 HIGH/CRITICAL 均 0；沒有使用 ignore-unfixed 或 CVE exception。CI 在建置後執行相同嚴格掃描。

官方核對來源：[Nginx stable/legacy](https://nginx.org/en/download.html)、[PostgreSQL Docker image](https://hub.docker.com/_/postgres)、[Python Docker image](https://hub.docker.com/_/python)、[su-exec 直接降權執行語意](https://github.com/ncopa/su-exec)。digest 與 apk 精確版本在 Dockerfiles；掃描結果只涵蓋該次 DB 與 HIGH/CRITICAL 範圍，不代表未來或所有等級無弱點。

Compose API non-root、drop all capabilities、no-new-privileges；API/Web read-only rootfs；資源上限 PG 2 GiB、API 1 GiB、Web 256 MiB。preflight 預留新增 4 GiB 後仍需剩餘 3 GiB，磁碟仍需 20 GiB。全平台部署、登入與瀏覽器驗收尚待後續 P1 批次。
