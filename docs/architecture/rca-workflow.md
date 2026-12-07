# Evidence-driven analysis workflow

One LangGraph StateGraph collects, normalizes and correlates the three signals, then builds a bounded model context, generates up to three ranked proposals, challenges each rank, validates the result and publishes a diagnostic report. Generation and challenge are separate JSON requests. Either may use the one remaining call for a transient error or invalid contract. The PostgreSQL reservation occurs before the outbound request and counts across Worker lease expiry. A crash or ambiguous request consumes the reservation.

Python selects scoped, typed records and serializes observed span structure, metric summaries, log metadata, dependency links and correlation candidates. A category derived from the symptom gives limited context while the original symptom stays local. Provider statuses, rejection counts and truncation flags accompany the run window and correlation count. Source truncation and model context clipping prevent formal root-cause confirmation.

Python checks ranks, confidence range, supporting and contradictory references, current Run scope, and challenge consistency. Formal confirmation additionally requires complete coverage, a typed error log linked to the same erroneous span and service by Trace and Span IDs, a target service or observed trace dependency, a mechanism, and no outstanding contradictions or evidence gaps. The validator preserves gaps and contradictory references raised during either phase. Service-time groups label associations. Confidence reflects uncalibrated model self-assessment.

Evidence, report, terminal Run state and terminal event retain the existing single lease-fenced transaction. Model failure has an analysis status and preserves evidence. The additional migration adds one bounded counter to the existing runs table. Historical reports default to their previously recorded analysis state. Model usage fields include token counts, latency, request identifier, attempt count and completed phases. Usage completeness is false when a reclaimed call or transport failure leaves provider usage unknown.

- [DeepSeek JSON Output](https://api-docs.deepseek.com/guides/json_mode/)
- [DeepSeek thinking controls](https://api-docs.deepseek.com/guides/thinking_mode/)
- [DeepSeek Flash model alias](https://api-docs.deepseek.com/)
