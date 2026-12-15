"""The API client against a stand-in for InternetData's API, on the standard library alone, so the suite runs on
Splunk 9's Python 3.9 as on Splunk 10's 3.13: python -m unittest discover -s tests"""

import json
import os
import sys
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "package", "bin"))

from internetdata_api import Api, ApiError  # noqa: E402

ANSWERS = {
    "8.8.8.8": {"ip": "8.8.8.8", "location": {"country": "US"}, "asn": {"asn": 15169, "name": "Google LLC"}},
    "1.1.1.1": {"ip": "1.1.1.1", "location": {"country": "AU"}, "asn": {"asn": 13335, "name": "Cloudflare, Inc."}},
}


class StandIn(BaseHTTPRequestHandler):
    """Answers as the API does: a batch only for the paid key, a 401 for a wrong one."""

    seen = []

    def do_GET(self):
        self.seen.append(("GET", self.path, dict(self.headers)))
        if self.headers.get("Authorization") == "Bearer wrong":
            return self._send(401, {"error": "invalid API key"})
        if self.path == "/api/v1/entitlement":
            return self._send(200, {"plan": {"name": "Free"}, "usage": {"requests": 3, "quota": 100}})
        ip = self.path.lstrip("/")
        if ip in ANSWERS:
            return self._send(200, ANSWERS[ip])
        return self._send(400, {"error": "not an IP address"})

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.seen.append(("POST", self.path, dict(self.headers)))
        if self.headers.get("Authorization") != "Bearer paid":
            return self._send(402, {"error": "POST /batch needs a paid plan"})
        results = {ip: ANSWERS[ip] for ip in body.get("ips", []) if ip in ANSWERS}
        errors = {ip: {"status": 400, "error": "not an IP address"} for ip in body.get("ips", []) if ip not in ANSWERS}
        return self._send(200, {"results": results, "errors": errors})

    def _send(self, status, body):
        data = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args):
        pass


class ApiTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = HTTPServer(("127.0.0.1", 0), StandIn)
        cls.base = "http://127.0.0.1:{}".format(cls.server.server_port)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()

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


if __name__ == "__main__":
    unittest.main()
