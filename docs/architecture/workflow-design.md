# Durable orchestration

Run creation binds the SHA-256 idempotency-key digest to one investigation and a canonical request digest. PostgreSQL enforces uniqueness. Matching replays preserve the original run and correlation ID. A changed body with the same key returns HTTP 409.

The Worker claims an eligible row with FOR UPDATE SKIP LOCKED and assigns a new lease token using the database clock. Each attempt increments the counter. The single-worker loop polls every second. The lease lasts 60 seconds, receives a heartbeat every 15 seconds and allows three attempts. Recovery requeues expired attempts or marks the run FAILED when the limit is reached. Graph work may be replayed after a crash. Database state and event writes require the active lease; stale workers cannot publish a result.

One StateGraph runs scope validation, deterministic planning, evidence collection, normalization, correlation and evidence summary, followed by result persistence. Each stage appends start and completion events. The persist stage writes completion, result and terminal event in the same transaction. The per-run event counter increments under the locked run row and provides a stable pagination cursor.

Fixture integration covers trace IDs and one-minute service/time correlation windows. The normal provider returns a typed unavailable outcome, and the graph publishes a BLOCKED report with a safe capability code.
