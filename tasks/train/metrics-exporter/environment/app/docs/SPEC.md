# metrics: specification

A small library for the metrics of a Python service, shown on a `/metrics` page in the Prometheus text
exposition format (version 0.0.4). `python -m metrics.serve` runs a demo page.

## API

```python
from metrics import Registry, Counter, Gauge, Histogram

registry = Registry()
requests = Counter("http_requests", "Requests handled.", ["method", "code"], registry=registry)
requests.labels(method="GET", code="200").inc()
in_flight = Gauge("in_flight", "Requests being handled.", registry=registry)
in_flight.inc(); in_flight.dec(); in_flight.set(3)
latency = Histogram("latency_seconds", "Time per request.", buckets=(0.1, 0.5, 1), registry=registry)
latency.observe(0.3)
page = registry.expose()
```

- `Counter`, `Gauge` and `Histogram` take `(name, help, labelnames=(), registry=None)`; `Histogram` takes
  `buckets` after `help`. With a registry they register themselves.
- A metric name matches `[a-zA-Z_:][a-zA-Z0-9_:]*` and a label name `[a-zA-Z_][a-zA-Z0-9_]*`; anything
  else is a `ValueError` when the metric is made. So is a name that is already registered.
- A metric with label names has one *child* per combination of label values. `labels(**values)` takes
  exactly the label names, no more and no fewer (otherwise `ValueError`), turns the values into strings with
  `str()` and returns the child, the same one every time for the same values. A metric without label names
  has a single child from the start, and its methods (`inc`, `set`, `observe`, ...) act on it. Calling those
  methods on a metric with label names is a `ValueError`.
- A counter only goes up: `inc(amount=1)` with a negative amount is a `ValueError`, and changes nothing.
- `collect()` returns the samples of a metric as a list of `(sample name, {label: value}, float value)`,
  children in the order they were first made, labels in the order of the label names. A counter's samples
  are named `<name>_total`; a gauge's are named `<name>`. Histograms are below.
- `Registry.register(collector)` takes any object with `name`, `help`, `type` and `collect()`.

## Histograms

- `buckets` are upper bounds, strictly increasing (otherwise `ValueError`); `float("inf")` is added at the
  end when it is not the last one. The default is `(0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10)`.
  `le` cannot be a label name (`ValueError`).
- For every child, `collect()` gives one `<name>_bucket` sample per bound, with the child's labels and then
  `le`, the bound formatted like a value (below). Its value is the number of observations **less than or
  equal to** the bound, so the counts never go down and the `+Inf` one counts every observation. Then
  `<name>_sum` (the sum of the observations) and `<name>_count` (how many there were).

## Text format

`Registry.expose()` returns, for each metric in the order they were registered:

```
# HELP <name> <help>
# TYPE <name> <counter|gauge|histogram>
<sample name>{<label>="<value>",...} <value>
```

- Every line ends with `\n`, the last one too; an empty registry gives an empty string.
- In the help text, `\` is written `\\` and a line break `\n`. In label values, `\` is written `\\`, `"` is
  written `\"` and a line break `\n`.
- Labels keep the order of `collect()`. A sample without labels has no braces.
- A value is written as Python's `repr(float(value))` (`3.0`, `0.25`, `1e-05`), except `+Inf`, `-Inf` and
  `NaN`.

## Threads

Every method may be called from many threads at once (the demo does this). Nothing is lost: N calls of
`inc()` add exactly N, and two threads asking for the same new label values get the same child.
`collect()` and `expose()` may run while other threads update the metrics and make new children; they never
fail, and each child they show is a consistent snapshot: a histogram's buckets, sum and count describe the
same observations.
