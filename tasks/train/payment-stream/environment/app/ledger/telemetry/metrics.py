"""Metrics of the service, in the Prometheus text format."""

requests = {}
durations = {}

BUCKETS = (0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10)


def observe(method: str, path: str, status: int, seconds: float) -> None:
    requests[method, path, status] = requests.get((method, path, status), 0) + 1
    counts = durations.setdefault((method, path), [0] * len(BUCKETS))
    for index, bound in enumerate(BUCKETS):
        if seconds <= bound:
            counts[index] += 1
            break


def render() -> str:
    lines = []
    for (method, path, status), count in requests.items():
        lines.append(
            f'http_requests_total{{method="{method}",route="{path}",status="{status}"}} {count}'
        )
    for (method, path), counts in durations.items():
        for bound, count in zip(BUCKETS, counts):
            lines.append(
                "http_request_duration_seconds_bucket"
                f'{{method="{method}",route="{path}",le="{bound}"}} {count}'
            )
    return "\n".join(lines)
