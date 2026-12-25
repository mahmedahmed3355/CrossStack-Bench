"""Replaces the pods of an old version."""

import hashlib


def revision(app: dict) -> str:
    return hashlib.sha256(app["spec"]["image"].encode()).hexdigest()[:10]


def plan(app: dict, old: list[dict], new: list[dict]) -> tuple[int, list[dict]]:
    """How many new pods to create now, and which pods to delete now."""
    return app["spec"]["replicas"] - len(new), old
