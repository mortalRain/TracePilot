# TracePilot Agent architecture

The FastAPI process creates investigations and submits durable runs. The Worker consumes the PostgreSQL queue and invokes one LangGraph StateGraph per attempt. The normal Worker constructs UnavailableTelemetryProvider and completes the durable run as BLOCKED with TELEMETRY_ADAPTER_UNAVAILABLE. FixtureTelemetryProvider lives in the test suite and is absent from the runtime image.

The Agent DB is the existing PostgreSQL 17 service with the vector extension and the postgres account. Alembic owns the durable schema. The API migrates the database before opening its port, and Worker startup depends on API readiness. No separate database server, queue service, model integration, or telemetry adapter is introduced.

Agent DB, API, and Worker share the internal tracepilot-agent-data network. Only the API and Gateway share the separate internal backend network. Only the Gateway joins the ingress bridge and publishes port 18081 on 127.0.0.1. See [Agent Gateway network topology](network-topology.md) for the full network and routing contract.

Use the explicit Agent wrapper targets from the TracePilot checkout.

~~~powershell
./scripts/tracepilot-compose.ps1 config -AgentOnly
./scripts/tracepilot-compose.ps1 build -AgentOnly
./scripts/tracepilot-compose.ps1 pull -AgentOnly -AgentService agent-db
./scripts/tracepilot-compose.ps1 pull -AgentOnly -AgentService agent-gateway
./scripts/tracepilot-compose.ps1 up -AgentOnly -AgentService agent-db
./scripts/tracepilot-compose.ps1 up -AgentOnly -AgentService agent-api
./scripts/tracepilot-compose.ps1 up -AgentOnly -AgentService agent-gateway
./scripts/tracepilot-compose.ps1 up -AgentOnly -AgentService agent-worker
./scripts/tracepilot-compose.ps1 stop -AgentOnly -AgentService agent-worker
./scripts/tracepilot-compose.ps1 stop -AgentOnly -AgentService agent-gateway
./scripts/tracepilot-compose.ps1 stop -AgentOnly -AgentService agent-api
./scripts/tracepilot-compose.ps1 stop -AgentOnly -AgentService agent-db
~~~

For the PostgreSQL suite, select test-build and test with -AgentOnly while only the Agent DB is running. The one-off API test service publishes no port. Each test migrates a newly generated schema and cleans up only that exact schema on success. A failing test retains its schema for diagnosis.
