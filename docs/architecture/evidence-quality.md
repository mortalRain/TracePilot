# Evidence quality and completeness

Jaeger selection examines eligible spans before ranking them. Each trace and the run keep their respective 50 and 500 Span limits. Ranking reserves root, target server, error and HTTP 5xx spans first, then balances duration and observed dependency edges. Truncation remains visible when the cap or a response budget excludes data.

The frozen Checkout Loki stream carries trace and span IDs, severity, detected level and OTLP flags. LogEvidence retains a validated byte for flags and a bounded severity enum with its source. Other candidate fields require evidence of stable structured labels and a safe value grammar. The log body, arbitrary attributes and user data never enter evidence or the model context. The log fingerprint uses safe fields.

Prometheus retains the scoped, catalogued queries and adds the verified Checkout RPC call count. Individual queries report EMPTY when the window or signal contents yield no series. Provider truncation, evidence counts, cross-signal coverage and context compression are exposed with the diagnostic report.
