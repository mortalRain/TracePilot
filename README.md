# TracePilot

TracePilot is a local lab for investigating microservices using real telemetry from a synthetic OpenTelemetry Demo storefront. The Agent collects Jaeger traces, Prometheus metrics, and Loki logs, correlates the signals, and stores typed Evidence in PostgreSQL. The leased Worker runs one LangGraph workflow. A scoped DeepSeek integration generates and challenges hypotheses when enough evidence is available. Each report records its analysis status, with or without a confirmed root cause.

## Run locally

Use PowerShell 7, Git, and the Linux engine in Docker Desktop. Fetch the pinned OpenTelemetry Demo 3.1.0 checkout, then build the locked Agent image.

~~~powershell
./scripts/fetch-upstream.ps1
./scripts/tracepilot-compose.ps1 config -WithAgent
./scripts/tracepilot-compose.ps1 build -AgentOnly
./scripts/tracepilot-compose.ps1 up -WithAgent
./scripts/tracepilot-compose.ps1 stop -WithAgent
~~~

WithAgent selects 20 Demo and observability containers and four Agent containers. It checks available Windows memory, Engine memory, disk and reserved ports before startup. Stop leaves the six named data volumes in place. The AgentOnly mode supports explicit service targets for development and isolated database tests.

| Endpoint | Windows loopback |
|---|---|
| Agent Gateway | http://127.0.0.1:18081 |
| Storefront | http://127.0.0.1:18080 |
| Jaeger | http://127.0.0.1:16686 |
| Prometheus | http://127.0.0.1:19090 |

Check the Agent through GET /health/ready. Create an Investigation with POST /api/v1/investigations and submit its Run at POST /api/v1/investigations/{id}/runs with an Idempotency-Key. Read the report at GET /api/v1/runs/{id} and page through redacted records at GET /api/v1/runs/{id}/evidence. The three Evidence variants expose allowlisted trace fields, bounded metric samples, or structured log metadata and IDs.

## Model configuration

Set DEEPSEEK_API_KEY in the ignored infra/otel-demo/.env.tracepilot file for live analysis. Compose gives the value only to the Worker. The fixed endpoint is https://api.deepseek.com/chat/completions and the fixed API ID is deepseek-flash, currently served by DeepSeek-V4.1-Flash-1017. The Worker sends bounded redacted records and a classified symptom, with two calls maximum per Run. Use synthetic business data in the local lab.

## Verification

From apps/agent with Python 3.12 and the uv-locked developer dependencies, run Ruff, MyPy and pytest -m 'not postgres'. Build the test image with ./scripts/tracepilot-compose.ps1 test-build -AgentOnly. Run ./scripts/tracepilot-compose.ps1 test -AgentOnly while only Agent DB is running to exercise isolated schemas. Ordinary tests isolate model calls with HTTP mocks.

See the [version lock](infra/versions.lock.json), [Agent architecture](docs/architecture/agent-architecture.md), [telemetry adapters](docs/architecture/telemetry-adapters.md), [evidence correlation](docs/architecture/evidence-correlation.md), and [RCA workflow](docs/architecture/rca-workflow.md).
