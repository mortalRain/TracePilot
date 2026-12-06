# Fixed telemetry adapters

The Worker uses one bounded httpx client with static Docker hosts, GET requests, redirects disabled, no environment proxy, and a five-second request deadline. Responses are read into a bounded two MiB buffer. Each source returns its own status, rejected-record count, and truncation flag. An unavailable source blocks the run and other valid sources remain eligible for persistence. If retrieved rows contain invalid entries, the outcome records the rejected count alongside any accepted entries.

| Adapter | Fixed HTTP contract | Boundaries |
|---|---|---|
| Jaeger 2.19.0 | GET /api/v3/trace-summaries and GET /api/v3/traces/{id} | Summary service and namespace filter, typed ID on detail requests, scope validation at each resource, 50 traces, 50 spans per trace, 500 spans per run, five concurrent detail requests |
| Prometheus 3.13.1 | GET /api/v1/query_range | Fixed catalog, scoped service label, at most 100 series and 300 points per series with dynamic step |
| Loki 3.7.8 | GET /loki/api/v1/query_range | Namespace and service selectors, descending query window, at most 200 records |

Jaeger uses the v0.9.0 OpenAPI from the IDL pinned by Jaeger v2.19.0. The fixed server accepts a JSON-encoded query.attributes parameter and returns top-level summaries. A detail response wraps OTLP resourceSpans in result. A full trace can span multiple project services. Every persisted Span needs a verified resource identity and falls inside the requested window. Parent Span IDs provide linkage between same-trace records. Operation names come from a finite allowlist.

Loki query results can carry metadata at stream or entry level. Only typed severity and hexadecimal trace or span identifiers are retained. The original body is discarded and does not contribute to the fingerprint.

- [Jaeger fixed OpenAPI](https://github.com/jaegertracing/jaeger-idl/blob/v0.9.0/swagger/api_v3/query_service.openapi.yaml)
- [Jaeger fixed query parser](https://github.com/jaegertracing/jaeger/blob/v2.19.0/cmd/jaeger/internal/extension/jaegerquery/internal/apiv3/query_parser.go)
- [Prometheus 3.13 HTTP API](https://prometheus.io/docs/prometheus/3.13/querying/api/)
- [Loki v3.7.8 handlers](https://github.com/grafana/loki/blob/v3.7.8/pkg/querier/http.go)
