"""Checks against the running lab. No successful check is inferred from YAML alone."""

import argparse
import base64
import contextlib
import json
import os
import socket
import ssl
import subprocess
import time
import urllib.request
from pathlib import Path
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
os.environ.setdefault("KUBECONFIG", str(ROOT / ".local/kubeconfig"))


def kubectl(*args):
    return subprocess.check_output(
        ["kubectl", "--request-timeout=15s", *args], text=True, encoding="utf-8"
    )


def resource(*args):
    return json.loads(kubectl(*args, "-o", "json"))


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def https_client():
    secret = resource("-n", "cert-manager", "get", "secret", "lab-root-ca")
    ca = base64.b64decode(secret["data"]["ca.crt"]).decode()
    node = resource("get", "node", "control")
    address = next(a["address"] for a in node["status"]["addresses"] if a["type"] == "InternalIP")
    context = ssl.create_default_context(cadata=ca)

    def request(path, payload=None):
        # Connect to the discovered IP while preserving SNI and certificate hostname checks.
        import http.client

        connection = http.client.HTTPSConnection("notes.lab.test", timeout=8, context=context)
        connection._create_connection = lambda *a, **kw: socket.create_connection((address, 443), 8)
        try:
            connection.request(
                "PUT" if payload else "GET",
                path,
                body=json.dumps(payload) if payload else None,
                headers={"Content-Type": "application/json"},
            )
            response = connection.getresponse()
            body = response.read()
            require(200 <= response.status < 300, f"{path}: HTTP {response.status}")
            return json.loads(body)
        finally:
            connection.close()

    return request


@contextlib.contextmanager
def forwarded(service, port):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        local = sock.getsockname()[1]
    process = subprocess.Popen(
        ["kubectl", "-n", "monitoring", "port-forward", f"service/{service}", f"{local}:{port}"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        for _ in range(60):
            require(process.poll() is None, f"Port-forward failed: {service}")
            try:
                with socket.create_connection(("127.0.0.1", local), timeout=0.2):
                    break
            except OSError:
                time.sleep(0.5)
        else:
            raise RuntimeError(f"Port-forward timed out: {service}")
        yield f"http://127.0.0.1:{local}"
    finally:
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()


def get_json(url):
    with urllib.request.urlopen(url, timeout=10) as response:
        return json.load(response)


def alert_received(name, node=None):
    with forwarded("monitoring-kube-prometheus-alertmanager", 9093) as url:
        alerts = get_json(url + "/api/v2/alerts")
    return any(
        a["labels"].get("alertname") == name
        and (node is None or a["labels"].get("node") == node)
        and a["status"]["state"] == "active"
        for a in alerts
    )


def k3s():
    nodes = resource("get", "nodes")["items"]
    require(
        {n["metadata"]["name"] for n in nodes} == {"control", "worker1", "worker2"},
        "Three nodes required",
    )
    for node in nodes:
        require(
            any(
                c["type"] == "Ready" and c["status"] == "True" for c in node["status"]["conditions"]
            ),
            f"Node not Ready: {node['metadata']['name']}",
        )


def platform():
    deployment = resource("-n", "notes", "get", "deployment", "notes")
    require(
        deployment["status"].get("availableReplicas", 0) >= 2,
        "Two available Notes replicas required",
    )
    db = resource("-n", "notes", "get", "cluster.postgresql.cnpg.io", "notes-db")
    require(db["status"].get("readyInstances") == 3, "Three ready database instances required")
    request = https_client()
    require(request("/readyz") == {"status": "ready"}, "Database readiness failed")
    path = f"/api/notes/{uuid4()}"
    payload = {"text": "make verify persistence check"}
    request(path, payload)
    require(request(path)["text"] == payload["text"], "Written note cannot be read")


def net():
    kubectl("-n", "notes", "rollout", "status", "deployment/policy-probe", "--timeout=120s")
    # IP targets prevent a DNS failure from masquerading as a successful denial.
    app_ip = resource("-n", "notes", "get", "service", "notes")["spec"]["clusterIP"]
    db_ip = resource("-n", "notes", "get", "service", "notes-db-rw")["spec"]["clusterIP"]
    code = """
import errno, socket, sys
socket.getaddrinfo('kubernetes.default.svc.cluster.local', 443)
for host, port in [(sys.argv[1], 8080), (sys.argv[2], 5432)]:
    try:
        connection = socket.create_connection((host, port), timeout=3)
    except OSError as error:
        if not isinstance(error, TimeoutError) and error.errno != errno.ETIMEDOUT:
            raise SystemExit(f'Inconclusive denial ({host}:{port}): {error}')
    else:
        connection.close()
        raise SystemExit(f'Forbidden connection succeeded: {host}:{port}')
print('DNS allowed; Notes and PostgreSQL connections denied')
"""
    print(
        kubectl(
            "-n",
            "notes",
            "exec",
            "deployment/policy-probe",
            "--",
            "python",
            "-c",
            code,
            app_ip,
            db_ip,
        )
    )
    # A successful permitted path is necessary to interpret the negative tests.
    require(
        https_client()("/readyz")["status"] == "ready", "Permitted ingress/database path failed"
    )


def telemetry():
    with forwarded("monitoring-kube-prometheus-prometheus", 9090) as url:
        targets = get_json(url + "/api/v1/targets")["data"]["activeTargets"]
        notes = [
            t
            for t in targets
            if t["labels"].get("namespace") == "notes" and t["labels"].get("service") == "notes"
        ]
        require(
            len(notes) >= 2 and all(t["health"] == "up" for t in notes),
            "Notes scrape targets unhealthy",
        )
        rules = get_json(url + "/api/v1/rules")["data"]["groups"]
        group = next((g for g in rules if g["name"] == "notes-lab"), None)
        require(
            group and all(r.get("health") == "ok" for r in group["rules"]),
            "Alert rules missing or unhealthy",
        )
    for _ in range(24):
        if alert_received("Watchdog"):
            return
        time.sleep(5)
    raise RuntimeError("Watchdog not received by Alertmanager within 120 seconds")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("check", choices=["k3s", "net", "platform", "telemetry"])
    args = parser.parse_args()
    globals()[args.check]()
    print(f"PASS: {args.check}")


if __name__ == "__main__":
    main()
