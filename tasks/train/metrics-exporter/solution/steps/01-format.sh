#!/bin/bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
# Milestone format: the text format of SPEC.md, counter names and the checks on names, labels and amounts.
set -e

cat > /app/metrics/exposition.py <<'PY'
"""The Prometheus text exposition format, version 0.0.4."""

import math

CONTENT_TYPE = "text/plain; version=0.0.4; charset=utf-8"


def format_value(value: float) -> str:
    value = float(value)
    if math.isnan(value):
        return "NaN"
    if math.isinf(value):
        return "+Inf" if value > 0 else "-Inf"
    return repr(value)


def escape_help(text: str) -> str:
    return text.replace("\\", "\\\\").replace("\n", "\\n")


def escape_label_value(text: str) -> str:
    return text.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")


def format_labels(labels: dict) -> str:
    if not labels:
        return ""
    return "{" + ",".join(f'{k}="{escape_label_value(v)}"' for k, v in labels.items()) + "}"


def expose(collectors) -> str:
    lines = []
    for collector in collectors:
        lines.append(f"# HELP {collector.name} {escape_help(collector.help)}")
        lines.append(f"# TYPE {collector.name} {collector.type}")
        for name, labels, value in collector.collect():
            lines.append(f"{name}{format_labels(labels)} {format_value(value)}")
    return "".join(line + "\n" for line in lines)
PY

cat > /app/metrics/core.py <<'PY'
"""Metric families with labels, counters and gauges."""

import re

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
        return [(self.name + self.suffix, labels, child.get()) for labels, child in self._children_with_labels()]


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
