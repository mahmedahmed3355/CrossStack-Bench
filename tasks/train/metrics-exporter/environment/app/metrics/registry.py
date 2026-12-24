"""The registry holds the metric families that one /metrics page shows."""

from metrics.exposition import expose


class Registry:
    def __init__(self):
        self._collectors = {}

    def register(self, collector) -> None:
        """Anything with `name`, `help`, `type` and `collect()` can be registered."""
        if collector.name in self._collectors:
            raise ValueError(f"a metric named {collector.name!r} is already registered")
        self._collectors[collector.name] = collector

    def collectors(self) -> list:
        return list(self._collectors.values())

    def expose(self) -> str:
        return expose(self.collectors())
