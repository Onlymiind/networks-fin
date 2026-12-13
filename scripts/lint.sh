#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
export PATH="$PWD/.venv/bin:$PATH"
ruff check app tests scripts
ruff format --check app tests scripts
shellcheck scripts/*.sh
for script in scripts/*.sh; do bash -n "$script"; done
yamllint .
ANSIBLE_CONFIG=infra/ansible/ansible.cfg ansible-lint infra/ansible/site.yaml
ANSIBLE_CONFIG=infra/ansible/ansible.cfg ansible-playbook -i infra/ansible/inventory.yaml infra/ansible/site.yaml --syntax-check
tofu -chdir=infra/tofu fmt -check
tofu -chdir=infra/tofu init -backend=false -input=false
tofu -chdir=infra/tofu validate
