#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
export PATH="$PWD/.venv/bin:$PATH"
mkdir -p artifacts
ssh_key="${LAB_SSH_KEY:-$HOME/.ssh/networks-lab}"
# -detailed-exitcode: 0 = no drift, 1 = error, 2 = changes. All but 0 fail.
tofu -chdir=infra/tofu plan -input=false -detailed-exitcode \
  -var="ssh_public_key_path=$ssh_key.pub" > artifacts/idempotence-tofu.log
lab_nodes=$(tofu -chdir=infra/tofu output -json nodes)
ANSIBLE_CONFIG=infra/ansible/ansible.cfg ANSIBLE_NOCOLOR=1 ansible-playbook \
  --private-key="$ssh_key" --extra-vars "{\"lab_nodes\":$lab_nodes}" \
  -i infra/ansible/inventory.yaml infra/ansible/site.yaml | tee artifacts/idempotence-ansible.log
python - <<'PY'
import re
from pathlib import Path
text = Path('artifacts/idempotence-ansible.log').read_text()
recaps = re.findall(r'^\S+\s+:\s+ok=\d+\s+changed=(\d+)\s+unreachable=(\d+)\s+failed=(\d+)', text, re.M)
if len(recaps) != 3 or any(any(int(n) for n in recap) for recap in recaps):
    raise SystemExit('Expected three hosts with changed=0, unreachable=0, failed=0')
print('Idempotence passed: empty plan; Ansible changed=0 on all three hosts')
PY
