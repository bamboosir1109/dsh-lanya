"""Small process-local caches for verified read-only projections, never permits.

Callers must recheck source access, identity and owner bindings for every key.
Only JSON metadata is retained; errors and oversized values are not cached.
"""
from collections import OrderedDict
import json
import threading
import time


class ReadCache:
    UNCHANGED = object()

    def __init__(self, *, ttl=5, entries=4, max_bytes=8 * 1024 * 1024, max_wait=10, clock=time.monotonic):
        self.ttl, self.entries, self.max_bytes, self.clock = ttl, entries, max_bytes, clock
        self.max_wait = max_wait
        self._condition = threading.Condition()
        self._values = OrderedDict()
        self._building = False

    def get(self, key, build, *, revision=None):
        """A revisioned builder may verify a *copy* of the preceding projection.

        The key still includes all access/owner bindings. A different revision
        is a miss, never stale success. Only a completed build replaces it.
        """
        # One builder per cache bounds concurrent decompression and allocation.
        # Other cache instances and cheap endpoints remain independent.
        deadline = time.monotonic() + self.max_wait
        with self._condition:
            while True:
                cached = self._values.get(key)
                if cached and cached[2] == revision and 0 <= self.clock() - cached[0] <= self.ttl:
                    self._values.move_to_end(key)
                    return json.loads(cached[1])
                if not self._building:
                    self._building = True
                    break
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError('projection_busy')
                self._condition.wait(remaining)
        try:
            if revision is None:
                value = build()
            else:
                previous = json.loads(cached[1]) if cached and cached[2] is not None else {}
                value = build(previous)
            if value is self.UNCHANGED:
                # Explicit whole-source revalidation by a revisioned builder.
                # Return a fresh copy, never any mutations to its scratch copy.
                if revision is None or not cached or cached[2] is None:
                    raise ValueError('missing_verified_projection')
                with self._condition:
                    self._values[key] = (self.clock(), cached[1], revision)
                    self._values.move_to_end(key)
                return json.loads(cached[1])
            encoded = bytearray()
            for chunk in json.JSONEncoder(ensure_ascii=True, allow_nan=False, separators=(',', ':')).iterencode(value):
                if len(encoded) + len(chunk) > self.max_bytes:
                    return value
                encoded.extend(chunk.encode('ascii'))
            with self._condition:
                self._values[key] = (self.clock(), encoded, revision)
                self._values.move_to_end(key)
                while len(self._values) > self.entries:
                    self._values.popitem(last=False)
            return json.loads(encoded)
        finally:
            with self._condition:
                self._building = False
                self._condition.notify_all()
