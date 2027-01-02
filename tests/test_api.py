"""The API client against a stand-in for InternetData's API, on the standard library alone, so the suite runs on
Splunk 9's Python 3.9 as on Splunk 10's 3.13: python -m unittest discover -s tests"""

import json
import os
import socket
import sys
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "package", "bin"))

import internetdata_api  # noqa: E402
from internetdata_api import Api, ApiError, cache_key  # noqa: E402

ANSWERS = {
    "8.8.8.8": {"ip": "8.8.8.8", "location": {"country": "US"}, "asn": {"asn": 15169, "name": "Google LLC"}},
    "1.1.1.1": {"ip": "1.1.1.1", "location": {"country": "AU"}, "asn": {"asn": 13335, "name": "Cloudflare, Inc."}},
}


class StandIn(BaseHTTPRequestHandler):
    """Answers as the API does: a batch only for a paid key, a 401 for a wrong one. Other keys: "flaky" fails
    each path's first request with a 503, "throttled" refuses it with a 429 and Retry-After 0, "slow" refuses
    every request with Retry-After 30, "spent" with a 429 and no Retry-After, and "paid-spent" every batch
    after the first. "late" answers a batch after a second, "one-bad" fails 8.8.4.4 alone and "down" everything, each
    with a 503, and "paced" refuses each path's first request with Retry-After 0.25. "first-502" and "first-lost" fail the first
    batch, by a 502 and by hanging up, and "all-502" every one."""

    seen = []

    def do_GET(self):
        self.seen.append(("GET", self.path, dict(self.headers)))
        key = self.headers.get("Authorization")
        first = [p for m, p, _ in self.seen].count(self.path) == 1
        if key == "Bearer wrong":
            return self._send(401, {"error": "invalid API key"})
        if key == "Bearer spent":
            return self._send(429, {"error": "quota used"})
        if key == "Bearer slow":
            return self._send(429, {"error": "slow down"}, {"Retry-After": "30"})
        if first and key == "Bearer flaky":
            return self._send(503, {"error": "unavailable"})
        if first and key == "Bearer throttled":
            return self._send(429, {"error": "slow down"}, {"Retry-After": "0"})
        if key == "Bearer down" or (key == "Bearer one-bad" and self.path == "/8.8.4.4"):
            return self._send(503, {"error": "unavailable"})
        if first and key == "Bearer paced":
            return self._send(429, {"error": "slow down"}, {"Retry-After": "0.25"})
        if key == "Bearer paced":
            return self._send(200, {"ip": self.path.lstrip("/")})
        if self.path == "/api/v1/entitlement":
            return self._send(200, {"plan": {"name": "Free"}, "usage": {"requests": 3, "quota": 100}})
        ip = self.path.lstrip("/")
        if ip in ANSWERS:
            return self._send(200, ANSWERS[ip])
        return self._send(400, {"error": "not an IP address"})

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.seen.append(("POST", self.path, dict(self.headers)))
        key = self.headers.get("Authorization")
        if key == "Bearer paid-spent" and len(self.seen) > 1:
            return self._send(429, {"error": "quota used"})
        if key == "Bearer late":
            time.sleep(1)
        if key == "Bearer all-502" or (key == "Bearer first-502" and len(self.seen) == 1):
            return self._send(502, {"error": "bad gateway"})
        if key == "Bearer first-lost" and len(self.seen) == 1:
            return self.connection.close()
        if key not in ("Bearer paid", "Bearer paid-spent", "Bearer late", "Bearer first-502", "Bearer first-lost"):
            return self._send(402, {"error": "POST /batch needs a paid plan"})
        results = {ip: ANSWERS[ip] for ip in body.get("ips", []) if ip in ANSWERS}
        errors = {ip: {"status": 400, "error": "not an IP address"} for ip in body.get("ips", []) if ip not in ANSWERS}
        return self._send(200, {"results": results, "errors": errors})

    def _send(self, status, body, headers=None):
        data = json.dumps(body).encode()
        self.send_response(status)
        for name, value in (headers or {}).items():
            self.send_header(name, value)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        try:
            self.end_headers()
            self.wfile.write(data)
        except OSError:
            pass  # a client that gave up waiting

    def log_message(self, *args):
        pass


class ApiTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.no_backoff = mock.patch.object(internetdata_api, "BACKOFF", 0)
        cls.no_backoff.start()
        cls.server = HTTPServer(("127.0.0.1", 0), StandIn)
        cls.base = "http://127.0.0.1:{}".format(cls.server.server_port)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.no_backoff.stop()

    def setUp(self):
        StandIn.seen.clear()

    def test_names_the_add_on_first_in_the_user_agent(self):
        Api("free", "1.2.3", base=self.base).entitlement()
        self.assertEqual(StandIn.seen[0][2]["User-Agent"], "internetdata-splunk/1.2.3")
        self.assertEqual(StandIn.seen[0][2]["Authorization"], "Bearer free")

    def test_a_paid_key_looks_up_many_in_one_batch(self):
        results, errors = Api("paid", "1", base=self.base).lookup(ips=["8.8.8.8", "1.1.1.1", "nope"])
        self.assertEqual(sorted(results), ["1.1.1.1", "8.8.8.8"])
        self.assertEqual(errors["nope"].message, "not an IP address")
        self.assertEqual([m for m, _, _ in StandIn.seen], ["POST"])

    def test_a_key_without_batch_looks_each_up_on_its_own(self):
        api = Api("free", "1", base=self.base)
        results, errors = api.lookup(ips=["8.8.8.8", "1.1.1.1", "nope"])
        self.assertEqual(results["1.1.1.1"]["asn"]["name"], "Cloudflare, Inc.")
        self.assertEqual(errors["nope"].status, 400)
        # The 402 is remembered, so the next call goes straight to single lookups.
        StandIn.seen.clear()
        api.lookup(ips=["8.8.8.8", "1.1.1.1"])
        self.assertNotIn("POST", [m for m, _, _ in StandIn.seen])

    def test_a_refused_key_fails_in_the_apis_words(self):
        with self.assertRaises(ApiError) as caught:
            Api("wrong", "1", base=self.base).lookup(ips=["8.8.8.8", "1.1.1.1"])
        self.assertEqual(caught.exception.status, 401)
        self.assertEqual(caught.exception.message, "invalid API key")

    def test_an_unreachable_api_is_status_0(self):
        with self.assertRaises(ApiError) as caught:
            Api("free", "1", timeout=2, base="http://127.0.0.1:9").entitlement()
        self.assertEqual(caught.exception.status, 0)
        self.assertIn("couldn't be reached", caught.exception.message)

    def test_a_server_error_is_sent_again(self):
        results, errors = Api("flaky", "1", base=self.base).lookup(ips=["8.8.8.8"])
        self.assertEqual(results["8.8.8.8"]["asn"]["name"], "Google LLC")
        self.assertEqual(len(StandIn.seen), 2)

    def test_a_throttle_is_waited_out(self):
        results, errors = Api("throttled", "1", base=self.base).lookup(ips=["8.8.8.8", "1.1.1.1"])
        self.assertEqual(sorted(results), ["1.1.1.1", "8.8.8.8"])
        self.assertEqual(errors, {})

    def test_a_throttle_longer_than_the_bound_stops_the_lookup(self):
        api = Api("slow", "1", base=self.base, throttle_budget=5)
        results, errors = api.lookup(ips=["8.8.8.8", "1.1.1.1"])
        self.assertEqual(results, {})
        self.assertEqual({e.message for e in errors.values()}, {"slow down"})
        self.assertEqual(sorted(errors), ["1.1.1.1", "8.8.8.8"])

    def test_the_bound_on_throttles_starts_again_at_each_answer(self):
        # Three waits of 0.25 s, one after another, within a bound of 0.4 s each.
        ips = ["9.9.9.1", "9.9.9.2", "9.9.9.3"]
        with mock.patch.object(internetdata_api, "WORKERS", 1):
            results, errors = Api("paced", "1", base=self.base, throttle_budget=0.4).lookup(ips=ips)
        self.assertEqual(sorted(results), ips)
        self.assertEqual(errors, {})

    def test_a_batch_that_may_have_been_answered_is_sent_once(self):
        with mock.patch.object(internetdata_api, "BATCH_TIMEOUT", 0.3):
            results, errors = Api("late", "1", timeout=0.3, base=self.base).lookup(ips=["8.8.8.8", "1.1.1.1"])
        self.assertEqual(results, {})
        self.assertEqual(sorted(errors), ["1.1.1.1", "8.8.8.8"])
        time.sleep(1)
        self.assertEqual([m for m, _, _ in StandIn.seen], ["POST"])

    def test_a_batch_waits_longer_than_a_single_lookup(self):
        results, errors = Api("late", "1", timeout=0.3, base=self.base).lookup(ips=["8.8.8.8", "1.1.1.1"])
        self.assertEqual(sorted(results), ["1.1.1.1", "8.8.8.8"])

    def test_a_batch_that_never_left_is_sent_again(self):
        api = Api("paid", "1", timeout=2, base="http://127.0.0.1:9")
        with mock.patch.object(api, "_send", wraps=api._send) as send:
            api.lookup(ips=["8.8.8.8", "1.1.1.1"])
        self.assertEqual(send.call_count, 3)

    def test_one_address_the_api_fails_on_keeps_none_of_the_others_back(self):
        with mock.patch.object(internetdata_api, "WORKERS", 1):
            results, errors = Api("one-bad", "1", base=self.base).lookup(ips=["8.8.4.4", "8.8.8.8", "1.1.1.1"])
        self.assertEqual(sorted(results), ["1.1.1.1", "8.8.8.8"])
        self.assertEqual({v: e.status for v, e in errors.items()}, {"8.8.4.4": 503})

    def test_an_api_that_is_down_stops_the_lookup(self):
        ips = ["8.8.8.{}".format(n) for n in range(40)]
        with mock.patch.object(internetdata_api, "WORKERS", 1):
            results, errors = Api("down", "1", base=self.base).lookup(ips=ips)
        self.assertEqual(sorted(errors), sorted(ips))
        # One more than the workers, which fail side by side.
        self.assertEqual(len({p for m, p, _ in StandIn.seen if m == "GET"}), 2)

    def test_as_many_bad_addresses_as_workers_stop_nothing(self):
        bad = ["8.8.4.4"]
        with mock.patch.object(internetdata_api, "WORKERS", 1):
            results, errors = Api("one-bad", "1", base=self.base).lookup(ips=bad + ["8.8.8.8"])
        self.assertEqual((sorted(results), sorted(errors)), (["8.8.8.8"], bad))

    def test_a_failed_batch_keeps_none_of_the_others_back(self):
        for key, batches in (("first-502", 2), ("first-lost", 2)):
            StandIn.seen.clear()
            with mock.patch.object(internetdata_api, "BATCH_MAX", 2):
                results, errors = Api(key, "1", base=self.base).lookup(ips=["9.9.9.9", "4.4.4.4", "8.8.8.8", "1.1.1.1"])
            self.assertEqual(sorted(results), ["1.1.1.1", "8.8.8.8"], key)
            self.assertEqual(sorted(errors), ["4.4.4.4", "9.9.9.9"], key)
            self.assertEqual(len(StandIn.seen), batches, key)

    def test_batches_that_all_fail_stop_the_lookup(self):
        ips = ["8.8.8.{}".format(n) for n in range(20)]
        with mock.patch.object(internetdata_api, "BATCH_MAX", 2):
            results, errors = Api("all-502", "1", base=self.base).lookup(ips=ips)
        self.assertEqual(sorted(errors), sorted(ips))
        self.assertEqual(len(StandIn.seen), internetdata_api.FAILED_BATCHES)

    def test_connecting_has_the_short_wait_and_the_answer_the_long_one(self):
        waits = []
        real = socket.socket.settimeout

        def settimeout(sock, wait):
            waits.append(wait)
            return real(sock, wait)

        with mock.patch.object(socket.socket, "settimeout", settimeout):
            Api("paid", "1", timeout=3, base=self.base).lookup(ips=["8.8.8.8", "1.1.1.1"])
        mine = [wait for wait in waits if wait in (3, internetdata_api.BATCH_TIMEOUT)]
        self.assertEqual(mine, [3, internetdata_api.BATCH_TIMEOUT])

    def test_a_spent_quota_is_never_sent_again_and_stops_the_lookup(self):
        ips = ["8.8.8.{}".format(n) for n in range(40)]
        results, errors = Api("spent", "1", base=self.base).lookup(ips=ips)
        self.assertEqual(results, {})
        self.assertEqual(sorted(errors), sorted(ips))
        self.assertEqual({e.status for e in errors.values()}, {429})
        singles = [path for method, path, _ in StandIn.seen if method == "GET"]
        self.assertLessEqual(len(singles), internetdata_api.WORKERS)

    def test_answers_before_a_spent_quota_are_kept(self):
        with mock.patch.object(internetdata_api, "BATCH_MAX", 2):
            api = Api("paid-spent", "1", base=self.base)
            results, errors = api.lookup(ips=["8.8.8.8", "1.1.1.1", "9.9.9.9", "4.4.4.4"])
        self.assertEqual(sorted(results), ["1.1.1.1", "8.8.8.8"])
        self.assertEqual({v: e.message for v, e in errors.items()},
                         {"9.9.9.9": "quota used", "4.4.4.4": "quota used"})

    def test_each_chunk_is_kept_as_it_is_done(self):
        kept = []
        with mock.patch.object(internetdata_api, "BATCH_MAX", 2):
            api = Api("paid-spent", "1", base=self.base)
            api.lookup(ips=["8.8.8.8", "1.1.1.1", "9.9.9.9", "4.4.4.4"], keep=kept.append)
        self.assertEqual([[(kind, value) for kind, value, _ in chunk] for chunk in kept],
                         [[("ip", "8.8.8.8"), ("ip", "1.1.1.1")], []])

    def test_the_bound_on_throttles_starts_again_at_a_failure(self):
        sent = []

        def send(api, method, path, body):
            sent.append(body["ips"])
            if len(sent) == 1:
                time.sleep(0.5)
                raise ApiError(0, "timed out")
            if len(sent) == 2:
                raise ApiError(429, "slow down", retry_after=0.25)
            return {"results": {ip: {"ip": ip} for ip in body["ips"]}}

        with mock.patch.object(internetdata_api, "BATCH_MAX", 2), mock.patch.object(Api, "_send", send):
            results, errors = Api("k", "1", throttle_budget=0.4).lookup(ips=["1.1.1.1", "1.1.1.2", "1.1.1.3", "1.1.1.4"])
        self.assertEqual((sorted(results), sorted(errors)), (["1.1.1.3", "1.1.1.4"], ["1.1.1.1", "1.1.1.2"]))

    def test_a_check_of_a_key_is_sent_once_and_ends_within_splunks_wait(self):
        for key in ("down", "slow"):
            StandIn.seen.clear()
            with self.assertRaises(ApiError):
                Api(key, "1", base=self.base, **internetdata_api.CHECK).entitlement()
            self.assertEqual(len(StandIn.seen), 1)
        self.assertLess(2 * internetdata_api.CHECK["timeout"], 30)



class CacheKeyTest(unittest.TestCase):
    def test_another_key_or_kind_has_its_own_and_none_shows_the_key(self):
        mine = cache_key("free-key", "ip", "2001:db8::7")
        self.assertEqual(mine, cache_key("free-key", "ip", "2001:db8::7"))
        self.assertNotEqual(mine, cache_key("paid-key", "ip", "2001:db8::7"))
        self.assertNotEqual(cache_key("free-key", "ip", "15169"), cache_key("free-key", "asn", "15169"))
        self.assertNotIn("free-key", mine)


if __name__ == "__main__":
    unittest.main()
