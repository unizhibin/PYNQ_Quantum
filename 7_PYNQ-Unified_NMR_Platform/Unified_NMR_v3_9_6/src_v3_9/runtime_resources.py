"""Bounded memory admission and one heavy task per Python kernel.

Linux MemAvailable describes PS RAM, not the separate PL DDR. Reservations are
application-level admission checks, not a guarantee against another process
allocating RAM later. PYNQ CMA is checked separately before DMA allocation.
"""
from contextlib import contextmanager
from functools import wraps
from pathlib import Path
import threading

MIB = 1024 * 1024
SYSTEM_RESERVE_BYTES = 384 * MIB
MAX_WORKING_BYTES = 256 * MIB
MAX_DMA_BYTES = 32 * MIB
_lock = threading.RLock()
_local = threading.local()
_active = None


def memory_snapshot():
    result = dict(total_bytes=None, available_bytes=None, cma_free_bytes=None,
                  process_rss_bytes=None)
    try:
        rows = {}
        for line in Path('/proc/meminfo').read_text().splitlines():
            key, value = line.split(':', 1)
            rows[key] = int(value.split()[0]) * 1024
        result.update(total_bytes=rows.get('MemTotal'), available_bytes=rows.get('MemAvailable'),
                      cma_free_bytes=rows.get('CmaFree'))
    except (OSError, ValueError):
        pass
    try:
        import psutil
        vm = psutil.virtual_memory()
        if result['available_bytes'] is None:
            result.update(total_bytes=int(vm.total), available_bytes=int(vm.available))
        result['process_rss_bytes'] = int(psutil.Process().memory_info().rss)
    except (ImportError, OSError):
        pass
    # Container limits may be lower than host MemAvailable.
    for limit_path, current_path in (
        ('/sys/fs/cgroup/memory.max', '/sys/fs/cgroup/memory.current'),
        ('/sys/fs/cgroup/memory/memory.limit_in_bytes', '/sys/fs/cgroup/memory/memory.usage_in_bytes'),
    ):
        try:
            limit = int(Path(limit_path).read_text().strip())
            current = int(Path(current_path).read_text().strip())
            remaining = max(0, limit - current)
            if result['available_bytes'] is None or remaining < result['available_bytes']:
                result['available_bytes'] = remaining
            if result['total_bytes'] is None or limit < result['total_bytes']:
                result['total_bytes'] = limit
        except (OSError, ValueError):
            pass
    return result


def ensure_memory_budget(estimated_bytes, *, label='Operation'):
    required = int(estimated_bytes)
    if required < 0 or required > MAX_WORKING_BYTES:
        raise MemoryError(f'{label}: estimated working memory exceeds the {MAX_WORKING_BYTES // MIB} MiB per-task limit. Reduce data size.')
    snapshot = memory_snapshot()
    available = snapshot['available_bytes']
    if available is None:
        raise MemoryError(f'{label}: cannot determine available system RAM; allocation refused.')
    if available < required + SYSTEM_RESERVE_BYTES:
        raise MemoryError(f'{label}: needs {required / MIB:.1f} MiB plus {SYSTEM_RESERVE_BYTES // MIB} MiB system reserve; only {available / MIB:.1f} MiB available. Clear results or reduce data size.')
    return snapshot


def check_dma_budget(nbytes):
    nbytes = int(nbytes)
    if nbytes <= 0 or nbytes > MAX_DMA_BYTES:
        raise MemoryError(f'DMA buffer must be 1 byte to {MAX_DMA_BYTES // MIB} MiB. Reduce samples or RX repetitions.')
    snapshot = ensure_memory_budget(nbytes, label='DMA allocation')
    cma = snapshot['cma_free_bytes']
    if cma is not None and nbytes + 4 * MIB > cma:
        raise MemoryError('Insufficient free contiguous CMA memory for DMA; reduce samples or release idle buffers.')
    return snapshot


class TaskLease:
    def __init__(self, label):
        self.label = str(label)
        self._released = False
        self._thread_id = None

    def __enter__(self):
        with _lock:
            if self._released or _active is not self:
                raise RuntimeError('Task reservation has expired.')
            if self._thread_id is not None:
                raise RuntimeError('Task reservation is already executing.')
            self._thread_id = threading.get_ident()
            _local.lease = self
        return self

    def release(self):
        global _active
        with _lock:
            if self._released:
                return
            if self._thread_id is not None and self._thread_id != threading.get_ident():
                raise RuntimeError('An executing task may only be released by its worker.')
            if getattr(_local, 'lease', None) is self:
                _local.lease = None
            if _active is self:
                _active = None
            self._released = True

    def __exit__(self, *_):
        self.release()


def reserve_task(label, estimated_bytes=0):
    global _active
    with _lock:
        if _active is not None:
            raise RuntimeError(f'{_active.label} is still running. Stop or finish it before starting {label}.')
        if estimated_bytes:
            ensure_memory_budget(estimated_bytes, label=label)
        lease = TaskLease(label)
        _active = lease
        return lease


@contextmanager
def exclusive_task(label, estimated_bytes=0):
    # Nested hardware APIs in a scan/Auto-Shim worker share the outer reservation.
    lease = getattr(_local, 'lease', None)
    if lease is not None and lease is _active and not lease._released:
        if estimated_bytes:
            ensure_memory_budget(estimated_bytes, label=label)
        yield lease
    else:
        with reserve_task(label, estimated_bytes) as lease:
            yield lease


def guarded_task(label):
    def decorate(function):
        @wraps(function)
        def guarded(*args, **kwargs):
            with exclusive_task(label):
                return function(*args, **kwargs)
        return guarded
    return decorate


def active_task():
    with _lock:
        return None if _active is None else _active.label


def close_widget_tree(root):
    """Close owned widget children and traits, never the global widget registry."""
    seen = set()
    def close(widget):
        if widget is None or id(widget) in seen:
            return
        seen.add(id(widget))
        for child in getattr(widget, 'children', ()):
            close(child)
        for name in ('layout', 'style'):
            close(getattr(widget, name, None))
        closer = getattr(widget, 'close', None)
        if closer is not None:
            closer()
    close(root)
