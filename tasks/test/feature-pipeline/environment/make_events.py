"""Makes the event log and the labels from FORGE_SEED: make_events.py [folder] [labels]"""

import csv
import json
import os
import shutil
import sys
from collections import defaultdict
from pathlib import Path

import numpy as np

DAY = 86_400
START = 1_767_225_600          # 2026-01-01 00:00 UTC
DAYS = 60


def main(folder: Path, num_labels: int) -> None:
    rng = np.random.default_rng(int(os.environ.get("FORGE_SEED", "0")))
    events, labels = [], []

    def add(user, kind, time, amount=None):
        events.append({"user": user, "type": kind, "time": int(time), "amount": amount})

    for number in range(num_labels):
        user = f"u{number:05d}"
        # How engaged the user is, day by day: a slow random walk.
        mood = np.clip(rng.normal(0.5, 0.35) + np.cumsum(rng.normal(0, 0.05, DAYS)), 0, 1.5)
        moment = START + rng.integers(32 * DAY, (DAYS - 12) * DAY)
        now = mood[(moment - START) // DAY]
        churned = rng.random() < 1 / (1 + np.exp(4.5 * now - 1.6 + rng.normal(0, 0.7)))
        labels.append((user, int(moment), int(churned)))
        if rng.random() < 0.04:                         # had left before, and came back
            add(user, "account_closed", moment - rng.integers(DAY, 28 * DAY))
        if churned:
            add(user, "account_closed", moment + rng.integers(600, 5 * DAY))
        for day in range(DAYS):
            begin = START + day * DAY
            quiet = churned and begin + DAY / 2 >= moment
            for _ in range(0 if quiet else rng.poisson(1.1 * mood[day])):
                add(user, "login", begin + rng.integers(0, DAY))
            if rng.random() < 0.012 * (2 - mood[day]):
                add(user, "ticket", begin + rng.integers(0, DAY))
            if day % 15 == number % 15 and not quiet:
                failed = rng.random() < 0.3 - 0.15 * mood[day]
                add(user, "payment_failed" if failed else "payment", begin + rng.integers(0, DAY),
                    int(rng.integers(500, 9000)))

    shutil.rmtree(folder / "events", ignore_errors=True)
    (folder / "events").mkdir(parents=True)
    by_day = defaultdict(list)
    ids = rng.permutation(len(events))
    for event, number in zip(events, ids):
        delay = rng.integers(DAY, 6 * DAY) if rng.random() < 0.1 else rng.integers(1, 300)
        received = [event["time"] + int(delay)]
        if rng.random() < 0.08:                         # delivered again
            received.append(received[0] + int(rng.integers(1, 4 * DAY)))
        for moment in received:
            line = {"event_id": f"e{number:07d}", **event, "received": moment}
            by_day[moment // DAY].append(line)
    for day, lines in by_day.items():
        order = rng.permutation(len(lines))
        name = np.datetime64(int(day), "D")
        with open(folder / "events" / f"{name}.jsonl", "w") as f:
            f.writelines(json.dumps(lines[i]) + "\n" for i in order)

    with open(folder / "labels.csv", "w", newline="") as f:
        writer = csv.writer(f, lineterminator="\n")
        writer.writerow(["user", "time", "churned"])
        writer.writerows(labels[i] for i in rng.permutation(len(labels)))
    for path in (folder, *folder.rglob("*")):
        os.chown(path, 1000, 1000)


if __name__ == "__main__":
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("/app/data")
    main(target, int(sys.argv[2]) if len(sys.argv) > 2 else 20_000)
