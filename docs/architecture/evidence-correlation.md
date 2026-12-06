# Evidence persistence and correlation

The Evidence API returns a union discriminated by evidence_type with trace, metrics, and logs variants. A report references the stored evidence ID and fingerprint. The evidence endpoint supports a monotonic sequence cursor and a real source filter.

Trace ID association connects logs with spans that share a valid identifier. Service-time association groups different signals within fixed 60-second windows for the same service. Metric sample timestamps participate in the window. Each group holds evidence IDs and can be reconstructed with the evidence endpoint. The association is an observation. Analysis remains ANALYSIS_NOT_IMPLEMENTED.

The Worker locks the leased Run before inserting evidence and rechecks lease expiry before writing the report, terminal status, and terminal event. PostgreSQL commits or rolls back the whole unit. The sequence and fingerprint are unique per Run. Higher-level correlation and report data contain evidence references with no raw bodies.

A log fingerprint is derived from its scoped service, event timestamp, bounded severity, and available trace or span IDs. Two logs with identical safe values can deduplicate even if their original bodies differ. Historical reports remain readable and historical Runs have an empty evidence page unless they have records from the added table.
