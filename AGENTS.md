# Working on this lab

Keep the Incus/OpenTofu/Ansible/K3s architecture reproducible on a fresh Linux host.
Read README.md and docs/criteria.md before changes. Keep versions pinned.
Use `make lint` and `make verify-static` for source changes; `make verify` needs a running lab.
Never claim a cluster test, clean bootstrap, or failover succeeded without executing it.
Do not commit credentials, kubeconfigs, join tokens, tfstate, or local artifacts.
Use generated Kubernetes secrets and local ignored configuration; do not print secrets.
Keep network access default-deny and test both permitted and denied paths.
Document significant decisions with alternatives in docs/adr/.
`make down` deletes lab data; `make demo-failure` stops a worker. Run them only when
the user explicitly requests destruction or the failure demonstration.
