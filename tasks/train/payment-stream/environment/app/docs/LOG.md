# The log

Topics on disk, split into partitions. Many processes append and read at the same time.

## Files

```
<DATA_DIR>/log/<topic>/topic.json                      {"partitions": 4}
<DATA_DIR>/log/<topic>/<partition>/<first offset>.seg  first offset with 20 digits
```

A segment holds records one after the other. All numbers are unsigned and big-endian.

| Field | Bytes | |
| --- | --- | --- |
| length | 4 | number of bytes after the CRC |
| crc | 4 | CRC-32 (`zlib.crc32`) of everything after the CRC |
| offset | 8 | |
| timestamp | 8 | milliseconds since 1970 |
| key length | 2 | |
| key | key length | UTF-8 |
| value | the rest | |

You may add other files next to these, but readers and writers must work on a log that has only them.

## Rules

- The partition of a record is `zlib.crc32(key) % partitions`. Every process agrees on it.
- Offsets of a partition start at 0 and have no gaps. The number of partitions of a topic never changes.
- A new segment starts when the current one is not empty and the record would make it larger than
  `SEGMENT_BYTES`.
- Any number of processes may append to the same topic at the same time, also to one that does not exist yet.
  When `append` returns, the record is on disk (`fsync`).
- A process can die in the middle of an append. What it leaves is an incomplete record at the end of the newest
  segment: the file ends too early, or the last record of the file has a wrong CRC. Readers treat it as not
  there. The next append removes it and takes over its offset.
- Any other damage is an error: a wrong CRC that is followed by more data, or a damaged record in an older
  segment. It is never skipped silently.
- Reading below the first offset that still exists starts at that one. Reading at or after the end gives nothing.

## Command line

`python -m ledger.log <command>`

| Command | Result |
| --- | --- |
| `append TOPIC` | Reads JSON lines `{"key", "value", "timestamp"}` from stdin (`timestamp` is optional, both others are strings) and prints `{"appended": <number>}` |
| `read TOPIC --partition P [--from N] [--limit N]` | One JSON line per record: `{"offset", "timestamp", "key", "value"}` |
| `info TOPIC` | `[{"partition", "start", "end", "segments", "bytes"}, ...]`; `end` is the offset the next record gets, `bytes` the size of the complete records |
| `verify TOPIC` | `{"ok": true, "records": <number>}`, or `{"ok": false, "errors": [{"partition", "segment", "position"}]}` with the byte position of the first damaged record of every damaged segment |
| `retain TOPIC --before MS` | Deletes old segments and prints `{"deleted": <number>}` |

- `retain` deletes a segment when all its records are older than `MS` (by their timestamp). It works from the
  oldest segment on and stops at the first one it must keep. The newest segment always stays, so offsets go on.
- `append` checks a line before it writes it. At the first invalid line it stops with exit code 2; the lines
  before it are in the log.
- Exit codes: 0 done, 2 wrong usage or invalid input, 4 no such topic or partition (not for `append`), 5 damaged
  (`read` prints the records before the damage first; also for `verify`).
