"""Explicit worker1 power-loss demo; always attempt to restart it in finally."""

import argparse
import json
import logging
import subprocess
import time
from http.client import HTTPException
from pathlib import Path
from uuid import uuid4

from scripts.verify_live import alert_received, https_client, k3s, kubectl, platform, telemetry

LOG = logging.getLogger(__name__)
DURATION = 180
AVAILABILITY_TARGET = 0.995


def observe(request, path, text, samples):
    LOG.info("Sampling HTTPS reads for %ds with worker1 powered off", DURATION)
    started = time.monotonic()
    next_update = started + 15
    received = False
    previous_ok = True
    while time.monotonic() < started + DURATION:
        tick = time.monotonic()
        elapsed = tick - started
        try:
            error = None if request(path)["text"] == text else "note text did not match"
        except (OSError, RuntimeError, ValueError, HTTPException) as exc:
            error = str(exc) or type(exc).__name__
        ok = error is None
        samples.append({"seconds": round(elapsed, 3), "ok": ok})
        if ok != previous_ok:
            if ok:
                LOG.info("HTTPS reads resumed at +%.1fs", elapsed)
            else:
                LOG.warning("HTTPS read failed at +%.1fs (%s)", elapsed, error)
            previous_ok = ok
        if time.monotonic() >= next_update:
            if not received:
                try:
                    received = alert_received("LabNodeNotReady", "worker1")
                except (OSError, RuntimeError, ValueError, HTTPException) as exc:
                    LOG.warning("Alertmanager check failed (%s)", exc)
            LOG.info(
                "+%.0fs | %d/%d successful reads | LabNodeNotReady %s",
                elapsed,
                sum(sample["ok"] for sample in samples),
                len(samples),
                "received" if received else "pending",
            )
            next_update = time.monotonic() + 15
        time.sleep(max(0, 1 - (time.monotonic() - tick)))
    return received


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--require-availability",
        action="store_true",
        help="fail the demo if fewer than 99.5%% of sampled reads succeed",
    )
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    LOG.info("Checking K3s nodes")
    k3s()
    LOG.info("Checking Notes, PostgreSQL and HTTPS")
    platform()
    LOG.info("Checking Prometheus and Alertmanager")
    telemetry()
    LOG.info("Writing and reading a reference note before power-off")
    request = https_client()
    path = f"/api/notes/{uuid4()}"
    text = "Durable before worker power loss"
    request(path, {"text": text})
    if request(path)["text"] != text:
        raise SystemExit("FAIL: reference note could not be read back before power-off")

    LOG.info("Looking up worker1 in the OpenTofu state")
    project = json.loads(
        subprocess.check_output(["tofu", "-chdir=infra/tofu", "output", "-json", "nodes"])
    )
    connection = json.loads(
        subprocess.check_output(
            ["tofu", "-chdir=infra/tofu", "output", "-json", "incus_connection"]
        )
    )
    command = ["incus", "--project", connection["project"]]
    instance = f"{connection['remote']}:{project['worker1']['name']}"
    samples = []
    received = False
    worker_ready = False
    note_persisted = False
    try:
        try:
            LOG.info("Powering off worker1")
            subprocess.run([*command, "stop", instance, "--force"], check=True, timeout=60)
            received = observe(request, path, text, samples)
        finally:
            LOG.info("Restarting worker1")
            subprocess.run([*command, "start", instance], check=True, timeout=120)
        LOG.info("Waiting up to 300s for worker1 to become Ready")
        kubectl(
            "wait",
            "node/worker1",
            "--for=condition=Ready",
            "--timeout=300s",
            "--request-timeout=310s",
        )
        worker_ready = True
        LOG.info("Reading the reference note after worker1 restarted")
        note_persisted = request(path)["text"] == text
    finally:
        successes = sum(sample["ok"] for sample in samples)
        availability = successes / len(samples) if samples else 0
        target_met = availability >= AVAILABILITY_TARGET
        service_recovered = bool(samples and samples[-1]["ok"])
        checks = {
            "last read while worker1 was off failed or was missing": service_recovered,
            "LabNodeNotReady alert was not received": received,
            "worker1 did not become Ready after restart": worker_ready,
            "reference note could not be read after restart": note_persisted,
        }
        if args.require_availability:
            checks["sampled availability was below 99.5%"] = target_met
        failures = [message for message, passed in checks.items() if not passed]
        report = {
            "samples": samples,
            "availability": availability,
            "target": AVAILABILITY_TARGET,
            "availability_target_met": target_met,
            "availability_required": args.require_availability,
            "service_recovered": service_recovered,
            "alert_received": received,
            "worker_ready": worker_ready,
            "note_persisted": note_persisted,
            "passed": not failures,
            "failures": failures,
        }
        destination = Path("artifacts/failover.json")
        destination.parent.mkdir(exist_ok=True)
        destination.write_text(json.dumps(report, indent=2), encoding="utf-8")
        LOG.info(
            "Sampled reads: %d/%d (%.1f%%). The 99.5%% target was %s. Report saved to %s",
            successes,
            len(samples),
            availability * 100,
            "met" if target_met else "missed",
            destination,
        )
    if failures:
        raise SystemExit("FAIL: " + ", ".join(failures))
    print("PASS: service reachable before restart, alert received, worker Ready, note persisted")


if __name__ == "__main__":
    main()
