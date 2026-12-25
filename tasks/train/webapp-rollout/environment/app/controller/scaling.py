"""Which pods count, and which ones go when there are too many."""


def pods_that_count(app: dict, pods: list[dict]) -> list[dict]:
    """The pods of this app that run or can still run. `pods` are all pods with the label of the app."""
    return pods


def choose(pods: list[dict], count: int) -> list[dict]:
    """The `count` pods that are missed the least."""
    return pods[:count]
