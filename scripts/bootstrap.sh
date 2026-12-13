#!/usr/bin/env bash
set -Eeuo pipefail
log() { printf '[%(%Y-%m-%dT%H:%M:%S%z)T] %s\n' -1 "$*"; }
fail() { log "ERROR: $2:$3: $4 (exit $1)" >&2; exit "$1"; }
trap 'fail "$?" "${BASH_SOURCE[0]}" "$LINENO" "$BASH_COMMAND"' ERR
cd "$(dirname "$0")/.."
mkdir -p .local
exec > >(tee -a .local/bootstrap.log) 2>&1
log "Starting bootstrap; full output: $PWD/.local/bootstrap.log"
for utility in tofu incus kubectl helm docker python3 ssh-keygen; do
  command -v "$utility" >/dev/null || fail 127 "${BASH_SOURCE[0]}" "$LINENO" "Missing dependency: $utility"
done
log 'Checking Incus and Docker access'
incus info >/dev/null
docker info >/dev/null

log 'Preparing Python environment and dependencies'
[[ -x .venv/bin/python ]] || python3 -m venv .venv
export PATH="$PWD/.venv/bin:$PATH"
python -m pip install -r app/requirements.txt -r requirements-dev.txt -r infra/ansible/requirements.txt

log 'Preparing SSH key and local configuration'
ssh_key="${LAB_SSH_KEY:-$HOME/.ssh/networks-lab}"
mkdir -p "$(dirname "$ssh_key")"
chmod 700 "$(dirname "$ssh_key")"
[[ -f "$ssh_key" || ! -e "$ssh_key.pub" ]] || fail 1 "${BASH_SOURCE[0]}" "$LINENO" "Private key missing: $ssh_key"
[[ -f "$ssh_key" ]] || ssh-keygen -t ed25519 -f "$ssh_key" -N '' -C networks-lab
[[ -f "$ssh_key.pub" ]] || ssh-keygen -y -f "$ssh_key" >"$ssh_key.pub"
[[ -f infra/tofu/terraform.tfvars ]] || cp infra/tofu/terraform.tfvars.example infra/tofu/terraform.tfvars

log 'Validating manifests'
python scripts/verify.py

if [[ "$(wslinfo --networking-mode 2>/dev/null || true)" == mirrored ]]; then
  read -r port_first port_last < /proc/sys/net/ipv4/ip_local_port_range
  log "Configuring Incus VM egress for WSL mirrored ports $port_first-$port_last"
  # SNAT before Incus's default masquerade so forwarded flows use WSL's reserved ports.
  sudo nft -f - <<EOF
add table ip networks_lab_egress
flush table ip networks_lab_egress
add chain ip networks_lab_egress postrouting { type nat hook postrouting priority srcnat - 1; policy accept; }
add rule ip networks_lab_egress postrouting iifname "netlab0" oifname != "netlab0" meta l4proto { tcp, udp } counter masquerade to :$port_first-$port_last
EOF
fi

log 'Planning and creating virtual machines'
tofu -chdir=infra/tofu init
tofu -chdir=infra/tofu apply -auto-approve -parallelism=1 -var="ssh_public_key_path=$ssh_key.pub"
lab_nodes=$(tofu -chdir=infra/tofu output -json nodes)
log 'Configuring K3s with Ansible'
ANSIBLE_CONFIG=infra/ansible/ansible.cfg ansible-playbook \
  --private-key="$ssh_key" --extra-vars "{\"lab_nodes\":$lab_nodes}" \
  -i infra/ansible/inventory.yaml infra/ansible/site.yaml
export KUBECONFIG="$PWD/.local/kubeconfig"
log 'Waiting up to 300s for control, worker1 and worker2 to become Ready'
ready_deadline=$((SECONDS + 300))
until node_wait_output=$(kubectl --request-timeout=20s wait node/control node/worker1 node/worker2 --for=condition=Ready --timeout=15s 2>&1); do
  log 'Still waiting for node networking; current nodes and system pods:'
  kubectl --request-timeout=10s get nodes -o wide || true
  kubectl --request-timeout=10s -n kube-system get pods -o wide || true
  if (( SECONDS >= ready_deadline )); then
    printf '%s\n' "$node_wait_output" >&2
    kubectl --request-timeout=10s describe nodes || true
    kubectl --request-timeout=10s -n kube-system get events --sort-by=.lastTimestamp | tail -n 40 || true
    fail 1 "${BASH_SOURCE[0]}" "$LINENO" 'Node readiness timed out; see node conditions and system pod events above'
  fi
done
printf '%s\n' "$node_wait_output"
log 'Building and deploying the local service'
# Keep the error trap active in the deployment script too.
source scripts/deploy.sh
kubectl -n notes get pods -o wide
log "Bootstrap complete. Use: export KUBECONFIG=\"$KUBECONFIG\""
