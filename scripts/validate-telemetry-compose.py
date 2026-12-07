"""Validate the WithAgent model and emit only sanitized topology and limits."""

import json
import sys
from pathlib import Path

BUDGET = Path(__file__).resolve().parents[1] / "infra/resource-budget.json"
QUERY_MEMBERS = {"agent-worker", "jaeger", "prometheus", "loki"}
AGENT_NETWORKS = {
    "agent-db": {"agent-data"},
    "agent-api": {"agent-data", "agent-gateway-backend"},
    "agent-worker": {"agent-data", "agent-telemetry-query", "agent-model-egress"},
    "agent-gateway": {"agent-gateway-backend", "agent-ingress"},
}


def validate(model):
    budget = json.loads(BUDGET.read_text())
    services = model["services"]
    assert model["name"] == "tracepilot" and len(services) == 24
    assert set(services) == set(budget["services"]) - {"grafana"}
    networks = {name: set(service["networks"]) for name, service in services.items()}
    assert {name for name, nets in networks.items() if "agent-telemetry-query" in nets} == QUERY_MEMBERS
    assert all(networks[name] == expected for name, expected in AGENT_NETWORKS.items())
    assert all(networks[name] == {"observability", "agent-telemetry-query"} for name in QUERY_MEMBERS - {"agent-worker"})
    assert networks["otel-collector"] == {"default", "observability"}
    query = model["networks"]["agent-telemetry-query"]
    assert query == {"name": "tracepilot-agent-telemetry-query", "driver": "bridge", "internal": True,
                     "ipam": {"config": [{"subnet": "10.211.215.0/24"}]}}
    egress = model["networks"]["agent-model-egress"]
    assert egress["name"] == "tracepilot-agent-model-egress" and egress["driver"] == "bridge"
    assert not egress.get("internal") and egress["ipam"]["config"] == [{"subnet": "10.211.216.0/24"}]
    assert model["networks"]["agent-data"]["internal"] is True
    assert {name for name, nets in networks.items() if "agent-model-egress" in nets} == {"agent-worker"}
    assert services["agent-worker"]["networks"]["agent-model-egress"]["gw_priority"] == 1
    assert {name for name, spec in services.items() if "DEEPSEEK_API_KEY" in spec.get("environment", {})} == {"agent-worker"}
    assert services["agent-worker"]["environment"]["DEEPSEEK_API_KEY"] == "[redacted]"
    expected_ports = {"frontend-proxy": 18080, "agent-gateway": 18081, "jaeger": 16686, "prometheus": 19090}
    bindings = {}
    caps = {}
    for name, service in services.items():
        if service.get("ports"):
            ports = service["ports"]
            assert len(ports) == 1
            assert ports[0]["host_ip"] == "127.0.0.1" and ports[0]["protocol"] == "tcp"
            bindings[name] = int(ports[0]["published"])
        assert not set(service.get("profiles", ())) - {"agent"}
        assert set(service.get("depends_on", ())) <= services.keys()
        assert not service.get("privileged") and not service.get("network_mode")
        for mount in service.get("volumes", ()):
            assert "docker.sock" not in mount.get("source", "") and "docker.sock" not in mount["target"]
        caps[name] = int(service["deploy"]["resources"]["limits"]["memory"]) // 2**20
        assert caps[name] == budget["services"][name]
    assert bindings == expected_ports and sum(caps.values()) == budget["totals"]["fullRuntime"] == 5140
    assert budget["engineAvailableMiB"] - sum(caps.values()) == budget["fullRuntimeHeadroomMiB"] == 783
    print(json.dumps({"result": "PASS", "queryNetwork": query, "modelEgressNetwork": egress, "credentialScope": ["agent-worker"], "memberships": {
        name: sorted(values) for name, values in networks.items()}, "loopbackPorts": bindings,
        "memoryMiB": caps, "totalMiB": sum(caps.values())}, indent=2))


if __name__ == "__main__":
    validate(json.load(sys.stdin))
