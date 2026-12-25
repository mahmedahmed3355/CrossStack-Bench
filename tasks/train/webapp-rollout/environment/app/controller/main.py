"""The controller: python -m controller.main [--once]"""

import argparse
import sys
import time

from controller.kube import APPS, Kube
from controller.reconcile import reconcile


def look_at_all(kube: Kube) -> bool:
    fine = True
    for app in kube.list(f"{APPS}/webapps")["items"]:
        try:
            reconcile(kube, app)
        except Exception as error:
            print(f"{app['metadata']['namespace']}/{app['metadata']['name']}: {error!r}", file=sys.stderr)
            fine = False
    return fine


def main() -> None:
    parser = argparse.ArgumentParser(prog="controller.main")
    parser.add_argument("--once", action="store_true", help="look at every app one time and exit")
    args = parser.parse_args()
    kube = Kube()
    if args.once:
        sys.exit(0 if look_at_all(kube) else 1)
    while True:
        try:
            look_at_all(kube)
        except Exception as error:          # the API server restarts, or does not know WebApps yet
            print(f"no list of apps: {error!r}", file=sys.stderr)
        time.sleep(1)


if __name__ == "__main__":
    main()
