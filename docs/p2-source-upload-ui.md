# P2 source upload UI checkpoint

Source/date/batch confirmation, incremental SHA256 in a dedicated module worker (pinned @noble/hashes 2.4.0), 512KiB chunk upload, pause/resume with original digest verification, parser receipt preview, protected original download and explicit active-version selection use real APIs. No automatic ETL dispatch. Hashing reads 1MiB slices; it does not depend on secure-context WebCrypto subtle.

Verified locally: frontend typecheck/build; isolated real PostgreSQL/API/parser browser acceptance at1280/390. A630019-byte UTF8 CSV with70000 rows was interrupted at second chunk, rejected a different resume file, resumed successfully, parsed and explicitly selected. Browser SHA256 matched Node crypto and downloaded original bytes matched the fixture. Existing session, source/job conflict, keyboard and S2 checks passed.

Evidence: .state/browser-etl-ai-ci-browser-1800699/result.json and upload-1280.png/upload-390.png. Initial failed run1792512 revealed partial chunk responses replaced full upload state; merging received_bytes fixes it. Cancel responses are also partial and now preserve identity.

Pending: real XLSX UI acceptance, reload resume/cancel/invalid-source UI cases, nonsecure LAN browser and maximum-size upload acceptance; fair parser/revocation and nonempty receipt/selection recovery; deterministic design/oracle/S3 and fullP2 gates. This is not fullP2 completion and does not deploy runtime or unlock S3–S7.

## Extended browser acceptance

CI29 succeeded for e6c5cc56f9723585c9415dc831343b0e9ae1219d before this batch. Real CSV expanded to140000 rows/1260019 bytes crossing1MiB hashing boundary, interrupted second chunk, page reload then history selection/resume, wrong-file rejection, preserved original SHA256/bytes. Invalid integer CSV cannot be selected; cancelled upload retains identity/status. Real XLSX Data sheet parsed2 rows and exact INT64 maximum9223372036854775807; explicit keyboard active-selection reaches source-ready only after required CSV/XLSX selected. Terminal parser states now clear stale waiting-progress text. Existing1280/390/session/conflict/S2 tests passed.

Evidence: .state/browser-etl-ai-ci-browser-1861071/result.json, xlsx-preview.png and upload-390.png; /tmp/etl-ai-upload-cases-final.log. Earlier1854219 passed cases but visual inspection identified stale waiting-progress text. Follow-up assertion checks it is absent after validation. HTTP LAN/max-size UI, fairness/revocation/receipt recovery and design/oracle/S3/fullP2 remain pending.
