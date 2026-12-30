# GitHub CI for the public trial

Use a pull request targeting main. Pushes to main and ci/** also run the checks. Standard GitHub-hosted ubuntu-24.04 only. No self-hosted runner, repository secrets, image publication, deployment or live data. Hosted jobs use read-only repository access. A pull request tests its merge SHA. Record the PR head separately and verify main again after merge.

Require etl-ci-required on main after the first successful run. The gate needs all five jobs, including the PostgreSQL integration and recovery drill, the five local image builds, isolation tests and HIGH/CRITICAL Trivy scan. The four pre-existing offline P4 regression scripts are synthetic. No P4 implementation is resumed.

The pinned P0 Hop worker is not distributed by this repository. The three Docker probes for that image remain independent lab prerequisites (test_p4_hop_sandbox.py, test_p4_real_hop.py, test_p4_tempdb_isolation.py). A green hosted check does not certify Hop, Vertica, private backup recovery or deployment. Historical GitLab evidence remains historical. Keep P4–P7 paused. Never publish private logs or secrets in issues and PRs.
