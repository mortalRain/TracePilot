"""Validate the rendered Compose models and component configuration."""
import json
import re
import subprocess
import sys
from pathlib import Path

import yaml


ROOT = Path(sys.argv[1]).resolve()
EVIDENCE = ROOT / ".verify/wp-01b-2"
UPSTREAM = ROOT / "infra/otel-demo/upstream"
DEMO = set("ad cart checkout currency email frontend frontend-proxy image-provider payment product-catalog quote recommendation shipping flagd astronomy-db valkey-cart otel-collector".split())
CORE = DEMO | {"jaeger", "prometheus", "loki", "docker-socket-proxy"}
MODELS = {"default": CORE, "agent": CORE | {"agent-db"}, "ui": CORE | {"grafana"}, "agent_ui": CORE | {"agent-db", "grafana"}}
PORTS = {
    "frontend-proxy": ("TRACEPILOT_DEMO_PORT", 8080), "jaeger": ("TRACEPILOT_JAEGER_PORT", 16686),
    "prometheus": ("TRACEPILOT_PROMETHEUS_PORT", 9090), "grafana": ("TRACEPILOT_GRAFANA_PORT", 3000),
}
NETWORKS = {
    "docker-socket-proxy": {"docker-api"}, "otel-collector": {"default", "observability", "docker-api"},
    "agent-db": {"agent-data"}, **dict.fromkeys(("jaeger", "loki", "prometheus", "grafana"), {"observability"}),
}
MOUNTS = {
    "product-catalog": {"/otel-config.yml": "infra/otel-demo/upstream/otel-config.yml"},
    "flagd": {"/etc/flagd": "infra/otel-demo/upstream/src/flagd"},
    "astronomy-db": {"/docker-entrypoint-initdb.d/init.sql": "infra/otel-demo/upstream/src/postgresql/init.sql"},
    "agent-db": {"/docker-entrypoint-initdb.d/001_extensions.sql": "infra/database/init/001_extensions.sql"},
    "frontend-proxy": {"/etc/tracepilot/envoy.yaml": "infra/observability/envoy.yaml"},
    "otel-collector": {"/etc/otelcol-config.yml": "infra/collector/otelcol-config.yaml"},
    "docker-socket-proxy": {
        "/var/run/docker.sock": "/var/run/docker.sock",
        "/usr/local/etc/haproxy/haproxy.cfg.template": "infra/collector/docker-socket-proxy.cfg",
    },
    "jaeger": {"/etc/jaeger/tracepilot.yaml": "infra/observability/jaeger.yaml"},
    "loki": {"/etc/loki/tracepilot.yaml": "infra/observability/loki.yaml"},
    "prometheus": {"/etc/prometheus/prometheus.yml": "infra/observability/prometheus.yml"},
    "grafana": {"/etc/grafana/provisioning/datasources/tracepilot.yaml":
                "infra/observability/grafana/provisioning/datasources/datasources.yaml"},
}
PERSISTENCE = {
    "astronomy-db": ("/var/lib/postgresql", "demo_pg"), "agent-db": ("/var/lib/postgresql/data", "agent_pg"),
    "valkey-cart": ("/data", "valkey"), "jaeger": ("/tmp", "jaeger"), "loki": ("/loki", "loki"),
    "prometheus": ("/prometheus", "prometheus"), "grafana": ("/var/lib/grafana", "grafana"),
}
MIB = 1024 ** 2
DIGEST = re.compile(r"sha256:[a-f0-9]{64}")


def require(condition, detail):
    if not condition:
        raise ValueError(detail)


def read(path):
    return (ROOT / path).read_text(encoding="utf-8-sig")


def git(*args, cwd=ROOT):
    return subprocess.check_output(["git", *args], cwd=cwd)


def verify_lock(lock):
    upstream = lock["upstream"]
    for revision in ("HEAD", upstream["tag"] + "^{commit}"):
        require(git("rev-parse", revision, cwd=UPSTREAM).decode().strip() == upstream["commit"], "G01 source revision")
    require(git("remote", "get-url", "origin", cwd=UPSTREAM).decode().strip() == upstream["repository"], "G01 upstream origin")
    require(not git("status", "--porcelain", "--untracked-files=all", cwd=UPSTREAM), "G01 dirty upstream")
    for path, sha in upstream["blobs"].items():
        require(git("rev-parse", f"HEAD:{path}", cwd=UPSTREAM).decode().strip() == sha, f"G01 blob {path}")
    for service, image in lock["images"].items():
        require(image["status"] == "VERIFIED" and image["platform"] == "linux/amd64"
                and DIGEST.fullmatch(image["manifestDigest"]) and DIGEST.fullmatch(image["amd64Digest"])
                and image["reference"] == f"{image['tag']}@{image['amd64Digest']}"
                and re.search(r":[A-Za-z0-9][A-Za-z0-9._-]*$", image["tag"])
                and not image["tag"].lower().endswith(":latest"), f"G01 image lock {service}")


def verify_service(name, spec, volumes, image, env):
    require(spec["image"] == image["reference"] and spec["platform"] == "linux/amd64"
            and not spec.get("build"), f"G01/G02 image/build {name}")
    require(not any(value is None or '\u0024{' in str(value) for value in spec.get("environment", {}).values()),
            f"G02 unresolved environment {name}")
    require(spec["container_name"] == "tracepilot-" + name and spec["restart"] == "unless-stopped"
            and set(spec["networks"]) == NETWORKS.get(name, {"default"}), f"G03 service identity/network {name}")
    forbidden = "network_mode pid ipc privileged cap_add devices volumes_from extra_hosts external_links".split()
    require(not any(spec.get(key) for key in forbidden), f"G03 host integration {name}")
    ports = [(p.get("host_ip"), int(p["published"]), p["target"], p["protocol"]) for p in spec.get("ports", [])]
    expected_ports = []
    if name in PORTS:
        key, target = PORTS[name]
        expected_ports.append(("127.0.0.1", int(env[key]), target, "tcp"))
    require(ports == expected_ports, f"G03 ports {name}")
    binds, named = {}, {}
    for mount in spec.get("volumes", []):
        source, target = mount["source"], mount["target"]
        if mount["type"] == "bind":
            require(mount.get("read_only"), f"G03 writable bind {name}")
            if target == "/var/run/docker.sock" and source == target:
                binds[target] = source
            else:
                path = Path(source).resolve()
                require(path.exists() and path.is_relative_to(ROOT), f"G03 unresolved bind {name}")
                binds[target] = path.relative_to(ROOT).as_posix()
        else:
            require(mount["type"] == "volume" and source in volumes, f"G03 unnamed volume {name}")
            named[target] = source
    require(binds == MOUNTS.get(name, {}), f"G03 bind allowlist {name}")
    require(named == (dict([PERSISTENCE[name]]) if name in PERSISTENCE else {})
            and set(image["imageVolumes"]) <= named.keys(), f"G03 volume allowlist {name}")
    limits = spec["deploy"]["resources"]["limits"]
    limit = int(limits["memory"])
    require(limit > 0 and limit % MIB == 0 and float(limits["cpus"]) > 0 and int(limits["pids"]) > 0
            and int(spec.get("mem_limit", limit)) == limit, f"G08 resource limits {name}")
    return limit // MIB


def verify_model(name, model, lock, env):
    services, networks, volumes = (model[key] for key in ("services", "networks", "volumes"))
    require(model["name"] == "tracepilot" and set(services) == MODELS[name], f"G02/G03 service closure {name}")
    network_names = {"default": "demo", "observability": "observability", "docker-api": "docker-api"}
    if "agent-db" in services:
        network_names["agent-data"] = "agent-data"
    require(set(networks) == set(network_names), f"G03 networks {name}")
    for key, network in networks.items():
        require(network["name"] == "tracepilot-" + network_names[key] and not network.get("external")
                and bool(network.get("internal")) == (key in {"docker-api", "agent-data"}), f"G03 network {key}")
    for key, volume in volumes.items():
        require(volume["name"] == "tracepilot_" + key and not volume.get("external")
                and not volume.get("driver_opts"), f"G03 volume {key}")
    dependencies, caps = {}, {}
    for service, spec in services.items():
        dependencies[service] = sorted(spec.get("depends_on", {}))
        require(set(dependencies[service]) <= services.keys(), f"G02 dependencies {service}")
        caps[service] = verify_service(service, spec, volumes, lock["images"][service], env)
    require(set(dependencies["frontend-proxy"]) == {"frontend", "image-provider", "otel-collector"}, "G02 proxy dependencies")
    collector, proxy = (services[key] for key in ("otel-collector", "docker-socket-proxy"))
    for spec in (collector, proxy):
        require(spec["read_only"] and spec["cap_drop"] == ["ALL"]
                and "no-new-privileges:true" in spec["security_opt"], "G04 capability restrictions")
    require(collector["user"] == "10001:10001" and proxy["environment"]["POST"] == "0"
            and {k for k, v in proxy["environment"].items() if v == "1"} ==
            {"CONTAINERS", "PING", "VERSION", "EVENTS", "DISABLE_IPV6"}, "G04 proxy or Collector policy")
    require(services["astronomy-db"]["environment"]["POSTGRES_PASSWORD"] == env["POSTGRES_PASSWORD"]
            and ":astronomy_password@astronomy-db/" in services["product-catalog"]["environment"]["DB_CONNECTION_STRING"]
            and collector["environment"]["POSTGRES_MONITORING_PASSWORD"] == "monitoring_password", "G05 Demo DB wiring")
    if "agent-db" in services:
        db = services["agent-db"]
        require(db["environment"] == {"POSTGRES_USER": "postgres", "POSTGRES_DB": "tracepilot",
                                      "POSTGRES_PASSWORD": env["TRACEPILOT_DB_PASSWORD"]}
                and db["healthcheck"]["test"] == ["CMD", "pg_isready", "-U", "postgres", "-d", "tracepilot"],
                "G05 Agent DB wiring")
    if "grafana" in services:
        ui = services["grafana"]["environment"]
        require(ui["GF_SECURITY_ADMIN_PASSWORD"] == env["GRAFANA_ADMIN_PASSWORD"]
                and ui["GF_AUTH_ANONYMOUS_ENABLED"] == ui["GF_USERS_ALLOW_SIGN_UP"] == "false", "G12 Grafana auth")
    require(services["frontend"]["environment"]["PUBLIC_OTEL_EXPORTER_OTLP_TRACES_ENDPOINT"] ==
            "/otlp-http/v1/traces", "G06 browser OTLP URL")
    return caps, dependencies


def verify_components():
    collector = yaml.safe_load(read("infra/collector/otelcol-config.yaml"))
    pipelines = collector["service"]["pipelines"]
    routes = {
        "traces": ({"otlp"}, {"otlp_grpc/jaeger", "span_metrics"}),
        "metrics": ({"otlp", "span_metrics", "redis", "postgresql", "prometheus/ad", "http_check/frontend-proxy"}, {"otlp_http/prometheus"}),
        "metrics/docker": ({"docker_stats"}, {"otlp_http/prometheus"}),
        "logs": ({"otlp"}, {"otlp_http/loki"}),
    }
    require(pipelines.keys() == routes.keys(), "G06 Collector signals")
    for name, pipeline in pipelines.items():
        processors = pipeline["processors"]
        require(processors[0] == "memory_limiter" and processors[-1] == "batch"
                and set(processors) <= collector["processors"].keys()
                and (set(pipeline["receivers"]), set(pipeline["exporters"])) == routes[name]
                and set(pipeline["receivers"]) <= collector["receivers"].keys() | collector["connectors"].keys()
                and set(pipeline["exporters"]) <= collector["exporters"].keys() | collector["connectors"].keys(),
                f"G06 Collector pipeline {name}")
    for key, endpoint in {"otlp_grpc/jaeger": "jaeger:4317",
                          "otlp_http/prometheus": "http://prometheus:9090/api/v1/otlp",
                          "otlp_http/loki": "http://loki:3100/otlp"}.items():
        exporter = collector["exporters"][key]
        require(exporter["endpoint"] == endpoint and 0 < exporter["sending_queue"]["queue_size"] <= 64,
                f"G06 exporter {key}")
    docker = collector["receivers"]["docker_stats"]
    condition = 'resource.attributes["tracepilot.compose.project"]'
    require(docker["endpoint"] == "tcp://docker-socket-proxy:2375"
            and docker["container_labels_to_metric_labels"] == {"com.docker.compose.project": "tracepilot.compose.project"}
            and not docker.get("env_vars_to_metric_labels")
            and pipelines["metrics/docker"]["processors"] ==
            ["memory_limiter", "filter/docker_project", "resource/docker", "batch"]
            and collector["processors"]["filter/docker_project"] ==
            {"error_mode": "propagate", "metric_conditions": [f'{condition} == nil or {condition} != "tracepilot"']},
            "G04 project filter placement/scope")
    acl = read("infra/collector/docker-socket-proxy.cfg")
    require(re.findall(r"^    http-request (.*)$", acl, re.MULTILINE) == [
        "deny unless safe_method", "allow if api_meta", "allow if api_list",
        "allow if api_stats", "allow if api_events", "deny",
    ] and "acl safe_method method GET HEAD" in acl
            and "acl api_stats path_reg ^(/v[0-9]+[.][0-9]+)?/containers/[a-f0-9]{64}/(json|stats)$" in acl,
            "G04 proxy HTTP allowlist")
    envoy = yaml.safe_load(read("infra/observability/envoy.yaml"))
    resources = envoy["static_resources"]
    require("admin" not in envoy and {cluster["name"] for cluster in resources["clusters"]} ==
            {"frontend", "images", "collector_http", "collector_grpc"}, "G06 Envoy upstreams")
    manager = resources["listeners"][0]["filter_chains"][0]["filters"][0]["typed_config"]
    rules = manager["route_config"]["virtual_hosts"][0]["routes"]
    require(manager["normalize_path"] and rules[0]["match"]["path"] == "/otlp-http/v1/traces"
            and rules[1]["direct_response"]["status"] == 404 and rules[2]["match"]["prefix"] == "/images/"
            and rules[3]["route"]["cluster"] == "frontend", "G06 Envoy routing")
    sql = read("infra/database/init/001_extensions.sql")
    require(set(sql.splitlines()) == {"CREATE EXTENSION IF NOT EXISTS vector;",
                                     "CREATE EXTENSION IF NOT EXISTS pgcrypto;"}, "G05 DB extensions")
    jaeger = yaml.safe_load(read("infra/observability/jaeger.yaml"))
    badger = jaeger["extensions"]["jaeger_storage"]["backends"]["tracepilot"]["badger"]
    require(not badger["ephemeral"] and badger["ttl"]["spans"] == "168h"
            and all(path.startswith("/tmp/jaeger/") for path in badger["directories"].values()), "G06 Badger storage")
    prom = yaml.safe_load(read("infra/observability/prometheus.yml"))
    require(prom["storage"]["tsdb"]["retention"] == {"time": "72h", "size": "1GB"}
            and {job["job_name"] for job in prom["scrape_configs"]} == {"collector", "jaeger", "loki"},
            "G06 Prometheus retention/scrape")
    loki = yaml.safe_load(read("infra/observability/loki.yaml"))
    schema = loki["schema_config"]["configs"][0]
    limits = loki["limits_config"]
    require(schema["from"] == "2024-04-01" and schema["schema"] == "v13" and schema["index"]["period"] == "24h"
            and limits["allow_structured_metadata"] and limits["retention_period"] == "72h"
            and loki["compactor"]["retention_enabled"], "G06 Loki retention/schema")
    grafana = yaml.safe_load(read("infra/observability/grafana/provisioning/datasources/datasources.yaml"))
    require({ds["type"]: ds["url"] for ds in grafana["datasources"]} ==
            {"prometheus": "http://prometheus:9090", "loki": "http://loki:3100", "jaeger": "http://jaeger:16686"},
            "G12 Grafana data sources")


def verify_scenarios():
    flags = json.loads(read(UPSTREAM / "src/flagd/demo.flagd.json"))["flags"]
    scenarios = {"paymentUnreachable": "on", "productCatalogLockContention": "on", "adHighCpu": "on",
                 "emailMemoryLeak": "1x", "intlShippingSlowdown": "5sec"}
    contract = read("docs/scenario-contract.md")
    for flag, variant in scenarios.items():
        require(flags[flag]["defaultVariant"] == "off" and variant in flags[flag]["variants"]
                and flag in contract, f"G07 scenario {flag}")
    require("valkeyMemoryPressure" not in flags and "valkeyMemoryPressure" in contract
            and flags["emitRawPii"]["defaultVariant"] == "off", "G07 fallback or PII switch")


def verify_git(secrets, audit_index):
    ignored = ("infra/otel-demo/.env.tracepilot", "infra/otel-demo/upstream/compose.yaml",
               ".verify/wp-01b-2/raw.json", "infra/scenario-control/state.json", "data/test")
    for path in ignored:
        require(subprocess.run(["git", "check-ignore", "-q", "--", path], cwd=ROOT).returncode == 0, f"G09 ignored {path}")
    example = "infra/otel-demo/.env.tracepilot.example"
    require(subprocess.run(["git", "check-ignore", "-q", "--", example], cwd=ROOT).returncode == 1, "G09 env example")
    if not audit_index:
        return
    rows = list(filter(None, git("ls-files", "-z", "--stage").split(b"\0")))
    require(rows, "G09 empty Git index")
    token_pattern = re.compile(
        rb"(?i)(gh[pousr]_[a-z0-9]{24,}|github_pat_[a-z0-9_]{20,}|sk-(?:proj-)?[a-z0-9_-]{24,}|"
        rb"AKIA[A-Z0-9]{16}|-----BEGIN [A-Z ]*PRIVATE KEY-----|(?<![A-Z0-9_])[A-Z]:[\\/]|/Users/[A-Z0-9_. -]+/)")
    for row in rows:
        metadata, raw_path = row.split(b"\t", 1)
        path = raw_path.decode("utf-8")
        require(metadata.startswith(b"100644 ") and metadata.endswith(b" 0")
                and not re.search(r"(^|/)(upstream|\.verify|data|scenario-control)/|\.(zip|log|dump|pem|key)$", path)
                and (not any(part.startswith(".env") for part in Path(path).parts) or path == example), f"G09 private path or gitlink {path}")
        blob = git("show", f":{path}")
        require(not any(value.encode() in blob for value in secrets) and not token_pattern.search(blob),
                f"G09 sensitive staged content in {path}")


def main():
    lock = json.loads(read("infra/versions.lock.json"))
    verify_lock(lock)
    env = dict(re.findall(r"^([A-Za-z_]\w*)=([^\r\n]*)", read("infra/otel-demo/.env.tracepilot"), re.MULTILINE))
    secrets = [env[key] for key in ("POSTGRES_PASSWORD", "TRACEPILOT_DB_PASSWORD", "GRAFANA_ADMIN_PASSWORD")]
    require(len(set(secrets)) == 3 and all(re.fullmatch(r"[a-f0-9]{64}", value) for value in secrets),
            "G05 local credential independence")
    require(len({int(env[key]) for key, _ in PORTS.values()}) == len(PORTS), "G03 duplicate ports")
    totals, summary, memory = {}, {}, {}
    for name in MODELS:
        model = json.loads(read(EVIDENCE / f"compose-{name}.json"))
        caps, dependencies = verify_model(name, model, lock, env)
        totals[name] = sum(caps.values())
        memory.update(caps)
        summary[name] = {"dependencies": dependencies, "memoryMiB": caps, "totalMiB": totals[name],
                         "publishedPorts": {key: spec["ports"] for key, spec in model["services"].items() if spec.get("ports")}}
    future = totals["agent"] + 512 + 128
    require(totals["agent"] <= 4600 and future <= 5200, "G08 memory budget exceeded")
    budget = {"source": "docker compose config --format json, per active dependency closure", "unit": "MiB",
              "services": {key: memory[key] for key in sorted(memory)},
              "totals": totals | {"demo": sum(memory[key] for key in DEMO), "future": future},
              "futureReservations": {"agentApi": 512, "runner": 128},
              "engineAvailableMiB": 6210715648 // MIB,
              "futureHeadroomMiB": 6210715648 // MIB - future}
    (EVIDENCE / "observed-budget.json").write_text(json.dumps(budget, indent=2) + "\n", encoding="utf-8")
    (EVIDENCE / "compose-structure.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")

    verify_components()
    verify_scenarios()
    audit_index = "--audit-index" in sys.argv
    verify_git(secrets, audit_index)
    require(json.loads(read("infra/resource-budget.json")) == budget, "G08 committed budget differs from rendered budget")
    for name in ("README.md", "docs/infrastructure.md", "docs/acceptance/WP-01B-2.md"):
        require(read(name).strip(), f"G11 empty deliverable {name}")
    print("G01-G08, G11, G12 static checks PASS")
    print("G09 Git index and ignore PASS" if audit_index else "G09 ignore PASS. Index audit NOT_RUN.")
    print("Resource totals (MiB): " + json.dumps(budget["totals"]))
    print("G10 external GitHub check is separate.")


if __name__ == "__main__":
    try:
        main()
    except (ValueError, KeyError, OSError, subprocess.SubprocessError, yaml.YAMLError) as exc:
        print(f"Static validation failed: {exc}", file=sys.stderr)
        sys.exit(1)
