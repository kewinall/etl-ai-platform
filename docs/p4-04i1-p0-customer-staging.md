# P4-04i1 P0 customer CSV/XLSX bound staging

This batch pins the original P0 customer CSV and XLSX bytes by SHA256. The
five source rows pass through the existing fixed Hop 2.12 source, FILTER and
AGGREGATE components. Only ACTIVE rows with non-NULL customer IDs count.
The bound candidate has one Run-specific staging destination and no final
write permission.

`make test-hop-staging` executes each bound HPL in a networkless Hop container
against a fresh isolated H2 database. It checks the actual Hop source count
is five, output/staging count is two, and independent SQL readback contains
exactly 北區 1 and 南區 2. A false 北區 2 result is rejected. Existing
CSV/XLSX and invalid-type cases remain in the same test entrypoint. Unit tests
also reject changed original bytes and target metadata; the XLSX dimension
gate remains covered by `test_p4_staging_bind.py`.

This proves the P0 T02 source and transform oracle at the P4 bound staging
boundary. It is not yet an approved API Run, physical Vertica staging, final
publication or platform-level T02 completion. Next, create the same candidate
through S1–S4 and bind it to a consumed Run, then provision typed Vertica
staging and a dedicated independent verifier before publishing any final data.
The live trial queue stays paused.
