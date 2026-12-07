# Prometheus metric catalog

Prometheus 3.13.1 exposes the following names. The fixed range query catalog groups by service_namespace and service_name as applicable. The expected project namespace is tracepilot.

| Input metric | Type and unit | Verified labels | Query |
|---|---|---|---|
| traces_span_metrics_calls_total | Counter, calls | service_namespace, service_name, span_kind, status_code | Grouped two-minute inbound server rate, error rate filtered to STATUS_CODE_ERROR, and grouped cumulative count |
| traces_span_metrics_duration_seconds_bucket | Classic histogram bucket counter, seconds bound | service_namespace, service_name, le, status_code | Two-minute bucket rates with histogram_quantile(0.95, ...) |
| traces_span_metrics_duration_seconds_sum | Classic histogram sum, seconds | service_namespace, service_name | Discovery only |
| traces_span_metrics_duration_seconds_count | Classic histogram count, observations | service_namespace, service_name | Discovery only |
| rpc_server_call_duration_seconds_count | Classic histogram count, observations | service_namespace, job=tracepilot/checkout, rpc_method, rpc_response_status_code | Grouped Checkout RPC count with a fixed service_name projection |
| jvm_class_count | Gauge, classes | service_namespace, job=tracepilot/ad | Grouped Ad JVM class count with a fixed service_name projection |
| postgresql_backends | Non-monotonic cumulative sum, backend processes | service_namespace, service_name=astronomy-db | Grouped backend process count |
| redis_clients_connected | Non-monotonic cumulative sum, clients | service_namespace, service_name=valkey-cart | Grouped connected Valkey clients |

Resource identity for the last two metrics is assigned in separate Collector pipelines for the fixed read-only PostgreSQL and Valkey receivers. Both service identity labels are promoted on OTLP ingestion. A rate query only evaluates after its two-minute range window fits inside the investigation. WP-01B-5's successful Checkout window was shorter than two minutes. It yielded the cumulative call count while the rate and quantile windows could not be evaluated. The first submission also preceded ingestion of its new span metrics. Prometheus has a 15-second scrape interval; application OTLP metrics and span-derived metrics arrive asynchronously and are not tied to that scrape interval. The RCA report records the status of each catalog query. An absent error series is EMPTY; the adapter no longer supplies a zero fallback. A finite cumulative count can still be returned in short windows. Matrix response values are required to be finite.

The server's metrics metadata API did not return metadata for these OTLP-ingested series in discovery. Metric types and units were obtained from fixed Collector metric declarations and confirmed against the exposed names and histogram structure.

- [Collector PostgreSQL receiver metadata](https://github.com/open-telemetry/opentelemetry-collector-contrib/blob/v0.159.0/receiver/postgresqlreceiver/metadata.yaml)
- [Collector Redis receiver metadata](https://github.com/open-telemetry/opentelemetry-collector-contrib/blob/v0.159.0/receiver/redisreceiver/metadata.yaml)
