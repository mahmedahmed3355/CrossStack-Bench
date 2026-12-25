"""Reading the change stream. Do not change.

The stream is a directory of segment files (segment-00000.jsonl, segment-00001.jsonl, ...), read in name
order; more segments may appear later, and a segment only ever grows at its end. Every line is one change
event; the position of an event is (segment index, line index), both counted from 0."""

import json
from pathlib import Path


def segments(source: str) -> list[Path]:
    return sorted(Path(source).glob("segment-*.jsonl"))


def read(source: str, start=(0, 0)):
    """Yield (position, event) for every complete line at or after `start`, in stream order. A last line
    without its line break is still being written and is not yielded yet."""
    first_segment, first_line = start
    for index, path in enumerate(segments(source)):
        if index < first_segment:
            continue
        lines = path.read_text().split("\n")
        complete = lines[:-1]
        for number, line in enumerate(complete):
            if index == first_segment and number < first_line:
                continue
            if line.strip():
                yield (index, number), json.loads(line)


def next_position(position):
    """The position right after `position`."""
    return (position[0], position[1] + 1)
