# TracePilot

TracePilot is a local lab for investigating microservice incidents, correlating evidence, and verifying remediation against real telemetry from synthetic workloads. WP-01B-2 provides the infrastructure configuration and static checks. The Agent, scenario controller, workload runner, query adapters, and model integration are future work.

## Reproduce the static checks

Use PowerShell 7, Git, Docker Compose with `!reset` and `!override` support, and an existing Python 3 environment with PyYAML. From the checkout:

```powershell
./scripts/fetch-upstream.ps1
./scripts/validate-static.ps1
```

The fetch script verifies the clean OpenTelemetry Demo 3.1.0 checkout against the [version lock](infra/versions.lock.json). It creates the ignored `infra/otel-demo/.env.tracepilot` with three independently generated passwords when absent. The [env example](infra/otel-demo/.env.tracepilot.example) contains placeholders. Raw merged Compose JSON contains credentials and stays in the ignored `.verify/wp-01b-2/` directory.

## Start and stop after deployment is authorized

The following commands are for a later work package. Start with the default stack. Add `-Profile agent` to include the Agent database or `-Profile ui` to include Grafana. Pass the same enabled profiles to `stop` and preserve the named volumes.

```powershell
./scripts/tracepilot-compose.ps1 up
./scripts/tracepilot-compose.ps1 stop

./scripts/tracepilot-compose.ps1 up -Profile agent
./scripts/tracepilot-compose.ps1 stop -Profile agent
```

| Local UI | Address |
|---|---|
| Storefront | `http://127.0.0.1:18080` |
| Jaeger | `http://127.0.0.1:16686` |
| Prometheus | `http://127.0.0.1:19090` |
| Grafana (`ui`) | `http://127.0.0.1:13000` |

Use synthetic data only. The shared Docker Engine is a trust boundary with access to other workloads. The Docker proxy limits methods and paths, and the Collector filters Docker metrics before export. See [infrastructure](docs/infrastructure.md), the [scenario contract](docs/scenario-contract.md), and the [static acceptance report](docs/acceptance/WP-01B-2.md).
