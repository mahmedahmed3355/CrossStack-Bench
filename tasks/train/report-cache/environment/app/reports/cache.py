"""Reports through the cache. This is what the callers use."""

from reports import compute, invalidation, store
from reports.config import CACHE_ENABLED
from reports.keys import report_key


def get_report(
    region: str,
    currency: str = "USD",
    group_by: str = "product",
    filters: dict[str, list[str]] | None = None,
) -> dict:
    filters = filters or {}
    if not CACHE_ENABLED:
        return compute.build_report(region, currency, group_by, filters)

    key = f"{report_key(region, currency, group_by, filters)}:{invalidation.tag(region)}"
    report = store.load(key)
    if report is None:
        report = compute.build_report(region, currency, group_by, filters)
        store.save(key, report)
    return report
