"""Verify the Agent-only dependency closure from a Compose JSON stream."""
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
GATEWAY = ROOT / "infra/agent-gateway"
EXPECTED_NETWORKS = {
    "agent-api": {"agent-data", "agent-gateway-backend"},
    "agent-gateway": {"agent-ingress", "agent-gateway-backend"},
    "agent-db": {"agent-data"},
    "agent-worker": {"agent-data"},
}
MEMORY_MIB = {"agent-api": 512, "agent-db": 384, "agent-worker": 128, "agent-gateway": 64}


def validate(model):
    assert model["name"] == "tracepilot"
    assert {name for name in model["services"] if name.startswith("agent-")} == EXPECTED_NETWORKS.keys()
    summary = {}
    all_mappings = []
    for name, networks in EXPECTED_NETWORKS.items():
        spec = model["services"][name]
        assert spec["container_name"] == f"tracepilot-{name}"
        assert set(spec["networks"]) == networks
        dependencies = set(spec.get("depends_on", {}))
        assert dependencies <= EXPECTED_NETWORKS.keys()
        for key in ("privileged", "network_mode", "pid", "ipc", "devices", "cap_add", "volumes_from"):
            assert not spec.get(key)
        mounts = spec.get("volumes", [])
        assert all("docker.sock" not in m.get("source", "") and "docker.sock" not in m["target"] for m in mounts)
        limits = spec["deploy"]["resources"]["limits"]
        assert int(limits["memory"]) == MEMORY_MIB[name] * 1024**2
        assert float(limits["cpus"]) > 0 and int(limits["pids"]) > 0
        ports = spec.get("ports", [])
        all_mappings.extend((name, p["host_ip"], int(p["published"]), p["target"], p["protocol"]) for p in ports)
        if name != "agent-db":
            assert spec["user"] not in {"", "root", "0", "0:0"} and spec["read_only"]
            assert spec["cap_drop"] == ["ALL"] and "no-new-privileges:true" in spec["security_opt"]
        if name == "agent-gateway":
            identity = json.loads((GATEWAY / "image.lock.json").read_text())
            assert spec["image"] == identity["reference"] and spec["platform"] == "linux/amd64"
            assert spec["user"] == "101:101" and int(limits["pids"]) == 32 and spec["tmpfs"]
            assert not spec.get("environment") and not spec.get("env_file")
            assert len(mounts) == 1 and mounts[0]["type"] == "bind" and mounts[0]["read_only"]
            assert Path(mounts[0]["source"]).resolve() == GATEWAY / "nginx.conf"
            assert mounts[0]["target"] == "/etc/nginx/nginx.conf"
            assert spec["depends_on"]["agent-api"]["condition"] == "service_healthy"
            assert spec["logging"]["options"] == {"max-size": "5m", "max-file": "2"}
        assert spec["healthcheck"]["test"]
        summary[name] = {"networks": sorted(networks), "memoryMiB": MEMORY_MIB[name],
                         "dependencies": sorted(dependencies), "ports": ports}
    assert all_mappings == [("agent-gateway", "127.0.0.1", 18081, 8080, "tcp")]
    for name, internal, octet in (("agent-data", True, 212), ("agent-gateway-backend", True, 213),
                                  ("agent-ingress", False, 214)):
        net = model["networks"][name]
        assert net["name"] == "tracepilot-" + name and not net.get("external")
        assert bool(net.get("internal")) is internal
        assert net["ipam"]["config"][0]["subnet"] == f"10.211.{octet}.0/24"
    ingress = model["networks"]["agent-ingress"]
    assert ingress["driver"] == "bridge" and ingress["driver_opts"] == {
        "com.docker.network.bridge.host_binding_ipv4": "127.0.0.1",
        "com.docker.network.bridge.enable_ip_masquerade": "false",
    }
    config = (GATEWAY / "nginx.conf").read_text()
    assert re.findall(r"\bproxy_pass ([^;]+);", config) == [
        "http://agent-api:8080/health/live", "http://agent-api:8080/health/ready",
        "http://agent-api:8080/api/v1/",
    ]
    assert re.findall(r"location ([^{]+?)\s*\{", config) == [
        "= /health/live", "= /health/ready", "= /api/v1", "/api/v1/", "/",
    ]
    assert not re.search(r"\b(?:resolver|stream|include|log_format|proxy_cache_path)\b|\$", config)
    for directive in ("proxy_set_header Host agent-api;", "access_log off;", "proxy_cache off;",
                      "error_log /dev/null crit;", 'proxy_set_header Upgrade "";',
                      'proxy_set_header Authorization "";', 'proxy_set_header Proxy-Authorization "";',
                      'proxy_set_header Cookie "";', "return 404;",
                      "client_max_body_size 16k;"):
        assert directive in config
    print(json.dumps({"result": "PASS", "totalMemoryMiB": sum(MEMORY_MIB.values()),
                      "services": summary, "networks": {
                          name: model["networks"][name] for name in
                          ("agent-data", "agent-gateway-backend", "agent-ingress")}}, indent=2))


if __name__ == "__main__":
    validate(json.load(sys.stdin))
