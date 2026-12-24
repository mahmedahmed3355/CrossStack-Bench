"""Histograms: how many observations fell at or below each bound."""

from metrics.core import Family
from metrics.exposition import format_value

DEFAULT_BUCKETS = (0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0)


class HistogramChild:
    def __init__(self, bounds):
        self.bounds = bounds
        self.counts = [0] * len(bounds)
        self.sum = 0.0
        self.count = 0

    def observe(self, value: float) -> None:
        value = float(value)
        self.count += 1
        for i, bound in enumerate(self.bounds):
            if value < bound:
                self.counts[i] += 1
                break
        self.sum += value

    def snapshot(self):
        return list(self.counts), self.sum, self.count


class Histogram(Family):
    type = "histogram"

    def __init__(self, name, help, buckets=DEFAULT_BUCKETS, labelnames=(), registry=None):
        self.bounds = tuple(float(b) for b in buckets)
        super().__init__(name, help, labelnames, registry)

    def _new_child(self):
        return HistogramChild(self.bounds)

    def observe(self, value: float) -> None:
        self._only_child().observe(value)

    def collect(self) -> list:
        samples = []
        for labels, child in self._children_with_labels():
            counts, total, count = child.snapshot()
            for bound, n in zip(self.bounds, counts):
                samples.append((self.name + "_bucket", {**labels, "le": format_value(bound)}, float(n)))
            samples.append((self.name + "_sum", labels, total))
            samples.append((self.name + "_count", labels, float(count)))
        return samples
