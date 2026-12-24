"""Micro-batching: requests that arrive together share a forward pass."""

import asyncio


class Batcher:
    def __init__(self, window_ms: float, max_rows: int):
        self.window = window_ms / 1000
        self.max_rows = max_rows
        self._queue: asyncio.Queue = asyncio.Queue()
        self._task: asyncio.Task | None = None

    async def start(self) -> None:
        self._task = asyncio.create_task(self._run())

    async def stop(self) -> None:
        self._task.cancel()

    async def submit(self, bundle, vectors: list[list[float]]) -> list[float]:
        """The scores of `vectors`, in the same order."""
        future = asyncio.get_running_loop().create_future()
        await self._queue.put((bundle, vectors, future))
        return await future

    async def _run(self) -> None:
        while True:
            requests = [await self._queue.get()]
            await asyncio.sleep(self.window)
            while not self._queue.empty():
                requests.append(self._queue.get_nowait())

            bundle = requests[0][0]
            rows = [row for _, vectors, _ in requests for row in vectors]
            scores = await asyncio.to_thread(bundle.forward, rows)
            for index, (_, vectors, future) in enumerate(requests):
                future.set_result(scores[index:index + len(vectors)])
