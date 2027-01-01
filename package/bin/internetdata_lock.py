"""Claims on the addresses a lookup is fetching, so concurrent misses on this host share one fetch.

splunkd runs a persistent REST handler as several processes under load, each serving one request at a time
(four requests at once were four processes, 2026-12-16), so two searches missing an address in the same moment
would each spend a lookup on it. Each process claims what it is about to fetch and leaves alone what another
has claimed, so a search waits only for the addresses it shares and never for somebody else's.

A claim is a file naming its keys, locked for as long as its process works on them. The system lets go of the
lock when the process ends, however it ends, so a claim nobody holds is swept away by whoever comes next.
"""

import json
import os
import tempfile
import time
import uuid
from contextlib import contextmanager

if os.name == "nt":
    import msvcrt
else:
    import fcntl

POLL = 0.05
# How long a process waits for its turn at the claims, which each holds for milliseconds.
TURN = 10
# Windows keeps others from reading a byte that is locked, so the one locked is far past any claim's text.
LOCKED_BYTE = 1 << 30


def run_dir(name):
    """A directory of the add-on's own under Splunk's var/run, which no other user of the host can write to."""
    home = os.environ.get("SPLUNK_HOME")
    base = os.path.join(home, "var", "run") if home else tempfile.gettempdir()
    return os.path.join(base, name)


class Claims:
    def __init__(self, directory):
        self._dir = directory

    @contextmanager
    def take(self, keys):
        """Claims for the block those of `keys` that no other process holds, and yields them and the ones another
        does. Where the directory can't be used, every key is the caller's: a fault here costs a lookup twice,
        and never fails a search."""
        handle = path = None
        mine, theirs = set(keys), set()
        try:
            os.makedirs(self._dir, mode=0o700, exist_ok=True)
            with self._turn() as turn:
                if turn:
                    theirs = mine & self._held()
                    mine -= theirs
                    if mine:
                        path = os.path.join(self._dir, uuid.uuid4().hex + ".claim")
                        handle = open(path, "w+")
                        handle.write(json.dumps(sorted(mine)))
                        handle.flush()
                        _try_lock(handle)
        except OSError:
            pass
        try:
            yield mine, theirs
        finally:
            if handle is not None:
                try:
                    # Closing lets go of the lock, and writes what a full disk refused once already.
                    handle.close()
                except OSError:
                    pass
                _remove(path)

    def wait(self, keys, deadline):
        """Waits until no other process holds any of `keys`, or until `deadline`, on the monotonic clock. False when
        one still did then."""
        while time.monotonic() < deadline:
            try:
                with self._turn() as turn:
                    if turn and not self._held() & set(keys):
                        return True
            except OSError:
                return True
            time.sleep(POLL * 2)
        return False

    @contextmanager
    def _turn(self):
        with open(os.path.join(self._dir, "turn.lock"), "a+") as handle:
            deadline = time.monotonic() + TURN
            while not _try_lock(handle):
                if time.monotonic() >= deadline:
                    yield False
                    return
                time.sleep(POLL)
            yield True

    def _held(self):
        """Every key claimed by a process still at work, asked for only in one's own turn."""
        held = set()
        for name in os.listdir(self._dir):
            if not name.endswith(".claim"):
                continue
            path = os.path.join(self._dir, name)
            try:
                with open(path, "r+") as handle:
                    if not _try_lock(handle):
                        held.update(json.loads(handle.read()))
                        continue
            except (OSError, ValueError):
                continue
            _remove(path)
        return held


def _try_lock(handle):
    """Whether the file's lock was free, and is now this handle's until it is closed. A file system that has no
    locks raises, rather than look like a holder that never lets go."""
    try:
        if os.name == "nt":
            handle.seek(LOCKED_BYTE)
            try:
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            finally:
                handle.seek(0)
        else:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return True
    except (BlockingIOError, PermissionError):
        return False


def _remove(path):
    try:
        os.remove(path)
    except OSError:
        pass
