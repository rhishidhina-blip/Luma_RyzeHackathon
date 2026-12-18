"""One bounded FIFO serving all seats."""
from concurrent.futures import ThreadPoolExecutor
from threading import Lock, Timer
from time import monotonic


class TutorQueue:
    def __init__(self, resolve, deliver, capacity=2, *, on_event=None):
        self._resolve = resolve
        self._deliver = deliver
        self._capacity = capacity
        self._executor = ThreadPoolExecutor(max_workers=1)
        self._lock = Lock()
        self._pending = set()
        self.events = []
        self._on_event = on_event

    def _record(self, status, request):
        row = (status, request.seat_id, request.request_id, monotonic())
        self.events.append(row)
        if self._on_event:
            self._on_event(row)

    def submit(self, request, *, resolve=None, deliver=None, expires=None, timeout=None):
        resolve = resolve or self._resolve
        deliver = deliver or self._deliver
        completed = False
        timer = None

        def claim_ready():
            nonlocal completed
            if completed:
                return False
            completed = True
            self._record("ready", request)
            return True

        def expire():
            with self._lock:
                ready = claim_ready()
            if ready:
                deliver(timeout())

        def run():
            try:
                with self._lock:
                    expired = completed or (expires is not None and monotonic() >= expires)
                result = timeout() if expired else resolve(request)
                if expires is not None and monotonic() >= expires and not expired:
                    result = timeout()
            except BaseException:
                with self._lock:
                    self._pending.remove(request.seat_id)
                raise
            with self._lock:
                ready = claim_ready()
                self._pending.remove(request.seat_id)
            if timer is not None:
                timer.cancel()
            if ready:
                deliver(result)

        with self._lock:
            if request.seat_id in self._pending or len(self._pending) >= self._capacity:
                return False
            self._pending.add(request.seat_id)
            self._record("requested", request)
            if expires is not None:
                timer = Timer(max(0, expires - monotonic()), expire)
                timer.daemon = True
                timer.start()
            try:
                self._executor.submit(run)
            except RuntimeError:
                if timer is not None:
                    timer.cancel()
                self._pending.remove(request.seat_id)
                return False
            return True

    def close(self):
        self._executor.shutdown()
