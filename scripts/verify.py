"""Render local manifests, check architecture, and optionally validate JSON schemas."""

import argparse
import json
import subprocess
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
LAYERS = ("platform/base", "platform/config", "apps/notes")


def run(arguments):
    result = subprocess.run(arguments, cwd=ROOT, text=True, capture_output=True, encoding="utf-8")
    if result.returncode:
        raise SystemExit(f"Command failed: {arguments}\n{result.stdout}\n{result.stderr}")
    return result.stdout


def require(condition, message):
    if not condition:
        raise SystemExit(message)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--online", action="store_true", help="Check JSON schemas, including charts rendered by CI"
    )
    args = parser.parse_args()
    output = ROOT / "artifacts/rendered"
    output.mkdir(parents=True, exist_ok=True)
    documents, files = [], []
    for layer in LAYERS:
        rendered = run(["kubectl", "kustomize", layer])
        destination = output / (layer.replace("/", "-") + ".yaml")
        destination.write_text(rendered, encoding="utf-8")
        files.append(str(destination))
        resources = [document for document in yaml.safe_load_all(rendered) if document]
        identities = [
            (
                resource["apiVersion"],
                resource["kind"],
                resource["metadata"].get("namespace"),
                resource["metadata"]["name"],
            )
            for resource in resources
        ]
        require(len(identities) == len(set(identities)), f"Duplicate resource in {layer}")
        documents.extend(resources)
        print(f"Rendered {layer}: {len(resources)} resources")

    def find(kind, name):
        return next(
            doc for doc in documents if doc["kind"] == kind and doc["metadata"]["name"] == name
        )

    deployment = find("Deployment", "notes")["spec"]
    require(deployment["replicas"] >= 2, "Notes needs two replicas")
    pod = deployment["template"]["spec"]
    require(bool(pod.get("topologySpreadConstraints")), "Spread Notes across workers")
    require(pod["automountServiceAccountToken"] is False, "Do not give Notes API credentials")
    require(pod["containers"][0]["imagePullPolicy"] == "Never", "Use node-local app images")
    database = find("Cluster", "notes-db")["spec"]
    require(database["instances"] == 3, "PostgreSQL needs three instances")
    require(database["affinity"]["podAntiAffinityType"] == "required", "Spread DB instances")
    require(
        database["postgresql"]["synchronous"]
        == {"method": "any", "number": 1, "dataDurability": "required"},
        "Require synchronous replication to one standby",
    )
    deny = find("NetworkPolicy", "default-deny")["spec"]
    require(
        deny["podSelector"] == {} and set(deny["policyTypes"]) == {"Ingress", "Egress"},
        "Default deny must cover both directions",
    )
    require(
        not deny.get("ingress") and not deny.get("egress"), "Default deny must allow no traffic"
    )
    require(bool(find("Ingress", "notes")["spec"]["tls"]), "HTTPS is required")
    dns_peers = find("NetworkPolicy", "allow-dns")["spec"]["egress"][0]["to"]
    require(
        len(dns_peers) == 1
        and dns_peers[0].get("namespaceSelector", {}).get("matchLabels")
        == {"kubernetes.io/metadata.name": "kube-system"}
        and dns_peers[0].get("podSelector", {}).get("matchLabels") == {"k8s-app": "kube-dns"},
        "DNS policy must AND namespace and pod identity in one peer",
    )
    alerts = find("PrometheusRule", "notes-alerts")["spec"]["groups"][0]["rules"]
    require(
        {rule["alert"] for rule in alerts}
        >= {"Watchdog", "NotesMetricsAbsent", "LabNodeNotReady", "NotesErrorBudgetBurn"},
        "Required heartbeat, missing-target, worker and API alerts must exist",
    )
    require(
        all(rule.get("annotations", {}).get("runbook_url") for rule in alerts),
        "Alerts need runbooks",
    )
    monitoring = yaml.safe_load(
        (ROOT / "platform/helm/monitoring.yaml").read_text(encoding="utf-8")
    )
    require(monitoring["alertmanager"]["enabled"], "Alertmanager must receive alerts")
    require(
        monitoring["prometheus"]["prometheusSpec"]["ruleSelectorNilUsesHelmValues"] is False,
        "Prometheus must select application alert rules",
    )
    (output / "notes-rules.yaml").write_text(
        yaml.safe_dump(find("PrometheusRule", "notes-alerts")["spec"]), encoding="utf-8"
    )
    for document in documents:
        require(document["kind"] != "Secret", "Do not commit plain Kubernetes secrets")
    json.loads(find("ConfigMap", "notes-dashboard")["data"]["notes.json"])

    service = yaml.safe_load((ROOT / "platform/helm/traefik.yaml").read_text(encoding="utf-8"))[
        "service"
    ]
    require(service["type"] == "LoadBalancer", "Traefik must use K3s ServiceLB")
    require(service["spec"]["externalTrafficPolicy"] == "Cluster", "Forward ingress to worker pods")

    dns_path = ROOT / "infra/ansible/files/coredns.yaml"
    dns_documents = list(yaml.safe_load_all(dns_path.read_text(encoding="utf-8")))
    dns = next(document for document in dns_documents if document["kind"] == "Deployment")
    require(dns["spec"]["replicas"] == 2, "Bootstrap DNS needs two replicas")
    require(
        dns["spec"]["template"]["spec"]["nodeSelector"] == {"lab/role": "control"},
        "DNS must survive either worker failure",
    )
    files.append(str(dns_path))

    if args.online:
        files.extend(str(path) for path in sorted(output.glob("*-chart.yaml")))
        schema = (
            "https://raw.githubusercontent.com/datreeio/CRDs-catalog/main/"
            "{{.Group}}/{{.ResourceKind}}_{{.ResourceAPIVersion}}.json"
        )
        # Skip only upstream CRD definitions; validate all their instances.
        print(
            run(
                [
                    "kubeconform",
                    "-strict",
                    "-summary",
                    "-kubernetes-version",
                    "1.34.0",
                    "-schema-location",
                    "default",
                    "-schema-location",
                    schema,
                    "-skip",
                    "CustomResourceDefinition",
                    *files,
                ]
            )
        )
    print("Manifest and architecture checks passed")


if __name__ == "__main__":
    main()
