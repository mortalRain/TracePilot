# Agent data contracts

| Contract | Invariants |
|---|---|
| Investigation | TracePilot project scope comes from the server. Target is in the fixed project service catalog. The symptom is valid database text with a maximum of 2000 characters. The effective status follows the latest run. |
| TimeRange | Timezone-aware inputs normalize to UTC. The default is 30 minutes. End must follow start and the range cannot exceed six hours. |
| RunContext | Run and investigation identity, project, service, window, bounded query budget, correlation ID, graph version. |
| Evidence | A structured item carries a source, signal, observation time, service, bounded trace/span identifiers, fingerprint, and allowlisted numeric attributes. Raw log bodies are outside the contract. |
| EvidenceRef | Evidence identity, source and a short safe reference. Reports store references and summary counts. |
| Hypothesis | Candidate, supported, rejected or inconclusive, with support and contradiction references. |
| Finding | Severity, confidence and evidence references. A root-cause finding requires supporting evidence. |
| DiagnosticReport | Context, final execution status, evidence counts and references, correlations, findings, hypotheses and error codes. Analysis status remains ANALYSIS_NOT_IMPLEMENTED. |

The initial budget is 50 traces, 200 log entries and 100 metric series per run. Fixture observations are identified by source fixture. Runtime service.namespace mapping is reserved for WP-01B-5.
