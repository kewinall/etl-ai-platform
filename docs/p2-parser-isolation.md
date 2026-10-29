# P2 isolated parser boundary

Scope: trusted CSV/XLSX child process and supervisor. Durable parser dispatch, lost-worker reconciliation, persisted validation receipts, active batch source selection and UI remain subsequent work. No new runtime service/deployment or fullP2 acceptance in this batch.

## Enforced boundary

- Validated platform: Linux x86_64 on AISERVER; Landlock ABI10 observed. ABI<3 or unsupported architecture fails closed without parsing the source.
- Landlock grants read access to the single original file and trusted application/Python/zoneinfo runtime, write access only to the per-run scratch directory. Other files, including adjacent secrets, cannot be opened for reading. Original bytes cannot be overwritten by the child.
- seccomp validates the native syscall architecture, rejects x32, socket/network creation, new processes/exec, ptrace/process-memory access and io_uring. Child inherited descriptors are closed; no ETL_AI environment or database/model credentials are forwarded. The child rejects unexpected ETL_AI environment keys.
- Child address space1792MiB reserves space for its supervisor within the planned2GiB container budget; CPU900s, file8GiB, no core dump,64 descriptors. Supervisor enforces900s wall time, checks heartbeat every10s, and kills/reaps the child before scratch cleanup on timeout or lost heartbeat.
- XLSX shared-string index cap reserves64MiB within8GiB scratch for config/result/metadata. Config capped32MiB; response capped2MiB. Prefix preview has a conservative1MiB serialized-byte budget in addition to20-row default; all remaining rows still validate and preview_truncated explicitly indicates omitted rows.
- Source size and complete digest must equal the sealed upload. Result bindings are checked again by the supervisor. Errors expose codes/locators, not original cell values or child stderr.

These are complementary process/filesystem/syscall/resource controls for the fixed parser code. Deployment must retain non-root/read-only-container constraints. Kernel references: [Landlock](https://www.kernel.org/doc/html/latest/userspace-api/landlock.html), [seccomp filter](https://www.kernel.org/doc/html/latest/userspace-api/seccomp_filter.html), [Linux x86_64 syscall table](https://raw.githubusercontent.com/torvalds/linux/master/arch/x86/entry/syscalls/syscall_64.tbl).

## Verification

Real non-root child tests: exactCSV/decimal/NULL and XLSX/shared-string parsing, formula rejection, fullhash mismatch, forbidden-file read/original write, socket/fork/native syscall denial, memory bound, preview budget, timeout and lost-heartbeat kill/reap/cleanup. Existing source semantics regressions remain included. Latest fullunit76 passed; realPostgreSQL68/newDB+newblobvolume restore passed. Logs .state/evidence/p2-parser-boundary-{check,regression,final-unit}.log.

Capacity under1CPU/2GiB/no-network non-root container, using existing synthetic original files:

| Shape | Complete rows | Elapsed | Child peak RSS |
|---|---:|---:|---:|
|500,000,000-byte CSV|500,000|64.163s|68,908KiB|
|100,000,000-byte XLSX/100001 shared strings|100,000|3.905s|68,540KiB|

Both complete raw hashes matched prior fixtures; records .state/evidence/p2-isolated-csv.json and p2-isolated-xlsx.json. These prove the stated shapes, not every possible maximum-size file. Existing public HTTP upload/capacity/browser/restart acceptance remains pending.

## Next integration

Implement durable parser claim/fencing and explicit lost-worker reconciliation; infrastructure/isolation failure must not masquerade as successful data validation. Bind immutable validation receipts to upload bytes and contract revision. Add dedicated parser service/resource gates and update maintenance pause/backup/restore to include it before deployment. Select one validated active source version per source/business_date/batch and invalidate dependent grants when replaced. Continue P2 friendly input/design/oracle/S3 before P3.
