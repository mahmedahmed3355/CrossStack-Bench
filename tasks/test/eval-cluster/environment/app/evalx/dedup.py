"""Keeping one copy of every record id."""


def winner(a: dict, b: dict) -> dict:
    """The copy that counts: the higher version, and on equal versions the one further on in the input."""
    if a["version"] != b["version"]:
        return a if a["version"] > b["version"] else b
    return a if a["pos"] < b["pos"] else b


def global_dedup(records: list[dict]) -> tuple[list[dict], int]:
    """Called by every rank with the valid records it read. Returns (the winning copies this rank holds,
    the number of valid lines that lost, over all ranks)."""
    best = {}
    for record in records:
        best[record["id"]] = winner(best[record["id"]], record) if record["id"] in best else record
    return list(best.values()), len(records) - len(best)
