"""InternetData's API for the add-on: addresses, ASNs and domains, many at a time, and the key's entitlement.

The standard library alone, since Splunk 9 runs its apps on Python 3.9: a batch of up to 1,000 items a call, or,
on a key whose plan has no batch, single lookups a few at a time. Every request names the add-on first in its
User-Agent, so the API's usage counts its lookups.
"""

import json
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor

API = "https://api.internetdata.io"
BATCH_MAX = 1000
WORKERS = 8


class ApiError(Exception):
    """A refusal or a failure, in the API's own words where it gave some."""

    def __init__(self, status, message):
        super().__init__(message)
        self.status = status
        self.message = message


class Api:
    def __init__(self, key, version, timeout=10.0, proxy=None, base=API):
        self._key = key
        self._agent = "internetdata-splunk/" + version
        self._timeout = timeout
        self._base = base.rstrip("/")
        # An empty mapping turns off the environment's proxies too, so only the one configured is used.
        proxies = {"http": proxy, "https": proxy} if proxy else {}
        self._opener = urllib.request.build_opener(urllib.request.ProxyHandler(proxies))
        self._batch = True

    def entitlement(self):
        """What the key is, the plan behind it and its usage, without spending a lookup."""
        return self._call("GET", "/api/v1/entitlement")

    def lookup(self, ips=(), asns=(), domains=()):
        """Each item's answer and each item's error, keyed by the string asked for."""
        items = [("ip", i) for i in ips] + [("asn", a) for a in asns] + [("domain", d) for d in domains]
        results = {}
        errors = {}
        for start in range(0, len(items), BATCH_MAX):
            chunk = items[start:start + BATCH_MAX]
            if self._batch and len(chunk) > 1:
                try:
                    self._batch_lookup(chunk, results, errors)
                    continue
                except ApiError as err:
                    # A key whose plan has no batch answers 402: every item is then looked up on its own.
                    if err.status != 402:
                        raise
                    self._batch = False
            self._single_lookups(chunk, results, errors)
        return results, errors

    def _batch_lookup(self, chunk, results, errors):
        body = {"ips": [], "asns": [], "domains": []}
        for kind, value in chunk:
            body[kind + "s"].append(value)
        answer = self._call("POST", "/batch", {k: v for k, v in body.items() if v})
        results.update(answer.get("results") or {})
        for item, error in (answer.get("errors") or {}).items():
            errors[item] = ApiError(error.get("status", 0), error.get("error") or "The lookup failed.")

    def _single_lookups(self, chunk, results, errors):
        def one(pair):
            kind, value = pair
            path = {"ip": "/", "asn": "/asn/", "domain": "/domain/"}[kind] + urllib.parse.quote(value, safe="")
            try:
                return value, self._call("GET", path), None
            except ApiError as err:
                if err.status in (0, 401, 403):
                    raise
                return value, None, err

        with ThreadPoolExecutor(max_workers=min(WORKERS, len(chunk))) as pool:
            for value, answer, error in pool.map(one, chunk):
                if error is None:
                    results[value] = answer
                else:
                    errors[value] = error

    def _call(self, method, path, body=None):
        data = None if body is None else json.dumps(body).encode()
        request = urllib.request.Request(self._base + path, data=data, method=method)
        request.add_header("Authorization", "Bearer " + self._key)
        request.add_header("User-Agent", self._agent)
        request.add_header("Accept", "application/json")
        if data is not None:
            request.add_header("Content-Type", "application/json")
        try:
            with self._opener.open(request, timeout=self._timeout) as response:
                return json.loads(response.read().decode())
        except urllib.error.HTTPError as err:
            raise ApiError(err.code, _message(err)) from None
        except (urllib.error.URLError, OSError, ValueError) as err:
            reason = getattr(err, "reason", err)
            raise ApiError(0, "InternetData's API couldn't be reached: {}".format(reason)) from None


def _message(err):
    try:
        text = json.loads(err.read().decode()).get("error")
    except (ValueError, AttributeError, OSError):
        text = None
    return text or "InternetData's API answered HTTP {}.".format(err.code)
