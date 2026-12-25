"""Decides with how many workers a job runs."""


def next_size(job: dict, state: dict, pods: list[dict], now: float) -> int | None:
    """The number of workers of a new round, if the current round has a wrong size. None if it is right.

    `pods` are those of the current round, `now` is in seconds since 1970.
    """
    if len(pods) > job["spec"]["workers"]:
        return job["spec"]["workers"]
    return None         # TODO: more workers, and jobs that find no room
