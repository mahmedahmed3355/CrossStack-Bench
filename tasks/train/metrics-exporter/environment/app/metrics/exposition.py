"""The Prometheus text exposition format, version 0.0.4."""

CONTENT_TYPE = "text/plain; version=0.0.4; charset=utf-8"


def format_value(value: float) -> str:
    return str(value)


def format_labels(labels: dict) -> str:
    if not labels:
        return ""
    return "{" + ",".join(f'{k}="{v}"' for k, v in sorted(labels.items())) + "}"


def expose(collectors) -> str:
    lines = []
    for collector in sorted(collectors, key=lambda c: c.name):
        lines.append(f"# HELP {collector.name} {collector.help}")
        lines.append(f"# TYPE {collector.name} {collector.type}")
        for name, labels, value in collector.collect():
            lines.append(f"{name}{format_labels(labels)} {format_value(value)}")
    return "\n".join(lines)
