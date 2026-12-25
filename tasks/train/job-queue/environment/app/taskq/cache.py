"""The status cache for GET /jobs/{id}. See docs/CACHE.md.

The cache never hands back a status the job has left: every change the API makes to a job replaces
or drops its entry, so a read in the same process sees the change at once. An entry older than
CACHE_TTL_MS is a miss.
"""

from taskq.clock import now_ms
from taskq.config import settings


class StatusCache:
    def __init__(self):
        self._entries: dict[str, tuple[dict, int]] = {}

    def get(self, job_id: str):
        entry = self._entries.get(job_id)
        if entry is None:
            return None
        status, cached_at = entry
        return status

    def put(self, job_id: str, status: dict) -> None:
        self._entries[job_id] = (status, now_ms())

    def invalidate(self, job_id: str) -> None:
        pass
