# Infrastructure contract

## Reproducibility and isolation

The wrapper fixes project `tracepilot`, loads the upstream env file before the local env file, and merges upstream `compose.yaml` before `compose.tracepilot.yaml`. Image references pin the verified linux/amd64 child manifest. The upstream env file defaults to `DEMO_VERSION=latest` and `IMAGE_VERSION=3.0.0`. The local env selects 3.1.0 and the wrapper strips conflicting inherited Compose and dotenv variables from the Docker child process. It exposes only the `agent` and `ui` profiles. The three retired upstream services are outside the supported closure. The legacy load generator has autostart disabled and browser weight zero as an additional safeguard.

The Demo, observability, Docker API, and Agent data networks use explicitly scoped names. Docker API and Agent data networks are internal. A future Agent egress network and query gateway are design boundaries. No Agent service is enrolled on any network in this package.

Envoy uses the verified Demo frontend-proxy image with a read-only replacement configuration and its native binary entrypoint. The only upstreams are the storefront, image provider, and OTLP Collector. The same-origin browser trace path accepts POST on `/otlp-http/v1/traces`, rewrites to `/v1/traces`, and denies the rest of the OTLP prefix. The proxy removes upstream header-triggered HTTP fault handling, denies control and tooling paths, and has no admin listener. The storefront's upstream browser feature-flag provider can receive a 404 and fall back to its defaults. Browser checkout, asset fetching, and relative OTLP URL behavior are deployment checks.

## Signals and retention

- OTLP gRPC 4317 and HTTP 4318 are internal. Traces go to Jaeger and the span metrics connector. Metrics go to Prometheus via OTLP HTTP on `/api/v1/otlp/v1/metrics`. The Prometheus scrape configuration adds Collector, Jaeger, and Loki self-metrics. Ad's SDK and separate custom JVM/application endpoint are collected. Valkey uses the Redis receiver and Astronomy DB uses the PostgreSQL receiver with the upstream monitoring role. Frontend HTTP health is measured internally.
- Prometheus applies underscore escaping with suffixes to OTLP names. The span metrics connector computes RED by service, span name, kind, and status, with an explicit duration histogram in seconds. The Prometheus receiver preserves the Ad metric units in OTLP according to its translation. Use rates and histogram queries with units from the received metrics. Resource promotion is limited to the service namespace, container name, and project label. Confirm actual names and units in WP-01B-3.
- Loki receives OTLP logs at `/otlp/v1/logs`. Structured metadata carries high-cardinality fields. Resource index labels are limited to service name and namespace. `emitRawPii` stays off. The Collector removes known sensitive attribute keys and masks common email, card number, and password/token shapes in string log bodies. Structured bodies are withheld. These rules do not cover every possible sensitive value. The Collector exports its own metrics by scrape and does not feed its own logs back into OTLP.
- Jaeger Badger targets 168h. Prometheus targets 72h and a 1GB TSDB blocks retention limit. Loki targets 72h through the Compactor, with filesystem TSDB, schema v13, and an effective UTC schema date of 2024-04-01. Online retention targets are independent of future redacted evidence exports.
- Jaeger's `/tmp` image volume is explicitly named and carries the Badger key and value directories. The image declares UID 10001. Loki declares UID 10001 and its Dockerfile copies `/loki` with UID/GID 10001. Verify write access to the actual named volumes on first deployment. A later ownership initialization may be needed on an existing or nonstandard volume.
- PG18 Demo data is mounted at `/var/lib/postgresql` with image PGDATA `/var/lib/postgresql/18/docker`. Its upstream bootstrap SQL stays read-only. The schema's stock `astronomy_user` and `monitoring_user` credentials are intentionally unchanged for synthetic lab data on the Demo network. PG17 Agent data mounts `/var/lib/postgresql/data` and initializes vector and pgcrypto in `tracepilot`. The future application uses the local `postgres` account. Grafana, Valkey, and the other backends have their own named volumes.

## Docker stats and future Agent access

The Docker socket appears only in the proxy. Its mounted read-only HAProxy template narrows the allowed API to GET/HEAD for ping, version, container list, ID-specific inspect/stats, and events. It does not expose archive or logs routes. The fixed Collector receiver starts a container event loop, so events remain allowed. INFO and mutation routes stay closed. The proxy uses root to open the root-owned socket and drops all capabilities. The Collector runs as UID/GID 10001 with a read-only root filesystem, no added capabilities, and no privilege escalation. The policy and socket permission on Docker Desktop require runtime checks.

Container listing, events, and inspect can still include other projects' metadata, including potentially sensitive configuration. This proxy is reserved for the trusted Collector. The fixed `docker_stats` receiver copies `com.docker.compose.project` to the `tracepilot.compose.project` resource attribute. The separate `metrics/docker` pipeline drops missing or different values before namespace decoration, batching, and export. No environment variable is mapped to metrics. This protects exported Docker metric samples under the Compose label contract. It does not authenticate arbitrary senders or provide tenant isolation on the shared Engine.

Future Agent query adapters allow only bounded, read-only queries to Jaeger, Prometheus, and Loki. The adapter validates time windows, result sizes, run IDs, and namespace. Models receive neither database credentials, arbitrary SQL, Docker API, flagd access, nor scenario truth. UI loopback bindings are for a trusted local operator. The Agent DB and observability backends use separate networks from Envoy. The Demo database shares the Demo network and has no Envoy route. Network reachability alone does not grant a read-only API.

## Resource limits

The [budget](../infra/resource-budget.json) comes from each rendered profile's service dependency closure. Its limits are configuration, not observed load. Ad has two CPUs for four upstream CPU workers and ordinary JVM traffic. Compare baseline CPU, throttling, and request timing before interpreting the saturation scenario. The 192 MiB optional UI adds to the active set. Keep it outside the future main combination and avoid concurrent heavy profiles, load tests, or benchmarks.

## Fixed-version implementation sources

- [OpenTelemetry Demo 3.1.0 Compose file](https://github.com/open-telemetry/opentelemetry-demo/blob/dedc0178918e260823323b8d95005a8cb924b007/compose.yaml)
- [Collector docker_stats receiver and resource labels](https://github.com/open-telemetry/opentelemetry-collector-contrib/blob/v0.159.0/receiver/dockerstatsreceiver/receiver.go)
- [Collector Docker client and event loop](https://github.com/open-telemetry/opentelemetry-collector-contrib/blob/v0.159.0/internal/docker/docker.go)
- [Collector filter syntax](https://github.com/open-telemetry/opentelemetry-collector-contrib/tree/v0.159.0/processor/filterprocessor)
- [OTLP JavaScript exporter resolves relative URLs against the browser location](https://github.com/open-telemetry/opentelemetry-js/blob/experimental/v0.222.0/experimental/packages/otlp-exporter-base/src/configuration/otlp-http-configuration.ts)
- [Socket proxy image entrypoint](https://github.com/Tecnativa/docker-socket-proxy/blob/1d2966298e83ca5253e1b95b54e9cf6d081855af/system_files/usr/local/bin/docker-entrypoint.sh)
- [Jaeger Badger example](https://github.com/jaegertracing/jaeger/blob/v2.19.0/cmd/jaeger/config-badger.yaml)
- [Prometheus OTLP API](https://github.com/prometheus/prometheus/blob/v3.13.1/web/api/v1/api.go)
- [Loki OTLP attribute options](https://github.com/grafana/loki/blob/v3.7.8/pkg/loghttp/push/otlp_config.go)
- [Loki image directory ownership](https://github.com/grafana/loki/blob/v3.7.8/cmd/loki/Dockerfile)

The independent upstream checkout preserves its license and copyright notices. The [Apache 2.0 text](third-party/Apache-2.0.txt) is included for the attributed OTel and Jaeger configuration adaptations.
