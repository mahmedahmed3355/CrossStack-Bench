"""Metric families with labels, counters and gauges."""

import re

NAME = re.compile(r"[a-zA-Z_:][a-zA-Z0-9_:]*")
LABEL = re.compile(r"[a-zA-Z_][a-zA-Z0-9_]*")


class Family:
    """A named metric with fixed label names and one child per combination of label values."""

    type = "untyped"

    def __init__(self, name: str, help: str, labelnames=(), registry=None):
        self.name = name
        self.help = help
        self.labelnames = tuple(labelnames)
        for label in self.labelnames:
            if not LABEL.fullmatch(label):
                raise ValueError(f"invalid label name {label!r}")
        self._children = {}
        if not self.labelnames:
            self._children[()] = self._new_child()
        if registry is not None:
            registry.register(self)

    def _new_child(self):
        raise NotImplementedError

    def labels(self, **values):
        key = tuple(str(values.get(label, "")) for label in self.labelnames)
        if key not in self._children:
            self._children[key] = self._new_child()
        return self._children[key]

    def _only_child(self):
        if self.labelnames:
            raise ValueError(f"{self.name} has labels; use .labels(...) first")
        return self._children[()]

    def _children_with_labels(self):
        for key, child in self._children.items():
            yield dict(zip(self.labelnames, key)), child

    def collect(self) -> list:
        """[(sample name, {label: value}, value)] for every child, in the order the children were made."""
        return [(self.name, labels, child.get()) for labels, child in self._children_with_labels()]


class Value:
    def __init__(self):
        self._value = 0.0

    def get(self) -> float:
        return self._value

    def add(self, amount: float) -> None:
        value = self._value
        self._value = value + float(amount)

    def set(self, value: float) -> None:
        self._value = float(value)


class CounterChild(Value):
    def inc(self, amount: float = 1.0) -> None:
        self.add(amount)


class GaugeChild(Value):
    def inc(self, amount: float = 1.0) -> None:
        self.add(amount)

    def dec(self, amount: float = 1.0) -> None:
        self.add(-amount)


class Counter(Family):
    """Only goes up."""

    type = "counter"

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
