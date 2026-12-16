"""One lock for the lookup endpoint's processes on this host, so concurrent misses share one fetch.

splunkd runs a persistent REST handler as several processes under load, each serving one request at a time
(four requests at once were four processes, 2026-12-16), so two searches missing an address in the same moment
would each spend a lookup on it. The holder fetches and stores; a process that waited reads the cache again and
fetches only what is still missing.
"""

import os
import tempfile
import time
from contextlib import contextmanager

if os.name == "nt":
    import msvcrt
else:
    import fcntl

POLL = 0.05


@contextmanager
def host_lock(name, wait):
    """Holds the lock for the block, waiting up to `wait` seconds for it. Past that, or where its file can't be
    opened, the block runs without it: a stuck holder delays a search, never fails it."""
    try:
        handle = open(os.path.join(tempfile.gettempdir(), name + ".lock"), "a+")
    except OSError:
        yield False
        return
    with handle:
        held = _acquire(handle, wait)
        try:
            yield held
        finally:
            if held:
                _release(handle)


def _acquire(handle, wait):
    deadline = time.monotonic() + wait
    while True:
        try:
            if os.name == "nt":
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return True
        except OSError:
            if time.monotonic() >= deadline:
                return False
            time.sleep(POLL)


def _release(handle):
    if os.name == "nt":
        handle.seek(0)
        msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
    else:
        fcntl.flock(handle, fcntl.LOCK_UN)
