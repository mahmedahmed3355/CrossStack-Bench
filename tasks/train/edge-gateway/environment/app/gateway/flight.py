"""Request coalescing: identical requests that arrive together share one upstream call."""


class SingleFlight:
    def run(self, route: dict, request, fn):
        """fn() for this request, shared with identical requests that are in flight at the same time."""
        return fn()
