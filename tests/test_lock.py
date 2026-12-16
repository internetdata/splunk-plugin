"""The lookup endpoint's processes share one fetch: python -m unittest discover -s tests"""

import multiprocessing
import os
import sys
import tempfile
import time
import unittest
import uuid

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "package", "bin"))

from internetdata_lock import host_lock  # noqa: E402


def miss_and_fetch(name, cache, fetches, start):
    """A lookup process: a cache miss, then the fetch, unless the holder before it stored the answer."""
    start.wait()
    with host_lock(name, 10):
        if not os.path.exists(cache):
            with open(fetches, "a") as log:
                log.write("fetch\n")
            time.sleep(0.2)
            with open(cache, "w") as answer:
                answer.write("answer")


class LockTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.name = "internetdata_test_" + uuid.uuid4().hex

    def tearDown(self):
        for name in os.listdir(self.dir):
            os.remove(os.path.join(self.dir, name))
        os.rmdir(self.dir)
        lock = os.path.join(tempfile.gettempdir(), self.name + ".lock")
        if os.path.exists(lock):
            os.remove(lock)

    def test_six_processes_missing_at_once_fetch_once(self):
        cache = os.path.join(self.dir, "cache")
        fetches = os.path.join(self.dir, "fetches")
        start = multiprocessing.Event()
        workers = [multiprocessing.Process(target=miss_and_fetch, args=(self.name, cache, fetches, start))
                   for _ in range(6)]
        for worker in workers:
            worker.start()
        start.set()
        for worker in workers:
            worker.join(30)
        self.assertEqual([w.exitcode for w in workers], [0] * 6)
        with open(fetches) as log:
            self.assertEqual(log.read().count("fetch"), 1)

    def test_a_holder_that_outlasts_the_wait_delays_and_never_blocks(self):
        with host_lock(self.name, 1) as held:
            self.assertTrue(held)
            began = time.monotonic()
            with host_lock(self.name, 0.3) as second:
                self.assertFalse(second)
            self.assertGreaterEqual(time.monotonic() - began, 0.3)


if __name__ == "__main__":
    unittest.main()
