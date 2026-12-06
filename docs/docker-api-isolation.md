# Docker API isolation decision

**Status** `DISABLED_PENDING_PROJECT_SCOPED_API`

Collector Contrib v0.159.0 initially lists running containers, inspects them by ID, and collects stats by ID. Its event subscription specifies container type, a lifecycle event allowlist, and a since cursor. Events can trigger additional inspection. The WP-01B-2 Collector filter runs after those calls and cannot constrain what the receiver reads. The baseline proxy matches methods and paths without validating or narrowing project ownership.

The bounded feasibility review evaluated protecting list and events in the existing HAProxy path allowlist, while preserving request semantics. The Engine filters argument is URL-encoded JSON, with distinct predicates and an event cursor. A reliable ingress must parse and canonicalize it, reject ambiguous input, force the project label, preserve the recognized predicates and cursor, and mediate the ID-based calls or explicitly accept their residual risk. The current proxy could do literal rewriting but provides no tested structured parser or ID ownership contract. The fixed images contain no dedicated project-scoped API. This phase therefore uses the prescribed fail-closed fallback. No proxy deployment or isolation API test was run.

The default stack removes the proxy service, socket bind, Docker API network, Docker Stats receiver, metrics pipeline, and Prometheus Docker resource attribute promotions. Collector remains non-root with a read-only filesystem. The original proxy template and image lock are retained as reference and are outside the runnable Compose model. Container-level Docker Metrics are `NOT_RUN`. Scoped operator measurements via the Docker CLI are separate acceptance evidence.

A future proxy must still document the risk that a trusted Collector using known IDs may be able to perform inspect/stats on non-project resources if those paths are left without ownership checks. Shared-engine protections must be verified before the receiver is enabled again.

[Fixed Docker client implementation](https://github.com/open-telemetry/opentelemetry-collector-contrib/blob/v0.159.0/internal/docker/docker.go) · [Fixed receiver implementation](https://github.com/open-telemetry/opentelemetry-collector-contrib/blob/v0.159.0/receiver/dockerstatsreceiver/receiver.go)
