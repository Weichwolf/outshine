"""Complete offscreen frames in submission order with at most one newer pose queued."""

from time import perf_counter


class FrameSlot:
    """Own one output index and the queries that fence its completed passes."""

    def __init__(self, ctx, index):
        self.index = index
        self.ctx = ctx
        self.queries = {}
        self.active = {}

    def begin(self):
        self.active.clear()
        return self.measure

    def measure(self, name):
        if name not in self.queries:
            self.queries[name] = self.ctx.query(time=True)
        self.active[name] = self.queries[name]
        return self.queries[name]

    def results(self):
        gpu_ms = {f"{name}_gpu_ms": query.elapsed * 1e-6 for name, query in self.active.items()}
        # GL elapsed queries cannot nest. Keep the aggregate for existing benchmarks.
        for prefix, name in (("probe_", "probes"), ("diffuse_", "diffuse")):
            passes = [value for key, value in gpu_ms.items() if key.startswith(prefix)]
            if passes:
                gpu_ms[f"{name}_gpu_ms"] = sum(passes)
        gpu_ms["opaque_gpu_ms"] = sum(
            gpu_ms.get(key, 0.) for key in ("probes_gpu_ms", "camera_depth_gpu_ms", "camera_colour_gpu_ms")
        )
        return gpu_ms


class ResidentFrames:
    """Draw a single pose or overlap submission and completion for a sequence."""

    SLOTS = 2

    def __init__(self, ctx, draw):
        self._ctx = ctx
        self._draw = draw
        self._slots = tuple(FrameSlot(ctx, i) for i in range(self.SLOTS))
        self._running = False

    def _submit(self, slot, look, offset):
        start = perf_counter()
        display, metrics = self._draw(look, offset_east_north_m=offset, frame=slot)
        return slot, start, display, metrics

    def _complete(self, pending, *, last):
        slot, start, display, metrics = pending
        before = perf_counter()
        if last:
            self._ctx.finish()
        # Reading the elapsed query for the final display pass waits for that
        # frame. A global finish here would wait for the newer pose as well.
        metrics.update(slot.results())
        now = perf_counter()
        metrics["drain_ms"] = (now - before) * 1000
        metrics["latency_ms"] = (now - start) * 1000
        return display, metrics

    def __call__(self, look, *, offset_east_north_m=None):
        if self._running:
            raise RuntimeError("A resident sequence is still using the frame slots")
        return self._complete(self._submit(self._slots[0], look, offset_east_north_m), last=True)

    def sequence(self, poses):
        """Yield completed views for (look, offset) pairs. Read each before advancing."""
        if self._running:
            raise RuntimeError("A resident sequence is still using the frame slots")
        self._running = True
        pending = None
        try:
            for index, (look, offset) in enumerate(poses):
                slot = self._slots[index % self.SLOTS]
                submitted = self._submit(slot, look, offset)
                if pending is not None:
                    yield self._complete(pending, last=False)
                pending = submitted
            if pending is not None:
                result = self._complete(pending, last=True)
                pending = None
                yield result
        finally:
            if pending is not None:
                self._ctx.finish()
            self._running = False
