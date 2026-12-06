# Agent Gateway network topology

| Service | Networks | Host port |
|---|---|---|
| Agent DB | agent-data | None |
| Agent Worker | agent-data | None |
| Agent API | agent-data, agent-gateway-backend | None |
| Agent Gateway | agent-gateway-backend, agent-ingress | 127.0.0.1:18081 |

Both data and backend networks are internal. The ingress bridge has one member, the Gateway, and disables IP masquerading as an outbound defense. This setting does not prove absolute egress denial. No Agent service joins Demo, observability, or another project's networks.

The unprivileged Nginx image is pinned in the Gateway image lock. Nginx matches exact health paths and the API prefix and forwards them to the fixed agent-api service on port 8080. Unknown hosts and paths receive 404. Request bodies are bounded to 16 KiB. Nginx has no access log or proxy cache. After recreating the API container, use the Agent-only wrapper to stop and start the Gateway so that Nginx resolves the API's current address. A running Gateway keeps the address it resolved at startup.

Pull the locked Gateway image with the Agent-only wrapper and select agent-gateway explicitly on startup and shutdown. Host health checks and API requests use 127.0.0.1:18081. The resource caps sum to 1088 MiB.
