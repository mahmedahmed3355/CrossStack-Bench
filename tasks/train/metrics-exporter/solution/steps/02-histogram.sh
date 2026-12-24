#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# Milestone histogram: checked bounds with +Inf at the end, inclusive and cumulative bucket counts.
set -e

cat > /app/metrics/histogram.py <<'PY'
"""Histograms: how many observations fell at or below each bound."""

import bisect
import math

from metrics.core import Family
from metrics.exposition import format_value

DEFAULT_BUCKETS = (0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0)


def make_bounds(buckets) -> tuple:
    bounds = [float(b) for b in buckets]
    if not bounds or any(math.isnan(b) for b in bounds):
        raise ValueError("a histogram needs bucket bounds that are numbers")
    if any(b >= c for b, c in zip(bounds, bounds[1:])):
        raise ValueError("bucket bounds must be strictly increasing")
    if bounds[-1] != math.inf:
        bounds.append(math.inf)
    return tuple(bounds)


class HistogramChild:
    """counts[i] holds the observations in (bounds[i-1], bounds[i]]; collect() adds them up."""

    def __init__(self, bounds):
        self.bounds = bounds
        self.counts = [0] * len(bounds)
        self.sum = 0.0
        self.count = 0

    def observe(self, value: float) -> None:
        value = float(value)
        self.count += 1
        self.counts[bisect.bisect_left(self.bounds, value)] += 1
        self.sum += value

    def snapshot(self):
        return list(self.counts), self.sum, self.count


class Histogram(Family):
    type = "histogram"

    def __init__(self, name, help, buckets=DEFAULT_BUCKETS, labelnames=(), registry=None):
        if "le" in tuple(labelnames):
            raise ValueError("le is reserved for the bucket bound")
        self.bounds = make_bounds(buckets)
        super().__init__(name, help, labelnames, registry)

    def _new_child(self):
        return HistogramChild(self.bounds)

    def observe(self, value: float) -> None:
        self._only_child().observe(value)

    def collect(self) -> list:
        samples = []
        for labels, child in self._children_with_labels():
            counts, total, count = child.snapshot()
            cumulative = 0
            for bound, n in zip(self.bounds, counts):
                cumulative += n
                samples.append((self.name + "_bucket", {**labels, "le": format_value(bound)}, float(cumulative)))
            samples.append((self.name + "_sum", labels, total))
            samples.append((self.name + "_count", labels, float(count)))
        return samples
PY
