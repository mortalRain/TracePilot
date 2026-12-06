# Telemetry query network

The WithAgent wrapper mode attaches Agent Worker, Jaeger, Prometheus, and Loki to the internal bridge tracepilot-agent-telemetry-query (10.211.215.0/24). The Worker keeps its Agent data network. Jaeger, Prometheus, and Loki keep their existing observability network. The API and Gateway retain their WP-01B-4R networks and the Gateway owns the loopback Agent endpoint.

| Service | Networks in WithAgent |
|---|---|
| Agent DB | agent-data |
| Agent API | agent-data, agent-gateway-backend |
| Agent Worker | agent-data, agent-telemetry-query |
| Agent Gateway | agent-gateway-backend, agent-ingress |
| Jaeger, Prometheus, Loki | observability, agent-telemetry-query |
| OTel Collector | default, observability |

The full runtime preserves the existing loopback Demo, Jaeger, and Prometheus bindings and the Agent Gateway binding. Loki is internal. The bridge is checked against Docker IPAM and Windows routes before enabling WithAgent.

Run the wrapper with WithAgent for config, explicit startup, or shutdown. Build the locked Agent application separately with AgentOnly. WithAgent selects the 24 approved service names, uses the Agent profile, checks host resources and ports before startup, and leaves named volumes in place on stop. AgentOnly keeps its separate backend-only model, so a Worker run in that mode reports unreachable telemetry sources.
