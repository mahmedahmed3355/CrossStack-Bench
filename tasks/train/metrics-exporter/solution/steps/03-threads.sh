#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# Milestone threads: a lock per child for its numbers, a lock per metric for its children.
set -e

cat > /app/metrics/core.py <<'PY'
"""Metric families with labels, counters and gauges."""

import re
import threading

NAME = re.compile(r"[a-zA-Z_:][a-zA-Z0-9_:]*")
LABEL = re.compile(r"[a-zA-Z_][a-zA-Z0-9_]*")


class Family:
    """A named metric with fixed label names and one child per combination of label values."""

    type = "untyped"
    suffix = ""

    def __init__(self, name: str, help: str, labelnames=(), registry=None):
        if not isinstance(name, str) or not NAME.fullmatch(name):
            raise ValueError(f"invalid metric name {name!r}")
        self.name = name
        self.help = help
        self.labelnames = tuple(labelnames)
        for label in self.labelnames:
            if not isinstance(label, str) or not LABEL.fullmatch(label):
                raise ValueError(f"invalid label name {label!r}")
        if len(set(self.labelnames)) != len(self.labelnames):
            raise ValueError("label names repeat")
        self._children = {}
        self._lock = threading.Lock()   # guards _children
        if not self.labelnames:
            self._children[()] = self._new_child()
        if registry is not None:
            registry.register(self)

    def _new_child(self):
        raise NotImplementedError

    def labels(self, **values):
        if not self.labelnames:
            raise ValueError(f"{self.name} has no labels")
        if set(values) != set(self.labelnames):
            raise ValueError(f"{self.name} takes exactly the labels {', '.join(self.labelnames)}")
        key = tuple(str(values[label]) for label in self.labelnames)
        with self._lock:
            child = self._children.get(key)
            if child is None:
                child = self._children[key] = self._new_child()
        return child

    def _only_child(self):
        if self.labelnames:
            raise ValueError(f"{self.name} has labels; use .labels(...) first")
        return self._children[()]

    def _children_with_labels(self):
        with self._lock:
            children = list(self._children.items())
        for key, child in children:
            yield dict(zip(self.labelnames, key)), child

    def collect(self) -> list:
        """[(sample name, {label: value}, value)] for every child, in the order the children were made."""
        return [(self.name + self.suffix, labels, child.get()) for labels, child in self._children_with_labels()]


class Value:
    def __init__(self):
        self._value = 0.0
        self._lock = threading.Lock()

    def get(self) -> float:
        with self._lock:
            return self._value

    def add(self, amount: float) -> None:
        amount = float(amount)
        with self._lock:
            self._value += amount

    def set(self, value: float) -> None:
        value = float(value)
        with self._lock:
            self._value = value


class CounterChild(Value):
    def inc(self, amount: float = 1.0) -> None:
        if float(amount) < 0:
            raise ValueError("a counter only goes up")
        self.add(amount)


class GaugeChild(Value):
    def inc(self, amount: float = 1.0) -> None:
        self.add(amount)

    def dec(self, amount: float = 1.0) -> None:
        self.add(-float(amount))


class Counter(Family):
    """Only goes up."""

    type = "counter"
    suffix = "_total"

    def _new_child(self):
        return CounterChild()

    def inc(self, amount: float = 1.0) -> None:
        self._only_child().inc(amount)


class Gauge(Family):
    """Goes up and down."""

    type = "gauge"

    def _new_child(self):
        return GaugeChild()

    def inc(self, amount: float = 1.0) -> None:
        self._only_child().inc(amount)

    def dec(self, amount: float = 1.0) -> None:
        self._only_child().dec(amount)

    def set(self, value: float) -> None:
        self._only_child().set(value)
PY

cat > /app/metrics/histogram.py <<'PY'
"""Histograms: how many observations fell at or below each bound."""

import bisect
import math
import threading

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
        self._lock = threading.Lock()   # one observation at a time, and snapshots between them

    def observe(self, value: float) -> None:
        value = float(value)
        index = bisect.bisect_left(self.bounds, value)
        with self._lock:
            self.count += 1
            self.counts[index] += 1
            self.sum += value

    def snapshot(self):
        with self._lock:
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
