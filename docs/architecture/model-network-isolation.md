# Worker model egress

WithAgent attaches only Agent Worker to the dedicated tracepilot-agent-model-egress bridge on 10.211.216.0/24 after IPAM and Windows route verification. The bridge is non-internal and publishes no host ports. Gateway priority gives the Worker a default route. Agent data and telemetry query remain separate internal bridges. Agent API, Agent DB, and Gateway retain their existing network memberships.

Only the Worker service receives the model credential from the ignored local environment file. Wrapper JSON hides the model key value. The HTTP client uses a fixed HTTPS endpoint, TLS certificate validation, a 60-second wall-clock deadline and bounded input and response sizes. It has no tools, redirects, environment proxies, or request-configurable model or endpoint. The dedicated bridge gives the Worker outbound connectivity. The application fixes the model destination.
