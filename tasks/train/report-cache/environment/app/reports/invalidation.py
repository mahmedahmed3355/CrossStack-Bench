"""Versions of the sales data. The version is a part of every cache key."""

from collections import defaultdict

_versions = defaultdict(int)


def tag(region: str) -> str:
    """The part of a cache key that changes when the reports of a region are out of date."""
    return f"v{_versions[region]}"


def invalidate(region: str) -> None:
    """Call this when the sales of a region change."""
    _versions[region] += 1
