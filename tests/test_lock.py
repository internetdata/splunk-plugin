"""The lookup endpoint's processes share one fetch: python -m unittest discover -s tests"""

import errno
import multiprocessing
import os
import shutil
import sys
import tempfile
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "package", "bin"))

import internetdata_lock  # noqa: E402
from internetdata_lock import Claims, run_dir  # noqa: E402


def look_up(directory, cache, fetches, keys, start):
    """A lookup process as the endpoint runs one: claim, fetch and store what is free, then wait for the rest."""
    claims = Claims(directory)
    start.wait()
    missing = set(keys)
    deadline = time.monotonic() + 10
    while missing:
        with claims.take(missing) as (mine, theirs):
            for key in sorted(mine):
                if not os.path.exists(os.path.join(cache, key)):
                    with open(fetches, "a") as log:
                        log.write(key + "\n")
            time.sleep(0.2)
            for key in mine:
                open(os.path.join(cache, key), "w").close()
        claims.wait(theirs, deadline)
        missing = {key for key in theirs if not os.path.exists(os.path.join(cache, key))}


def hold(directory, keys, holding):
    with Claims(directory).take(keys):
        holding.set()
        time.sleep(30)


def full_disk(real):
    """open() on a disk with no room: a claim's text is refused at each flush, closing included."""

    def opened(path, *args, **kwargs):
        if str(path).endswith(".claim") and args and args[0] == "w+":
            real(path, "w").close()
            return real("/dev/full", "w")
        return real(path, *args, **kwargs)

    return opened


class ClaimsTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.claims = os.path.join(self.dir, "claims")

    def tearDown(self):
        shutil.rmtree(self.dir)

    def test_six_processes_that_share_addresses_fetch_each_once(self):
        cache = os.path.join(self.dir, "cache")
        os.mkdir(cache)
        fetches = os.path.join(self.dir, "fetches")
        start = multiprocessing.Event()
        workers = [multiprocessing.Process(target=look_up, args=(self.claims, cache, fetches,
                                                                 ["shared", "also", "own-%d" % n], start))
                   for n in range(6)]
        for worker in workers:
            worker.start()
        start.set()
        for worker in workers:
            worker.join(30)
        self.assertEqual([w.exitcode for w in workers], [0] * 6)
        with open(fetches) as log:
            self.assertEqual(sorted(log.read().split()), sorted(["shared", "also"] + ["own-%d" % n for n in range(6)]))
        self.assertEqual(os.listdir(self.claims), ["turn.lock"])

    def test_a_search_for_other_addresses_never_waits(self):
        with Claims(self.claims).take(["a", "b"]) as (mine, theirs):
            self.assertEqual((mine, theirs), ({"a", "b"}, set()))
            began = time.monotonic()
            with Claims(self.claims).take(["b", "c"]) as (mine, theirs):
                self.assertEqual((mine, theirs), ({"c"}, {"b"}))
            Claims(self.claims).wait(["c"], began + 5)
            self.assertLess(time.monotonic() - began, 1)

    def test_a_holder_that_outlasts_the_wait_delays_and_never_blocks(self):
        with Claims(self.claims).take(["a"]):
            began = time.monotonic()
            self.assertFalse(Claims(self.claims).wait(["a"], began + 0.3))
            self.assertGreaterEqual(time.monotonic() - began, 0.3)

    def test_a_process_that_was_killed_holds_nothing(self):
        holding = multiprocessing.Event()
        holder = multiprocessing.Process(target=hold, args=(self.claims, ["a"], holding))
        holder.start()
        self.assertTrue(holding.wait(10))
        with Claims(self.claims).take(["a"]) as (mine, theirs):
            self.assertEqual((mine, theirs), (set(), {"a"}))
        holder.kill()
        holder.join(10)
        with Claims(self.claims).take(["a"]) as (mine, theirs):
            self.assertEqual((mine, theirs), ({"a"}, set()))

    def test_a_directory_that_cannot_be_used_costs_a_lookup_and_no_search(self):
        blocked = os.path.join(self.dir, "a-file")
        open(blocked, "w").close()
        claims = Claims(os.path.join(blocked, "claims"))
        with claims.take(["a"]) as (mine, theirs):
            self.assertEqual((mine, theirs), ({"a"}, set()))
        claims.wait(["a"], time.monotonic() + 5)

    def test_a_file_system_without_locks_makes_nobody_wait(self):
        began = time.monotonic()
        with mock.patch.object(internetdata_lock.fcntl, "flock", side_effect=OSError(errno.ENOLCK, "No locks available")):
            with Claims(self.claims).take(["a"]) as (mine, theirs):
                self.assertEqual((mine, theirs), ({"a"}, set()))
            self.assertTrue(Claims(self.claims).wait(["a"], began + 5))
        self.assertLess(time.monotonic() - began, 1)

    def test_a_full_disk_fails_no_search(self):
        with mock.patch.object(internetdata_lock.json, "dumps", return_value="x" * 10):
            with mock.patch("builtins.open", side_effect=full_disk(open)):
                with Claims(self.claims).take(["a"]) as (mine, theirs):
                    self.assertEqual((mine, theirs), ({"a"}, set()))
        self.assertEqual(os.listdir(self.claims), ["turn.lock"])

    def test_claims_live_under_splunks_own_var_run(self):
        before = os.environ.get("SPLUNK_HOME")
        os.environ["SPLUNK_HOME"] = self.dir
        try:
            self.assertEqual(run_dir("internetdata"), os.path.join(self.dir, "var", "run", "internetdata"))
        finally:
            if before is None:
                del os.environ["SPLUNK_HOME"]
            else:
                os.environ["SPLUNK_HOME"] = before


if __name__ == "__main__":
    unittest.main()
