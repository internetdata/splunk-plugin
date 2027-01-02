"""The lookup endpoint while Splunk's KV store is down, as it is for about half a minute after a restart: python -m
unittest discover -s tests. Splunk's own libraries are stand-ins, since only a built add-on carries them."""

import contextlib
import json
import os
import shutil
import sys
import tempfile
import types
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "package", "bin"))


class HTTPError(Exception):
    def __init__(self, status):
        super().__init__("HTTP {}".format(status))
        self.status = status


def stand_ins():
    names = ("import_declare_test", "solnlib", "solnlib.log", "solnlib.conf_manager", "splunk", "splunk.persistconn",
             "splunk.persistconn.application", "splunklib", "splunklib.client", "splunklib.binding")
    modules = {name: types.ModuleType(name) for name in names}
    modules["solnlib"].log = mock.MagicMock()
    modules["solnlib"].conf_manager = modules["solnlib.conf_manager"]
    modules["splunk.persistconn.application"].PersistentServerConnectionApplication = object
    modules["splunklib"].client = modules["splunklib.client"]
    modules["splunklib.binding"].HTTPError = HTTPError
    return modules


with mock.patch.dict(sys.modules, stand_ins()):
    import internetdata_rh_lookup as endpoint
from internetdata_lock import Claims  # noqa: E402


class Store:
    """The KV store collection, answering each call named in `down` with that status."""

    def __init__(self, **down):
        self.down = down
        self.rows = {}

    def _call(self, name):
        if name in self.down:
            raise HTTPError(self.down[name])

    def batch_find(self, *queries):
        self._call("find")
        return [[self.rows[q["query"]["_key"]]] for q in queries if q["query"]["_key"] in self.rows]

    def batch_save(self, *rows):
        self._call("save")
        self.rows.update((row["_key"], row) for row in rows)

    def delete(self, query):
        self._call("delete")


class StoreDownTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, directory)
        self.handler = endpoint.LookupHandler.__new__(endpoint.LookupHandler)
        self.handler._purged = 0
        self.handler._claims = Claims(os.path.join(directory, "claims"))
        self.api = mock.Mock()
        self.api.lookup.side_effect = self.answer
        self.bad = set()

    def answer(self, ips, asns, domains, keep):
        results = {ip: {"ip": ip} for ip in ips if ip not in self.bad}
        if keep:
            keep([("ip", ip, answer) for ip, answer in results.items()])
        return results, {ip: endpoint.ApiError(400, "not an address") for ip in ips if ip in self.bad}

    def look_up(self, store):
        settings = {"api_key": "k", "cache_hours": 24}
        with mock.patch.object(endpoint, "_collection", return_value=store), \
                mock.patch.object(endpoint, "_api", return_value=self.api):
            return self.handler._lookup(settings, "token", "https://127.0.0.1:8089", {"ips": ["8.8.8.8", "1.1.1.1"]})

    def test_answers_with_no_store(self):
        store = Store(find=503, save=503, delete=503)
        for _ in range(2):
            self.assertEqual(sorted(self.look_up(store)["results"]), ["1.1.1.1", "8.8.8.8"])
        self.assertEqual(self.api.lookup.call_count, 2)

    def test_answers_when_the_store_goes_down_before_the_save(self):
        answer = self.look_up(Store(save=503, delete=503))
        self.assertEqual(sorted(answer["results"]), ["1.1.1.1", "8.8.8.8"])
        self.assertEqual(self.api.lookup.call_count, 1)

    def test_keeps_answers_while_the_store_is_up(self):
        store = Store()
        first = self.look_up(store)
        self.assertEqual(self.look_up(store), first)
        self.assertEqual(self.api.lookup.call_count, 1)
        self.assertEqual(json.loads(store.rows[endpoint.cache_key("k", "ip", "8.8.8.8")]["answer"]), {"ip": "8.8.8.8"})

    def test_waits_once_for_what_another_search_could_not_answer(self):
        self.bad = {"1.1.1.1"}
        store = Store()
        self.handler._claims = mock.Mock()
        theirs = {endpoint.cache_key("k", "ip", "1.1.1.1")}
        self.handler._claims.take.side_effect = lambda keys: contextlib.nullcontext((set(keys) - theirs, theirs))
        answer = self.look_up(store)
        self.assertEqual(answer["results"], {"8.8.8.8": {"ip": "8.8.8.8"}})
        self.assertEqual(answer["errors"], {"1.1.1.1": {"status": 400, "error": "not an address"}})
        self.assertEqual(self.handler._claims.wait.call_count, 1)

    def test_another_refusal_still_fails(self):
        with self.assertRaises(HTTPError):
            self.look_up(Store(find=403))
        self.api.lookup.assert_not_called()


if __name__ == "__main__":
    unittest.main()
