"""Runs training jobs: python -m foundry.jobs.worker"""

import json
import shlex
import subprocess

from foundry import registry
from foundry.config import settings
from foundry.jobs import queue


def run_job(job: dict) -> None:
    out = settings.runs_dir / job["id"]
    out.mkdir(parents=True, exist_ok=True)
    config = out / "config.json"
    config.write_text(json.dumps(job["config"]))

    command = [*shlex.split(settings.train_command), "--config", str(config), "--out", str(out)]
    done = subprocess.run(command, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
    if done.returncode == 0:
        metrics = out / "metrics.json"
        job["result"] = json.loads(metrics.read_text())
        job["version"] = registry.publish(job["name"], out / "model.pt", metrics)
        job["state"] = "succeeded"
    else:
        job["error"] = done.stderr
        job["state"] = "failed"
    queue.store(job)


def main() -> None:
    print("worker started", flush=True)
    while True:
        job = queue.take(timeout=1)
        if job is not None:
            print(f"job {job['id']} started", flush=True)
            run_job(job)
            print(f"job {job['id']} {job['state']}", flush=True)


if __name__ == "__main__":
    main()
