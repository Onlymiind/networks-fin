#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
(( $# == 0 )) || { echo 'Usage: bash scripts/deploy.sh' >&2; exit 2; }
log() { printf '[%(%Y-%m-%dT%H:%M:%S%z)T] %s\n' -1 "$*"; }
mkdir -p .local/cache/charts

chart() {
  local name="$1" namespace="$2" url="$3" archive=".local/cache/charts/${3##*/}"
  shift 3
  [[ -f "$archive" ]] || helm pull "$url" --destination .local/cache/charts >&2
  log "Deploying $name in $namespace"
  if ! helm upgrade --install "$name" "$archive" -n "$namespace" -f "platform/helm/$name.yaml" \
    --create-namespace --wait --wait-for-jobs --timeout 15m "$@"; then
    kubectl --request-timeout=10s -n "$namespace" get pods -o wide || true
    kubectl --request-timeout=10s -n "$namespace" get events --sort-by=.lastTimestamp | tail -n 30 || true
    return 1
  fi
}

export KUBECONFIG="${KUBECONFIG:-$PWD/.local/kubeconfig}"
kubectl --request-timeout=15s get nodes
control_address=$(kubectl --request-timeout=15s get node control \
  -o 'jsonpath={.status.addresses[?(@.type=="InternalIP")].address}')
[[ -n "$control_address" ]] || { echo 'The control node has no InternalIP' >&2; exit 1; }
docker build --platform linux/amd64 -t notes:local -f app/Dockerfile .
image_id=$(docker image inspect notes:local --format '{{.Id}}')
docker save notes:local -o .local/notes-image.tar
for node in control worker1 worker2; do
  instance="${INCUS_REMOTE:-local}:networks-$node"
  incus --project "${INCUS_PROJECT:-networks-lab}" file push .local/notes-image.tar "$instance/tmp/notes-image.tar"
  incus --project "${INCUS_PROJECT:-networks-lab}" exec "$instance" -- k3s ctr images import /tmp/notes-image.tar
  incus --project "${INCUS_PROJECT:-networks-lab}" exec "$instance" -- rm -f /tmp/notes-image.tar
done
rm -f .local/notes-image.tar
kubectl apply --server-side -k platform/base

chart cilium kube-system https://helm.cilium.io/cilium-1.18.4.tgz --set-string "k8sServiceHost=$control_address"
chart cert-manager cert-manager https://charts.jetstack.io/charts/cert-manager-v1.19.1.tgz
chart cnpg database-system https://github.com/cloudnative-pg/charts/releases/download/cloudnative-pg-v0.29.2/cloudnative-pg-0.29.2.tgz
chart monitoring monitoring https://github.com/prometheus-community/helm-charts/releases/download/kube-prometheus-stack-79.8.2/kube-prometheus-stack-79.8.2.tgz
log 'Waiting for Prometheus to be available'
if ! kubectl -n monitoring wait --for=condition=Available --timeout=300s \
  prometheus/monitoring-kube-prometheus-prometheus; then
  kubectl --request-timeout=10s -n monitoring get pods,prometheus -o wide || true
  kubectl --request-timeout=10s -n monitoring get events --sort-by=.lastTimestamp | tail -n 30 || true
  exit 1
fi
chart traefik ingress https://traefik.github.io/charts/traefik/traefik-37.3.0.tgz
kubectl wait --for=condition=Established --timeout=180s \
  crd/ciliumclusterwidenetworkpolicies.cilium.io crd/ciliumnetworkpolicies.cilium.io \
  crd/certificates.cert-manager.io crd/clusterissuers.cert-manager.io \
  crd/clusters.postgresql.cnpg.io \
  crd/servicemonitors.monitoring.coreos.com crd/podmonitors.monitoring.coreos.com
kubectl apply --server-side -k platform/config
kubectl -n cert-manager wait certificate/lab-root --for=condition=Ready --timeout=180s
kubectl wait clusterissuer/lab-ca --for=condition=Ready --timeout=180s
kubectl apply --server-side -k apps/notes
# Change the pod template only when the image changes; a repeat deployment must
# not restart healthy application pods just because the local tag is reused.
kubectl -n notes patch deployment notes --type=merge \
  -p "{\"spec\":{\"template\":{\"metadata\":{\"annotations\":{\"lab/image-id\":\"$image_id\"}}}}}"
log 'Waiting for PostgreSQL (up to 30 minutes for initial image pulls and replicas)'
db_deadline=$((SECONDS + 1800))
until db_wait_output=$(kubectl --request-timeout=70s -n notes wait \
  cluster.postgresql.cnpg.io/notes-db --for=condition=Ready --timeout=60s 2>&1); do
  kubectl --request-timeout=10s -n notes get cluster.postgresql.cnpg.io/notes-db || true
  if (( SECONDS >= db_deadline )); then
    printf '%s\n' "$db_wait_output" >&2
    kubectl --request-timeout=10s -n notes get pods,pvc -o wide || true
    kubectl --request-timeout=10s -n notes get events --sort-by=.lastTimestamp | tail -n 35 || true
    exit 1
  fi
done
printf '%s\n' "$db_wait_output"
kubectl -n notes rollout status deployment/notes --timeout=600s
kubectl -n notes wait certificate/notes-tls --for=condition=Ready --timeout=180s
echo "Ready: https://notes.lab.test ($control_address)"
