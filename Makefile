SHELL := /bin/bash
.DEFAULT_GOAL := help
export KUBECONFIG ?= $(CURDIR)/.local/kubeconfig
export PATH := $(CURDIR)/.venv/bin:$(PATH)

.PHONY: help up down verify verify-static verify-net verify-k3s verify-platform verify-telemetry lint secrets idempotence demo-failure
help:
	@echo 'up | down (destroys lab data) | verify | lint | secrets | idempotence | demo-failure'
up:
	bash scripts/bootstrap.sh
down:
	tofu -chdir=infra/tofu destroy
verify: verify-static verify-k3s verify-net verify-platform verify-telemetry
verify-static:
	python scripts/verify.py
verify-k3s verify-net verify-platform verify-telemetry:
	python scripts/verify_live.py $(@:verify-%=%)
lint:
	bash scripts/lint.sh
secrets:
	gitleaks git --log-opts=--all --redact --verbose
idempotence:
	bash scripts/idempotence.sh
demo-failure:
	python -m scripts.failover
