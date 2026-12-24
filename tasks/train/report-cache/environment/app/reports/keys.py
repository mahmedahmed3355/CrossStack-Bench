"""The cache key of a report."""


def report_key(region: str, currency: str, group_by: str, filters: dict[str, list[str]]) -> str:
    parts = [f"{name}={values}" for name, values in filters.items()]
    return "report:" + ":".join([region, *parts])
