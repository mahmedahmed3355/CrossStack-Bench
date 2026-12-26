"""The operator: python -m controller.main [--once]"""

import argparse
import logging
import sys

from controller.kube import JOBS, Kube
from controller.reconcile import reconcile

log = logging.getLogger("operator")


def run_once(kube: Kube) -> int:
    """Reconciles every job one time. Returns the number of jobs that failed."""
    failed = 0
    for job in kube.list(f"{JOBS}/trainingjobs")["items"]:
        try:
            reconcile(kube, job)
        except Exception:
            log.exception("reconciling %s/%s failed", job["metadata"]["namespace"], job["metadata"]["name"])
            failed += 1
    return failed


def run_forever(kube: Kube) -> None:
    run_once(kube)
    version = kube.list(f"{JOBS}/trainingjobs")["metadata"]["resourceVersion"]
    for event in kube.watch(f"{JOBS}/trainingjobs", version, seconds=3600):
        if event["type"] in ("ADDED", "MODIFIED"):
            reconcile(kube, event["object"])


def main() -> None:
    parser = argparse.ArgumentParser(prog="controller.main")
    parser.add_argument("--once", action="store_true", help="reconcile every job one time and exit")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    kube = Kube()
    if args.once:
        sys.exit(1 if run_once(kube) else 0)
    run_forever(kube)


if __name__ == "__main__":
    main()
